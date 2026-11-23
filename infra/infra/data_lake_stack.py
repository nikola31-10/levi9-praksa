from aws_cdk import Stack
from constructs import Construct


class DataLakeStack(Stack):
    """S3 data lake for the Lviv pipeline (bronze/, silver/, gold/)."""

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)
