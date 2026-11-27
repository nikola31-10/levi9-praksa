import json
import shutil

import aws_cdk as cdk
import pytest
from aws_cdk import assertions

from infra import data_lake_stack
from infra.data_lake_stack import (
    AWS_SDK_PANDAS_LAYER_ARN,
    BRONZE_PREFIX,
    BRONZE_TOURIST_CODE,
    CITY_LOCATION,
    GLUE_DATABASE,
    GOLD_CITY,
    GOLD_COUNTRY,
    GOLD_DATABASE,
    GOLD_DATE_FROM,
    GOLD_DATE_TO,
    GOLD_PREFIX,
    GOLD_STATION_ID,
    GOLD_TABLE,
    GOLD_TRANSFORM_CODE,
    MEDALLION_LAYERS,
    SILVER_PREFIX,
    SILVER_TRANSFORM_CODE,
    SOURCE_BUCKET_NAME,
    SOURCE_FOLDERS,
    STACK_NAME,
    TOURIST_API_URL,
    TOURIST_SECRET_NAME,
    DataLakeStack,
)


@pytest.fixture(scope="module")
def template() -> assertions.Template:
    app = cdk.App()
    stack = DataLakeStack(app, STACK_NAME)
    return assertions.Template.from_stack(stack)


def _template_bucket_id(template: assertions.Template) -> str:
    buckets = template.find_resources("AWS::S3::Bucket")
    assert len(buckets) == 1, f"expected exactly one bucket, found {list(buckets)}"
    return next(iter(buckets))


def _data_lake_bucket(template: assertions.Template) -> dict:
    return template.find_resources("AWS::S3::Bucket")[_template_bucket_id(template)]


def test_bucket_uses_sse_s3_encryption(template):
    template.has_resource_properties(
        "AWS::S3::Bucket",
        {
            "BucketEncryption": {
                "ServerSideEncryptionConfiguration": [
                    {"ServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}
                ]
            }
        },
    )


def test_bucket_blocks_all_public_access(template):
    template.has_resource_properties(
        "AWS::S3::Bucket",
        {
            "PublicAccessBlockConfiguration": {
                "BlockPublicAcls": True,
                "BlockPublicPolicy": True,
                "IgnorePublicAcls": True,
                "RestrictPublicBuckets": True,
            }
        },
    )


def test_bucket_is_versioned(template):
    template.has_resource_properties(
        "AWS::S3::Bucket", {"VersioningConfiguration": {"Status": "Enabled"}}
    )


def test_bucket_has_no_hardcoded_name(template):
    assert "BucketName" not in _data_lake_bucket(template)["Properties"]


def test_bucket_is_deleted_with_stack(template):
    bucket = _data_lake_bucket(template)
    assert bucket["DeletionPolicy"] == "Delete"
    assert bucket["UpdateReplacePolicy"] == "Delete"
    template.resource_count_is("Custom::S3AutoDeleteObjects", 1)


def test_bucket_policy_denies_insecure_transport(template):
    template.has_resource_properties(
        "AWS::S3::BucketPolicy",
        {
            "PolicyDocument": {
                "Statement": assertions.Match.array_with(
                    [
                        assertions.Match.object_like(
                            {
                                "Effect": "Deny",
                                "Action": "s3:*",
                                "Condition": {"Bool": {"aws:SecureTransport": "false"}},
                            }
                        )
                    ]
                )
            }
        },
    )


def test_medallion_layers_are_bronze_silver_gold():
    assert MEDALLION_LAYERS == ("bronze", "silver", "gold")


def test_medallion_prefixes_are_deployed(template):
    deployments = template.find_resources("Custom::CDKBucketDeployment")
    assert len(deployments) == 1
    props = next(iter(deployments.values()))["Properties"]
    # One `<layer>/.keep` marker asset per layer, written into the data lake bucket.
    assert len(props["SourceObjectKeys"]) == len(MEDALLION_LAYERS)
    assert props["DestinationBucketName"] == {"Ref": _template_bucket_id(template)}
    # Must never delete pipeline data that lands under the prefixes.
    assert props["Prune"] is False


def test_bucket_name_is_exported(template):
    template.has_output("DataLakeBucketName", {"Value": {"Ref": _template_bucket_id(template)}})


def test_stack_name_is_unique_to_owner():
    # Shared AWS account: a generic name (e.g. "DataLakeStack") collides with other interns' stacks.
    assert STACK_NAME == "NikolaDataLakeStack"


def test_log_groups_are_deleted_with_stack(template):
    log_groups = template.find_resources("AWS::Logs::LogGroup")
    # BucketDeployment + bronze ingest + bronze tourist + silver + gold
    assert len(log_groups) == 5
    for log_group_id, log_group in log_groups.items():
        assert log_group["DeletionPolicy"] == "Delete"
        # Each Lambda must write to its own stack-owned group, not an implicit orphaned one.
        users = template.find_resources(
            "AWS::Lambda::Function",
            {"Properties": {"LoggingConfig": {"LogGroup": {"Ref": log_group_id}}}},
        )
        assert len(users) == 1


# --- Bronze ingest Lambda ---


def _exported_function(template: assertions.Template, output: str) -> dict:
    """The Lambda function whose name is exported under the given stack output."""
    [exported] = template.find_outputs(output).values()
    function_id = exported["Value"]["Ref"]
    return template.find_resources("AWS::Lambda::Function")[function_id]


def _role_statements(template: assertions.Template, function: dict) -> list[dict]:
    role_id = function["Properties"]["Role"]["Fn::GetAtt"][0]
    policies = template.find_resources(
        "AWS::IAM::Policy", {"Properties": {"Roles": [{"Ref": role_id}]}}
    )
    assert policies, "function role has no inline policy"
    return [
        statement
        for policy in policies.values()
        for statement in policy["Properties"]["PolicyDocument"]["Statement"]
    ]


def _ingest_function(template: assertions.Template) -> dict:
    return _exported_function(template, "BronzeIngestFunctionName")


def _ingest_statements(template: assertions.Template) -> list[dict]:
    return _role_statements(template, _ingest_function(template))


def _as_list(value) -> list:
    return value if isinstance(value, list) else [value]


def _resources(statement: dict) -> list[str]:
    # ARNs are CloudFormation Fn::Join expressions; their JSON text is enough for prefix checks.
    return [json.dumps(resource) for resource in _as_list(statement["Resource"])]


def test_ingest_config_constants():
    assert SOURCE_BUCKET_NAME == "levi9-praksa-2026-data"
    assert CITY_LOCATION == "1979 - Zelena 27, Lviv, Ukraine"
    assert SOURCE_FOLDERS == ("pollution", "weather")
    assert BRONZE_PREFIX == "bronze"
    assert BRONZE_PREFIX in MEDALLION_LAYERS


def test_ingest_function_runtime_and_limits(template):
    props = _ingest_function(template)["Properties"]
    assert props["Runtime"] == "python3.12"
    assert props["Timeout"] == 600
    assert props["MemorySize"] == 256


def test_ingest_function_gets_config_from_environment(template):
    variables = _ingest_function(template)["Properties"]["Environment"]["Variables"]
    assert variables == {
        "SOURCE_BUCKET": SOURCE_BUCKET_NAME,
        "TARGET_BUCKET": {"Ref": _template_bucket_id(template)},
        "CITY_LOCATION": CITY_LOCATION,
        "SOURCE_FOLDERS": "pollution,weather",
        "BRONZE_PREFIX": BRONZE_PREFIX,
    }


def test_ingest_function_has_short_lived_log_group(template):
    log_group_ref = _ingest_function(template)["Properties"]["LoggingConfig"]["LogGroup"]["Ref"]
    log_group = template.find_resources("AWS::Logs::LogGroup")[log_group_ref]
    assert log_group["Properties"]["RetentionInDays"] == 7


def test_ingest_reads_only_city_folders_of_source(template):
    source_statements = [
        s
        for s in _ingest_statements(template)
        if any(SOURCE_BUCKET_NAME in r for r in _resources(s))
    ]
    actions = {a for s in source_statements for a in _as_list(s["Action"])}
    assert "s3:GetObject*" in actions
    assert not [a for a in actions if a.startswith(("s3:Put", "s3:Delete"))]

    object_resources = [
        r for s in source_statements for r in _resources(s) if f"{SOURCE_BUCKET_NAME}/" in r
    ]
    allowed = {f'{SOURCE_BUCKET_NAME}/{folder}/{CITY_LOCATION}/*"' for folder in SOURCE_FOLDERS}
    # Every object ARN is one of the city folders (never the whole bucket), and both are granted.
    granted = {a for r in object_resources for a in allowed if a in r}
    assert all(any(a in r for a in allowed) for r in object_resources)
    assert granted == allowed


def test_ingest_writes_only_bronze_prefix(template):
    bucket_id = _template_bucket_id(template)
    put_statements = [
        s for s in _ingest_statements(template) if "s3:PutObject" in _as_list(s["Action"])
    ]
    assert put_statements
    for statement in put_statements:
        for resource in _resources(statement):
            assert bucket_id in resource
            assert resource.endswith(f'/{BRONZE_PREFIX}/*"]]}}')


def test_ingest_can_never_delete_objects(template):
    actions = {a for s in _ingest_statements(template) for a in _as_list(s["Action"])}
    assert not [a for a in actions if a.startswith("s3:Delete")]


def test_ingest_function_name_is_exported(template):
    outputs = template.find_outputs("BronzeIngestFunctionName")
    assert len(outputs) == 1


def test_ingest_cannot_read_tourist_token(template):
    actions = {a for s in _ingest_statements(template) for a in _as_list(s["Action"])}
    assert not [a for a in actions if a.startswith("secretsmanager:")]


# --- Bronze tourist Lambda ---

TOURIST_OBJECTS = f'/{BRONZE_PREFIX}/tourist/*"]]}}'


def _tourist_function(template: assertions.Template) -> dict:
    return _exported_function(template, "BronzeTouristFunctionName")


def _tourist_statements(template: assertions.Template) -> list[dict]:
    return _role_statements(template, _tourist_function(template))


def _tourist_actions(template: assertions.Template) -> set[str]:
    return {a for s in _tourist_statements(template) for a in _as_list(s["Action"])}


def test_tourist_config_constants():
    assert (
        TOURIST_API_URL == "https://c4frojrhvq24ycydp5s2xxiytq0qjzop.lambda-url.eu-north-1.on.aws/"
    )
    assert TOURIST_SECRET_NAME == "tourist_estimate_token"


def test_tourist_function_is_separate_from_ingest(template):
    assert _tourist_function(template) != _ingest_function(template)
    # bronze ingest + bronze tourist + silver + gold transform + auto-delete + BucketDeployment
    template.resource_count_is("AWS::Lambda::Function", 6)


def test_tourist_function_runtime_and_limits(template):
    props = _tourist_function(template)["Properties"]
    assert props["Runtime"] == "python3.12"
    assert props["Handler"] == "handler.handler"
    # One date: worst case 4 attempts x 10 s HTTP timeout + 7 s backoff = 47 s. A catch-up run
    # (scheduled, no date) may fetch all 48 dates after a deploy from zero: Lambda maximum.
    assert props["Timeout"] == 900
    assert props["MemorySize"] == 128


def test_tourist_function_gets_config_but_never_the_token(template):
    variables = _tourist_function(template)["Properties"]["Environment"]["Variables"]
    # Only the secret's name is passed; the token itself is read at runtime.
    assert variables == {
        "TARGET_BUCKET": {"Ref": _template_bucket_id(template)},
        "BRONZE_PREFIX": BRONZE_PREFIX,
        "TOURIST_API_URL": TOURIST_API_URL,
        "TOURIST_SECRET_NAME": TOURIST_SECRET_NAME,
        "SOURCE_BUCKET": SOURCE_BUCKET_NAME,
        "CITY_LOCATION": CITY_LOCATION,
    }


def test_template_never_resolves_the_secret_value(template):
    # A dynamic reference would put the token into the deployed configuration.
    assert "{{resolve:secretsmanager" not in json.dumps(template.to_json())


def test_tourist_function_has_short_lived_log_group(template):
    log_group_ref = _tourist_function(template)["Properties"]["LoggingConfig"]["LogGroup"]["Ref"]
    log_group = template.find_resources("AWS::Logs::LogGroup")[log_group_ref]
    assert log_group["Properties"]["RetentionInDays"] == 7


def test_tourist_reads_only_the_token_secret(template):
    secret_statements = [
        s
        for s in _tourist_statements(template)
        if any(a.startswith("secretsmanager:") for a in _as_list(s["Action"]))
    ]
    assert secret_statements
    actions = {a for s in secret_statements for a in _as_list(s["Action"])}
    assert "secretsmanager:GetSecretValue" in actions
    assert actions <= {"secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"}
    for statement in secret_statements:
        for resource in _resources(statement):
            # Secrets Manager appends a 6-character suffix to the secret's ARN.
            assert f':secret:{TOURIST_SECRET_NAME}-??????"' in resource


def test_secret_arn_does_not_embed_the_account_id():
    # With a real env (as in app.py) the secret ARN must use ${AWS::AccountId}, not the literal
    # account. (CDK's own asset bucket names in the template contain the account regardless.)
    fake_account = "111122223333"
    app = cdk.App()
    stack = DataLakeStack(
        app, STACK_NAME, env=cdk.Environment(account=fake_account, region="eu-north-1")
    )
    env_template = assertions.Template.from_stack(stack)
    secret_resources = [
        r
        for s in _tourist_statements(env_template)
        if any(a.startswith("secretsmanager:") for a in _as_list(s["Action"]))
        for r in _resources(s)
    ]
    assert secret_resources
    for resource in secret_resources:
        assert fake_account not in resource
        assert '{"Ref": "AWS::AccountId"}' in resource
        assert f':secret:{TOURIST_SECRET_NAME}-??????"' in resource


def test_tourist_uses_only_s3_and_the_secret(template):
    services = {a.split(":")[0] for a in _tourist_actions(template)}
    assert services == {"s3", "secretsmanager"}


def test_tourist_writes_only_tourist_prefix(template):
    put_statements = [
        s for s in _tourist_statements(template) if "s3:PutObject" in _as_list(s["Action"])
    ]
    assert put_statements
    for statement in put_statements:
        for resource in _resources(statement):
            assert _template_bucket_id(template) in resource
            assert resource.endswith(TOURIST_OBJECTS)


def _touches_source(statement: dict) -> bool:
    return any(SOURCE_BUCKET_NAME in r for r in _resources(statement))


def test_tourist_may_only_list_the_city_pollution_folder_of_source(template):
    # Catch-up mode reads the dates from the source day folders: list only, one prefix.
    [statement] = [s for s in _tourist_statements(template) if _touches_source(s)]
    assert statement["Effect"] == "Allow"
    assert _as_list(statement["Action"]) == ["s3:ListBucket"]
    [resource] = _resources(statement)
    assert resource.endswith(f':::{SOURCE_BUCKET_NAME}"]]}}')  # the bucket, no object ARN
    assert statement["Condition"] == {"StringLike": {"s3:prefix": f"pollution/{CITY_LOCATION}/*"}}


def test_tourist_object_access_is_limited_to_tourist_prefix(template):
    bucket_id = _template_bucket_id(template)
    s3_resources = [
        r
        for s in _tourist_statements(template)
        if any(a.startswith("s3:") for a in _as_list(s["Action"])) and not _touches_source(s)
        for r in _resources(s)
    ]
    assert s3_resources
    for resource in s3_resources:
        assert bucket_id in resource
    object_resources = [r for r in s3_resources if r.endswith('/*"]]}')]
    assert object_resources
    assert all(r.endswith(TOURIST_OBJECTS) for r in object_resources)


def test_tourist_can_never_delete_objects(template):
    assert not [a for a in _tourist_actions(template) if a.startswith("s3:Delete")]


def test_tourist_function_name_is_exported(template):
    assert len(template.find_outputs("BronzeTouristFunctionName")) == 1


# --- Lambda assets ---


def _tourist_code_key(monkeypatch, code_dir) -> str:
    monkeypatch.setattr(data_lake_stack, "BRONZE_TOURIST_CODE", code_dir)
    stack = DataLakeStack(cdk.App(), STACK_NAME)
    return _tourist_function(assertions.Template.from_stack(stack))["Properties"]["Code"]["S3Key"]


def test_lambda_asset_ignores_python_bytecode(monkeypatch, tmp_path):
    # Running tests regenerates __pycache__; it must not change the asset hash (spurious deploys).
    code_dir = tmp_path / "bronze_tourist"
    shutil.copytree(BRONZE_TOURIST_CODE, code_dir, ignore=shutil.ignore_patterns("__pycache__"))
    clean = _tourist_code_key(monkeypatch, code_dir)

    (code_dir / "__pycache__").mkdir()
    (code_dir / "__pycache__" / "handler.cpython-312.pyc").write_bytes(b"bytecode")
    (code_dir / "stray.pyc").write_bytes(b"bytecode")
    assert _tourist_code_key(monkeypatch, code_dir) == clean

    # Control: a real source change does change the hash.
    (code_dir / "handler.py").write_text("# changed", encoding="utf-8")
    assert _tourist_code_key(monkeypatch, code_dir) != clean


# --- Silver transform Lambda ---

SILVER_DATASETS = ("pollution", "weather", "tourist")
# Exactly the Glue calls awswrangler makes for to_parquet(dataset=True, mode="overwrite") on a
# first run and a rerun (traced with moto); no wildcard.
SILVER_GLUE_ACTIONS = {
    "glue:GetTable",
    "glue:CreateTable",
    "glue:UpdateTable",
    "glue:GetPartitions",
    "glue:BatchCreatePartition",
    "glue:BatchDeletePartition",
}


def _silver_function(template: assertions.Template) -> dict:
    return _exported_function(template, "SilverTransformFunctionName")


def _silver_statements(template: assertions.Template) -> list[dict]:
    return _role_statements(template, _silver_function(template))


def _silver_actions(template: assertions.Template) -> set[str]:
    return {a for s in _silver_statements(template) for a in _as_list(s["Action"])}


def _s3_object_resources(statements: list[dict], action_prefix: str) -> list[str]:
    return [
        r
        for s in statements
        if any(a.startswith(action_prefix) for a in _as_list(s["Action"]))
        for r in _resources(s)
        if r.endswith('/*"]]}')
    ]


def test_silver_config_constants():
    assert SILVER_PREFIX == "silver"
    assert SILVER_PREFIX in MEDALLION_LAYERS
    # Prefixed: the Glue catalog is shared with the other interns in the account.
    assert GLUE_DATABASE == "nikola_lviv"
    # Official AWS SDK for pandas layer (AWS-owned publisher account), awswrangler 3.18.0.
    assert AWS_SDK_PANDAS_LAYER_ARN == (
        "arn:aws:lambda:eu-north-1:336392948345:layer:AWSSDKPandas-Python312:32"
    )


def test_glue_database_is_created_in_own_account(template):
    template.has_resource_properties(
        "AWS::Glue::Database",
        {"CatalogId": {"Ref": "AWS::AccountId"}, "DatabaseInput": {"Name": GLUE_DATABASE}},
    )


def test_silver_function_runtime_limits_and_layer(template):
    props = _silver_function(template)["Properties"]
    assert props["Runtime"] == "python3.12"
    assert props["Handler"] == "handler.handler"
    assert props["Timeout"] == 300
    assert props["MemorySize"] == 1024
    # The layer is built for x86_64, the Lambda default.
    assert props.get("Architectures", ["x86_64"]) == ["x86_64"]
    assert props["Layers"] == [AWS_SDK_PANDAS_LAYER_ARN]


def test_silver_asset_contains_only_our_code():
    # pandas & co. come from the layer; nothing is vendored into the asset.
    files = sorted(
        p.relative_to(SILVER_TRANSFORM_CODE).as_posix()
        for p in SILVER_TRANSFORM_CODE.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    )
    assert files == ["__init__.py", "handler.py", "quality.py", "tourist.py", "transforms.py"]


def test_silver_function_gets_config_from_environment(template):
    variables = _silver_function(template)["Properties"]["Environment"]["Variables"]
    assert variables == {
        "DATA_LAKE_BUCKET": {"Ref": _template_bucket_id(template)},
        "CITY_LOCATION": CITY_LOCATION,
        "DATASETS": "pollution,weather,tourist",
        "BRONZE_PREFIX": BRONZE_PREFIX,
        "SILVER_PREFIX": SILVER_PREFIX,
        "GLUE_DATABASE": GLUE_DATABASE,
    }


def test_silver_function_has_short_lived_log_group(template):
    log_group_ref = _silver_function(template)["Properties"]["LoggingConfig"]["LogGroup"]["Ref"]
    log_group = template.find_resources("AWS::Logs::LogGroup")[log_group_ref]
    assert log_group["Properties"]["RetentionInDays"] == 7


def test_silver_uses_only_s3_and_glue(template):
    services = {a.split(":")[0] for a in _silver_actions(template)}
    assert services == {"s3", "glue"}


def test_silver_reads_only_its_bronze_inputs(template):
    read_resources = _s3_object_resources(_silver_statements(template), "s3:GetObject")
    bronze = {f'/{BRONZE_PREFIX}/{d}/*"]]}}' for d in SILVER_DATASETS}
    silver = {f'/{SILVER_PREFIX}/{d}/*"]]}}' for d in SILVER_DATASETS}
    assert read_resources
    assert all(any(r.endswith(p) for p in bronze | silver) for r in read_resources)
    assert all(any(r.endswith(p) for r in read_resources) for p in bronze)


def test_silver_writes_and_deletes_only_silver_tables(template):
    allowed = {f'/{SILVER_PREFIX}/{d}/*"]]}}' for d in SILVER_DATASETS}
    for action in ("s3:PutObject", "s3:DeleteObject"):
        resources = _s3_object_resources(_silver_statements(template), action)
        assert resources, action
        assert all(any(r.endswith(p) for p in allowed) for r in resources), action
        assert all(any(r.endswith(p) for r in resources) for p in allowed), action


def test_silver_never_touches_the_source_bucket(template):
    for statement in _silver_statements(template):
        for resource in _resources(statement):
            assert SOURCE_BUCKET_NAME not in resource


def test_silver_glue_actions_are_exact_and_scoped(template):
    glue_statements = [
        s
        for s in _silver_statements(template)
        if any(a.startswith("glue:") for a in _as_list(s["Action"]))
    ]
    actions = {a for s in glue_statements for a in _as_list(s["Action"])}
    assert actions == SILVER_GLUE_ACTIONS
    resources = [r for s in glue_statements for r in _resources(s)]
    suffixes = (':catalog"', f':database/{GLUE_DATABASE}"', f':table/{GLUE_DATABASE}/*"')
    assert all(r.endswith(suffixes) for r in [r.rstrip("]}") for r in resources])
    assert len(resources) == 3


def test_silver_glue_arns_do_not_embed_the_account_id():
    fake_account = "111122223333"
    stack = DataLakeStack(
        cdk.App(), STACK_NAME, env=cdk.Environment(account=fake_account, region="eu-north-1")
    )
    env_template = assertions.Template.from_stack(stack)
    glue_resources = [
        r
        for s in _silver_statements(env_template)
        if any(a.startswith("glue:") for a in _as_list(s["Action"]))
        for r in _resources(s)
    ]
    assert glue_resources
    for resource in glue_resources:
        assert fake_account not in resource
        assert '{"Ref": "AWS::AccountId"}' in resource
    database = next(iter(env_template.find_resources("AWS::Glue::Database").values()))
    assert database["Properties"]["CatalogId"] == {"Ref": "AWS::AccountId"}


def test_silver_function_name_is_exported(template):
    assert len(template.find_outputs("SilverTransformFunctionName")) == 1


def test_silver_write_and_delete_are_plain_object_actions(template):
    # The bucket is versioned: DeleteObjectVersion would allow permanently erasing old versions,
    # and Put*LegalHold/Retention/Tagging are not needed. awswrangler only puts and deletes.
    silver_objects = tuple(f'/{SILVER_PREFIX}/{d}/*"]]}}' for d in SILVER_DATASETS)
    silver_statements = [
        s
        for s in _silver_statements(template)
        if any(r.endswith(silver_objects) for r in _resources(s))
    ]
    actions = {a for s in silver_statements for a in _as_list(s["Action"])}
    assert actions == {"s3:PutObject", "s3:DeleteObject"}


def test_silver_runs_never_overlap(template):
    # mode="overwrite" deletes and rewrites silver/<dataset>/ and its Glue partitions; two
    # overlapping runs would race on them, so at most one invocation may run at a time.
    assert _silver_function(template)["Properties"]["ReservedConcurrentExecutions"] == 1


def test_silver_reads_tourist_bronze_and_writes_tourist_silver_only(template):
    # DP-7: tourist files are not per location (bronze/tourist/YYYY-MM-DD.json); the grant must
    # be exactly that prefix, never the whole bronze/ or silver/ layer.
    statements = _silver_statements(template)
    reads = _s3_object_resources(statements, "s3:GetObject")
    writes = _s3_object_resources(statements, "s3:PutObject")
    assert any(r.endswith(f'/{BRONZE_PREFIX}/tourist/*"]]}}') for r in reads)
    assert any(r.endswith(f'/{SILVER_PREFIX}/tourist/*"]]}}') for r in writes)
    for resource in reads + writes:
        assert not resource.endswith((f'/{BRONZE_PREFIX}/*"]]}}', f'/{SILVER_PREFIX}/*"]]}}'))


# --- Gold transform Lambda (DP-8) ---

# Exactly the Glue calls awswrangler makes for an unpartitioned to_parquet(mode="overwrite") on a
# first run (GetTable, CreateTable) and a rerun (+ UpdateTable, GetPartitions), traced with moto.
GOLD_GLUE_ACTIONS = {"glue:GetTable", "glue:CreateTable", "glue:UpdateTable", "glue:GetPartitions"}
GOLD_OBJECTS = f'/{GOLD_PREFIX}/{GOLD_TABLE}/*"]]}}'


def _gold_function(template: assertions.Template) -> dict:
    return _exported_function(template, "GoldTransformFunctionName")


def _gold_statements(template: assertions.Template) -> list[dict]:
    return _role_statements(template, _gold_function(template))


def _gold_actions(template: assertions.Template) -> set[str]:
    return {a for s in _gold_statements(template) for a in _as_list(s["Action"])}


def test_gold_config_constants():
    assert GOLD_PREFIX == "gold"
    assert GOLD_PREFIX in MEDALLION_LAYERS
    # The ticket's contract for DP-13: dp_<name>.city_daily, one row per city and local day.
    assert GOLD_DATABASE == "dp_nikola"
    assert GOLD_TABLE == "city_daily"
    assert (GOLD_CITY, GOLD_COUNTRY) == ("Lviv", "Ukraine")
    assert (GOLD_DATE_FROM, GOLD_DATE_TO) == ("2022-03-30", "2022-05-16")
    # Derived from the location, so the two can never disagree.
    assert GOLD_STATION_ID == "1979"
    assert CITY_LOCATION.startswith(f"{GOLD_STATION_ID} - ")


def test_gold_glue_database_is_created_in_own_account(template):
    template.has_resource_properties(
        "AWS::Glue::Database",
        {"CatalogId": {"Ref": "AWS::AccountId"}, "DatabaseInput": {"Name": GOLD_DATABASE}},
    )
    names = [
        db["Properties"]["DatabaseInput"]["Name"]
        for db in template.find_resources("AWS::Glue::Database").values()
    ]
    assert sorted(names) == sorted([GLUE_DATABASE, GOLD_DATABASE])


def test_gold_function_runtime_limits_and_layer(template):
    props = _gold_function(template)["Properties"]
    assert props["Runtime"] == "python3.12"
    assert props["Handler"] == "handler.handler"
    assert props["Timeout"] == 120
    assert props["MemorySize"] == 512
    assert props.get("Architectures", ["x86_64"]) == ["x86_64"]
    assert props["Layers"] == [AWS_SDK_PANDAS_LAYER_ARN]


def test_gold_asset_contains_only_our_code():
    files = sorted(
        p.relative_to(GOLD_TRANSFORM_CODE).as_posix()
        for p in GOLD_TRANSFORM_CODE.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    )
    assert files == ["__init__.py", "city_daily.py", "handler.py"]


def test_gold_function_gets_config_from_environment(template):
    variables = _gold_function(template)["Properties"]["Environment"]["Variables"]
    assert variables == {
        "DATA_LAKE_BUCKET": {"Ref": _template_bucket_id(template)},
        "SILVER_PREFIX": SILVER_PREFIX,
        "GOLD_PREFIX": GOLD_PREFIX,
        "GLUE_DATABASE": GOLD_DATABASE,
        "GOLD_TABLE": GOLD_TABLE,
        "CITY": GOLD_CITY,
        "COUNTRY": GOLD_COUNTRY,
        "STATION_ID": GOLD_STATION_ID,
        "DATE_FROM": GOLD_DATE_FROM,
        "DATE_TO": GOLD_DATE_TO,
    }


def test_gold_function_has_short_lived_log_group(template):
    log_group_ref = _gold_function(template)["Properties"]["LoggingConfig"]["LogGroup"]["Ref"]
    log_group = template.find_resources("AWS::Logs::LogGroup")[log_group_ref]
    assert log_group["Properties"]["RetentionInDays"] == 7
    assert log_group["DeletionPolicy"] == "Delete"


def test_gold_runs_never_overlap(template):
    # mode="overwrite" deletes and rewrites gold/city_daily/; two runs at once would race.
    assert _gold_function(template)["Properties"]["ReservedConcurrentExecutions"] == 1


def test_gold_uses_only_s3_and_glue(template):
    services = {a.split(":")[0] for a in _gold_actions(template)}
    assert services == {"s3", "glue"}


def test_gold_reads_only_the_silver_tables(template):
    reads = _s3_object_resources(_gold_statements(template), "s3:GetObject")
    silver = {f'/{SILVER_PREFIX}/{d}/*"]]}}' for d in SILVER_DATASETS}
    assert reads
    assert all(any(r.endswith(p) for p in silver) for r in reads)
    assert all(any(r.endswith(p) for r in reads) for p in silver)
    for resource in reads:
        assert f"/{BRONZE_PREFIX}/" not in resource


def test_gold_writes_and_deletes_only_its_table_with_plain_actions(template):
    for action in ("s3:PutObject", "s3:DeleteObject"):
        resources = _s3_object_resources(_gold_statements(template), action)
        assert resources, action
        assert all(r.endswith(GOLD_OBJECTS) for r in resources), action
    gold_statements = [
        s
        for s in _gold_statements(template)
        if any(r.endswith(GOLD_OBJECTS) for r in _resources(s))
    ]
    actions = {a for s in gold_statements for a in _as_list(s["Action"])}
    # Versioned bucket: no DeleteObjectVersion; no Put* legal hold/retention/tagging.
    assert actions == {"s3:PutObject", "s3:DeleteObject"}


def test_gold_never_touches_the_source_bucket(template):
    for statement in _gold_statements(template):
        for resource in _resources(statement):
            assert SOURCE_BUCKET_NAME not in resource


def test_gold_glue_actions_are_exact_and_scoped_to_its_database(template):
    glue_statements = [
        s
        for s in _gold_statements(template)
        if any(a.startswith("glue:") for a in _as_list(s["Action"]))
    ]
    actions = {a for s in glue_statements for a in _as_list(s["Action"])}
    assert actions == GOLD_GLUE_ACTIONS
    resources = [r.rstrip("]}") for s in glue_statements for r in _resources(s)]
    suffixes = (':catalog"', f':database/{GOLD_DATABASE}"', f':table/{GOLD_DATABASE}/*"')
    assert all(r.endswith(suffixes) for r in resources)
    assert len(resources) == 3
    # Never the silver database: gold reads silver from S3, not through Glue.
    assert not any(GLUE_DATABASE in r for r in resources)


def test_gold_glue_arns_do_not_embed_the_account_id():
    fake_account = "111122223333"
    stack = DataLakeStack(
        cdk.App(), STACK_NAME, env=cdk.Environment(account=fake_account, region="eu-north-1")
    )
    env_template = assertions.Template.from_stack(stack)
    glue_resources = [
        r
        for s in _gold_statements(env_template)
        if any(a.startswith("glue:") for a in _as_list(s["Action"]))
        for r in _resources(s)
    ]
    assert glue_resources
    for resource in glue_resources:
        assert fake_account not in resource
        assert '{"Ref": "AWS::AccountId"}' in resource


def test_gold_function_name_is_exported(template):
    assert len(template.find_outputs("GoldTransformFunctionName")) == 1


def test_silver_function_cannot_touch_gold(template):
    # The silver role stays as in DP-7: no gold prefix, no gold database.
    for statement in _silver_statements(template):
        for resource in _resources(statement):
            assert f"/{GOLD_PREFIX}/" not in resource
            assert GOLD_DATABASE not in resource


# --- Orchestration: daily EventBridge schedules (DP-9) ---

# aws_events.Rule cron expressions are always UTC (no time zone option).
BRONZE_CRON = "cron(0 6 * * ? *)"  # 06:00 UTC
SILVER_CRON = "cron(30 6 * * ? *)"  # 06:30 UTC
GOLD_CRON = "cron(0 7 * * ? *)"  # 07:00 UTC


def _function_id(template: assertions.Template, output: str) -> str:
    [exported] = template.find_outputs(output).values()
    return exported["Value"]["Ref"]


def _rules(template: assertions.Template) -> dict[str, dict]:
    return template.find_resources("AWS::Events::Rule")


def _rule_by_schedule(template: assertions.Template, expression: str) -> tuple[str, dict]:
    [(rule_id, rule)] = [
        (rule_id, rule)
        for rule_id, rule in _rules(template).items()
        if rule["Properties"].get("ScheduleExpression") == expression
    ]
    return rule_id, rule


def _target_function_ids(rule: dict) -> set[str]:
    return {target["Arn"]["Fn::GetAtt"][0] for target in rule["Properties"]["Targets"]}


def test_exactly_three_schedules(template):
    template.resource_count_is("AWS::Events::Rule", 3)
    expressions = {r["Properties"]["ScheduleExpression"] for r in _rules(template).values()}
    assert expressions == {BRONZE_CRON, SILVER_CRON, GOLD_CRON}


@pytest.mark.parametrize(
    "expression, outputs",
    [
        (BRONZE_CRON, {"BronzeIngestFunctionName", "BronzeTouristFunctionName"}),
        (SILVER_CRON, {"SilverTransformFunctionName"}),
        (GOLD_CRON, {"GoldTransformFunctionName"}),
    ],
    ids=["bronze-0600", "silver-0630", "gold-0700"],
)
def test_schedule_starts_exactly_its_layer(template, expression, outputs):
    _, rule = _rule_by_schedule(template, expression)
    assert rule["Properties"]["State"] == "ENABLED"
    assert _target_function_ids(rule) == {_function_id(template, o) for o in outputs}


def test_schedules_pass_the_scheduled_event_unchanged(template):
    # No Input/InputPath/InputTransformer: the tourist Lambda runs its catch-up only when the
    # event has no "date" key, and the other handlers ignore the event.
    for rule in _rules(template).values():
        for target in rule["Properties"]["Targets"]:
            assert set(target) <= {"Arn", "Id", "RetryPolicy"}


def test_schedules_use_the_default_bus_and_generated_names(template):
    # Generated names start with the stack name, so they are unique in the shared account.
    for rule in _rules(template).values():
        assert "Name" not in rule["Properties"]
        assert "EventBusName" not in rule["Properties"]
        assert "EventPattern" not in rule["Properties"]


def test_each_function_may_be_invoked_only_by_its_own_rule(template):
    permissions = template.find_resources(
        "AWS::Lambda::Permission", {"Properties": {"Principal": "events.amazonaws.com"}}
    )
    granted = {
        (
            p["Properties"]["FunctionName"]["Fn::GetAtt"][0],
            p["Properties"]["SourceArn"]["Fn::GetAtt"][0],
        )
        for p in permissions.values()
    }
    assert all(p["Properties"]["Action"] == "lambda:InvokeFunction" for p in permissions.values())
    expected = set()
    for expression in (BRONZE_CRON, SILVER_CRON, GOLD_CRON):
        rule_id, rule = _rule_by_schedule(template, expression)
        expected |= {(function_id, rule_id) for function_id in _target_function_ids(rule)}
    assert len(permissions) == 4
    assert granted == expected


@pytest.mark.parametrize("output", ["SilverTransformFunctionName", "GoldTransformFunctionName"])
def test_transform_retries_never_run_into_the_next_step(template, output):
    # Async invocation: a failed or throttled (reserved concurrency 1) event is retried, but only
    # within 25 min, so a retried silver run normally finishes long before gold 30 min later.
    configs = template.find_resources(
        "AWS::Lambda::EventInvokeConfig",
        {"Properties": {"FunctionName": {"Ref": _function_id(template, output)}}},
    )
    [config] = configs.values()
    assert config["Properties"]["MaximumEventAgeInSeconds"] == 25 * 60
    assert config["Properties"]["MaximumRetryAttempts"] == 2
    assert config["Properties"]["Qualifier"] == "$LATEST"


@pytest.mark.parametrize("expression", [SILVER_CRON, GOLD_CRON])
def test_transform_rule_delivery_is_not_retried_into_the_next_step(template, expression):
    # Same 25 min on the EventBridge -> Lambda hop (EventBridge's default would be 24 h).
    _, rule = _rule_by_schedule(template, expression)
    [target] = rule["Properties"]["Targets"]
    assert target["RetryPolicy"] == {"MaximumEventAgeInSeconds": 25 * 60, "MaximumRetryAttempts": 2}


def test_only_silver_and_gold_limit_event_age(template):
    # Bronze keeps the Lambda defaults: both bronze steps skip what already exists.
    template.resource_count_is("AWS::Lambda::EventInvokeConfig", 2)
