#!/usr/bin/env python3
import os

import aws_cdk as cdk

from infra.data_lake_stack import DataLakeStack

REGION = "eu-north-1"

app = cdk.App()
DataLakeStack(
    app,
    # The AWS account is shared with other interns, so the stack name must be unique.
    "NikolaDataLakeStack",
    # Account comes from the active AWS profile; never hardcode it.
    env=cdk.Environment(account=os.getenv("CDK_DEFAULT_ACCOUNT"), region=REGION),
)

app.synth()
