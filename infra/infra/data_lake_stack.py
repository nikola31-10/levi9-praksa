from aws_cdk import CfnOutput, RemovalPolicy, Stack
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_deployment as s3deploy
from constructs import Construct

# The AWS account is shared with other interns, so the stack name must be unique.
STACK_NAME = "NikolaDataLakeStack"
MEDALLION_LAYERS = ("bronze", "silver", "gold")


class DataLakeStack(Stack):
    """S3 data lake for the Lviv pipeline (bronze/, silver/, gold/)."""

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        bucket = s3.Bucket(
            self,
            "DataLakeBucket",
            encryption=s3.BucketEncryption.S3_MANAGED,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            versioned=True,
            # Internship sandbox: `cdk destroy` must be able to remove the bucket and its data.
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
        )

        # Owned by the stack so `cdk destroy` removes it (a default log group would be orphaned).
        deployment_logs = logs.LogGroup(
            self,
            "MedallionPrefixesLogs",
            retention=logs.RetentionDays.ONE_WEEK,
            removal_policy=RemovalPolicy.DESTROY,
        )

        # S3 has no real folders; an empty marker object makes each layer prefix visible.
        s3deploy.BucketDeployment(
            self,
            "MedallionPrefixes",
            destination_bucket=bucket,
            sources=[s3deploy.Source.data(f"{layer}/.keep", "") for layer in MEDALLION_LAYERS],
            prune=False,
            retain_on_delete=False,
            log_group=deployment_logs,
        )

        CfnOutput(self, "DataLakeBucketName", value=bucket.bucket_name)
