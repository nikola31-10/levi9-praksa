import json
import shutil

import aws_cdk as cdk
import pytest
from aws_cdk import assertions

from infra import data_lake_stack
from infra.data_lake_stack import (
    BRONZE_PREFIX,
    BRONZE_TOURIST_CODE,
    CITY_LOCATION,
    MEDALLION_LAYERS,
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
    assert len(log_groups) == 3  # BucketDeployment + bronze ingest + bronze tourist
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
    template.resource_count_is("AWS::Lambda::Function", 4)  # + auto-delete + BucketDeployment


def test_tourist_function_runtime_and_limits(template):
    props = _tourist_function(template)["Properties"]
    assert props["Runtime"] == "python3.12"
    assert props["Handler"] == "handler.handler"
    # Worst case: 4 attempts x 10 s HTTP timeout + 7 s backoff = 47 s.
    assert props["Timeout"] == 90
    assert props["MemorySize"] == 128


def test_tourist_function_gets_config_but_never_the_token(template):
    variables = _tourist_function(template)["Properties"]["Environment"]["Variables"]
    # Only the secret's name is passed; the token itself is read at runtime.
    assert variables == {
        "TARGET_BUCKET": {"Ref": _template_bucket_id(template)},
        "BRONZE_PREFIX": BRONZE_PREFIX,
        "TOURIST_API_URL": TOURIST_API_URL,
        "TOURIST_SECRET_NAME": TOURIST_SECRET_NAME,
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


def test_tourist_object_access_is_limited_to_tourist_prefix(template):
    bucket_id = _template_bucket_id(template)
    s3_resources = [
        r
        for s in _tourist_statements(template)
        if any(a.startswith("s3:") for a in _as_list(s["Action"]))
        for r in _resources(s)
    ]
    assert s3_resources
    for resource in s3_resources:
        assert bucket_id in resource  # never the source bucket
        assert SOURCE_BUCKET_NAME not in resource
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
