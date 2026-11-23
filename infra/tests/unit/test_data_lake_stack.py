import aws_cdk as cdk
from aws_cdk import assertions

from infra.data_lake_stack import DataLakeStack


def test_stack_synthesizes():
    app = cdk.App()
    stack = DataLakeStack(app, "DataLakeStack")
    assertions.Template.from_stack(stack)
