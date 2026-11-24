from pathlib import Path

from aws_cdk import ArnFormat, Aws, CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_deployment as s3deploy
from aws_cdk import aws_secretsmanager as secretsmanager
from constructs import Construct

# The AWS account is shared with other interns, so the stack name must be unique.
STACK_NAME = "NikolaDataLakeStack"
MEDALLION_LAYERS = ("bronze", "silver", "gold")

# Bronze ingest configuration, passed to the Lambda as environment variables.
SOURCE_BUCKET_NAME = "levi9-praksa-2026-data"  # shared raw data: read-only
CITY_LOCATION = "1979 - Zelena 27, Lviv, Ukraine"
SOURCE_FOLDERS = ("pollution", "weather")
BRONZE_PREFIX = "bronze"

# Tourist estimation API; the bearer token lives in Secrets Manager (same region as the stack).
TOURIST_API_URL = "https://c4frojrhvq24ycydp5s2xxiytq0qjzop.lambda-url.eu-north-1.on.aws/"
TOURIST_SECRET_NAME = "tourist_estimate_token"

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
BRONZE_INGEST_CODE = SRC_DIR / "bronze_ingest"
BRONZE_TOURIST_CODE = SRC_DIR / "bronze_tourist"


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

        self._add_bronze_ingest(bucket)
        self._add_bronze_tourist(bucket)

    def _add_bronze_ingest(self, bucket: s3.Bucket) -> None:
        """Lambda that copies the city's raw files from the source bucket into bronze/."""
        ingest_logs = logs.LogGroup(
            self,
            "BronzeIngestLogs",
            retention=logs.RetentionDays.ONE_WEEK,
            removal_policy=RemovalPolicy.DESTROY,
        )
        ingest = lambda_.Function(
            self,
            "BronzeIngestFunction",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="handler.handler",
            code=lambda_.Code.from_asset(str(BRONZE_INGEST_CODE)),
            # ~4 100 sequential server-side copies for a full run.
            timeout=Duration.minutes(10),
            memory_size=256,
            environment={
                "SOURCE_BUCKET": SOURCE_BUCKET_NAME,
                "TARGET_BUCKET": bucket.bucket_name,
                "CITY_LOCATION": CITY_LOCATION,
                "SOURCE_FOLDERS": ",".join(SOURCE_FOLDERS),
                "BRONZE_PREFIX": BRONZE_PREFIX,
            },
            log_group=ingest_logs,
        )

        # Least privilege: read only the city's folders of the source, write only into bronze/.
        source = s3.Bucket.from_bucket_name(self, "SourceBucket", SOURCE_BUCKET_NAME)
        for folder in SOURCE_FOLDERS:
            source.grant_read(ingest, f"{folder}/{CITY_LOCATION}/*")
        bucket.grant_read(ingest, f"{BRONZE_PREFIX}/*")
        bucket.grant_put(ingest, f"{BRONZE_PREFIX}/*")

        CfnOutput(self, "BronzeIngestFunctionName", value=ingest.function_name)

    def _add_bronze_tourist(self, bucket: s3.Bucket) -> None:
        """Lambda that stores the Tourist API response for a date as bronze/tourist/<date>.json."""
        tourist_logs = logs.LogGroup(
            self,
            "BronzeTouristLogs",
            retention=logs.RetentionDays.ONE_WEEK,
            removal_policy=RemovalPolicy.DESTROY,
        )
        tourist = lambda_.Function(
            self,
            "BronzeTouristFunction",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="handler.handler",
            code=lambda_.Code.from_asset(str(BRONZE_TOURIST_CODE)),
            # Worst case: 4 attempts x 10 s HTTP timeout + 7 s backoff = 47 s.
            timeout=Duration.seconds(90),
            memory_size=128,
            # Only the secret's name; the token is read from Secrets Manager at runtime.
            environment={
                "TARGET_BUCKET": bucket.bucket_name,
                "BRONZE_PREFIX": BRONZE_PREFIX,
                "TOURIST_API_URL": TOURIST_API_URL,
                "TOURIST_SECRET_NAME": TOURIST_SECRET_NAME,
            },
            log_group=tourist_logs,
        )

        # Least privilege: read only the token secret, read/write only bronze/tourist/.
        # Read serves the "already exists" check (List* makes a missing key 404 instead of 403).
        # ${AWS::AccountId}/${AWS::Region} keep the account out of the policy ARN; grant_read on a
        # partial ARN adds the "-??????" suffix that Secrets Manager appends to secret names.
        token_arn = self.format_arn(
            service="secretsmanager",
            resource="secret",
            resource_name=TOURIST_SECRET_NAME,
            arn_format=ArnFormat.COLON_RESOURCE_NAME,
            account=Aws.ACCOUNT_ID,
            region=Aws.REGION,
        )
        token = secretsmanager.Secret.from_secret_partial_arn(self, "TouristTokenSecret", token_arn)
        token.grant_read(tourist)
        tourist_objects = f"{BRONZE_PREFIX}/tourist/*"
        bucket.grant_read(tourist, tourist_objects)
        bucket.grant_put(tourist, tourist_objects)

        CfnOutput(self, "BronzeTouristFunctionName", value=tourist.function_name)
