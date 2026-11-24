#!/usr/bin/env python3
import os

import aws_cdk as cdk

from infra.data_lake_stack import STACK_NAME, DataLakeStack

REGION = "eu-north-1"

app = cdk.App()
DataLakeStack(
    app,
    STACK_NAME,
    # Account comes from the active AWS profile; never hardcode it.
    env=cdk.Environment(account=os.getenv("CDK_DEFAULT_ACCOUNT"), region=REGION),
)

app.synth()
