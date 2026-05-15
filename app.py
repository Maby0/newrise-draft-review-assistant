#!/usr/bin/env python3
"""CDK app entry point."""

import aws_cdk as cdk

from infrastructure.marketing_stack import MarketingStack

app = cdk.App()

MarketingStack(
    app,
    "NewriseMarketing",
    # Pin to a specific account + region so CDK doesn't produce environment-agnostic templates
    env=cdk.Environment(
        account=app.node.try_get_context("account") or None,
        region=app.node.try_get_context("region") or "us-east-1",
    ),
    description="Newrise Marketing — automated Reddit engagement bot",
)

app.synth()
