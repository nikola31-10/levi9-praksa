import aws_cdk as cdk
import pytest
from aws_cdk import assertions

from infra.data_lake_stack import MEDALLION_LAYERS, STACK_NAME, DataLakeStack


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


def test_deployment_log_group_is_deleted_with_stack(template):
    log_groups = template.find_resources("AWS::Logs::LogGroup")
    assert len(log_groups) == 1
    (log_group_id, log_group) = next(iter(log_groups.items()))
    assert log_group["DeletionPolicy"] == "Delete"
    # The BucketDeployment Lambda must write to this log group, not an implicit orphaned one.
    deployment_functions = template.find_resources(
        "AWS::Lambda::Function",
        {"Properties": {"LoggingConfig": {"LogGroup": {"Ref": log_group_id}}}},
    )
    assert len(deployment_functions) == 1
