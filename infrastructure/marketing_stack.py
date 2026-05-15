"""
CDK stack for the NewRise Marketing Reddit bot.

Provisions:
  - Two DynamoDB tables  (processed posts + pending comments)
  - Two Lambda functions (scanner + webhook)
  - EventBridge schedule (scanner every 2 hours)
  - Lambda Function URL  (Twilio posts here with WhatsApp replies)
  - IAM grants           (DynamoDB RW + Bedrock InvokeModel)
  - CloudWatch log retention

Secrets & config are read from the local .env file at synth/deploy time
and injected as Lambda environment variables (encrypted at rest by Lambda's
default AWS-managed KMS key).  For a team deployment, swap this out for
SSM SecureString runtime fetching.
"""

from __future__ import annotations

import os

from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
)
from aws_cdk import (
    aws_dynamodb as dynamodb,
)
from aws_cdk import (
    aws_events as events,
)
from aws_cdk import (
    aws_events_targets as targets,
)
from aws_cdk import (
    aws_iam as iam,
)
from aws_cdk import (
    aws_lambda as lambda_,
)
from aws_cdk import (
    aws_logs as logs,
)
from aws_cdk.aws_lambda_python_alpha import BundlingOptions, PythonFunction
from constructs import Construct
from dotenv import dotenv_values

# Files / dirs that should never be bundled into the Lambda ZIP
_BUNDLE_EXCLUDES = [
    ".git",
    ".venv",
    "venv",
    ".env",
    "cdk.out",
    "__pycache__",
    "*.pyc",
    "data",
    "wiki",
    "infrastructure",
    "app.py",
    "cdk_requirements.txt",
    "README.md",
]


class MarketingStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # ── Load .env ─────────────────────────────────────────────────────────
        env_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
        if not os.path.exists(env_file):
            raise FileNotFoundError(
                f".env file not found at {env_file}.\n"
                "Copy .env.example → .env and populate it before running cdk deploy."
            )
        cfg = dotenv_values(env_file)

        def _require(key: str) -> str:
            val = cfg.get(key) or os.environ.get(key, "")
            if not val:
                raise ValueError(
                    f"Required config key '{key}' is missing from .env. "
                    "See .env.example for reference."
                )
            return val

        # ── DynamoDB tables ───────────────────────────────────────────────────
        processed_posts = dynamodb.Table(
            self,
            "ProcessedPosts",
            table_name="newrise-processed-posts",
            partition_key=dynamodb.Attribute(
                name="post_id", type=dynamodb.AttributeType.STRING
            ),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            # Keep data even if the stack is deleted — posts are historical records
            removal_policy=RemovalPolicy.RETAIN,
        )

        pending_comments = dynamodb.Table(
            self,
            "PendingComments",
            table_name="newrise-pending-comments",
            partition_key=dynamodb.Attribute(
                name="id", type=dynamodb.AttributeType.STRING
            ),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.RETAIN,
        )

        # ── Shared Lambda environment ─────────────────────────────────────────
        #
        # AWS_ACCESS_KEY_ID / SECRET are intentionally omitted — Lambda uses
        # its execution role instead of long-lived credentials.
        # AWS_REGION is set automatically by the Lambda runtime.
        #
        shared_env: dict[str, str] = {
            # Reddit (credentials optional — only needed for posting comments)
            "REDDIT_CLIENT_ID": cfg.get("REDDIT_CLIENT_ID", ""),
            "REDDIT_CLIENT_SECRET": cfg.get("REDDIT_CLIENT_SECRET", ""),
            "REDDIT_USERNAME": cfg.get("REDDIT_USERNAME", ""),
            "REDDIT_PASSWORD": cfg.get("REDDIT_PASSWORD", ""),
            "REDDIT_USER_AGENT": cfg.get(
                "REDDIT_USER_AGENT", "NewRiseMarketingBot/1.0"
            ),
            "REDDIT_SUBREDDITS": cfg.get(
                "REDDIT_SUBREDDITS",
                "startups,SaaS,Entrepreneur,indiehackers,EntrepreneurRideAlong,microsaas,SmallBusiness",
            ),
            # App context (drives Bedrock prompts)
            "APP_NAME": cfg.get("APP_NAME", "NewRise"),
            "APP_DESCRIPTION": _require("APP_DESCRIPTION"),
            "APP_URL": cfg.get("APP_URL", ""),
            "APP_TARGET_AUDIENCE": cfg.get(
                "APP_TARGET_AUDIENCE", "startups and founders"
            ),
            # Bedrock
            "BEDROCK_MODEL_ID": cfg.get(
                "BEDROCK_MODEL_ID", "anthropic.claude-3-5-haiku-20241022-v1:0"
            ),
            # Twilio
            "TWILIO_ACCOUNT_SID": _require("TWILIO_ACCOUNT_SID"),
            "TWILIO_AUTH_TOKEN": _require("TWILIO_AUTH_TOKEN"),
            "TWILIO_WHATSAPP_FROM": _require("TWILIO_WHATSAPP_FROM"),
            "TWILIO_WHATSAPP_TO": _require("TWILIO_WHATSAPP_TO"),
            # Scan knobs
            "SCAN_LIMIT": cfg.get("SCAN_LIMIT", "50"),
            "MIN_WORTHY_SCORE": cfg.get("MIN_WORTHY_SCORE", "6"),
            # DynamoDB table names (resolved from CDK, not .env)
            "PROCESSED_POSTS_TABLE": processed_posts.table_name,
            "PENDING_COMMENTS_TABLE": pending_comments.table_name,
        }

        bundling = BundlingOptions(asset_excludes=_BUNDLE_EXCLUDES)

        # ── Scanner Lambda ────────────────────────────────────────────────────
        scanner_fn = PythonFunction(
            self,
            "ScannerFunction",
            function_name="newrise-scanner",
            description="Scans Reddit subreddits and queues worthy posts for review",
            entry=".",  # project root (contains requirements.txt)
            index="scripts/scan_feed.py",
            handler="lambda_handler",
            runtime=lambda_.Runtime.PYTHON_3_12,
            timeout=Duration.minutes(5),  # allow time for all posts + Bedrock calls
            memory_size=256,
            environment=shared_env,
            log_retention=logs.RetentionDays.ONE_WEEK,
            bundling=bundling,
        )

        # ── Webhook Lambda ────────────────────────────────────────────────────
        webhook_fn = PythonFunction(
            self,
            "WebhookFunction",
            function_name="newrise-webhook",
            description="Receives Twilio WhatsApp replies and posts approved comments to Reddit",
            entry=".",
            index="src/webhook_server.py",
            handler="handler",  # Mangum adapter defined at module level
            runtime=lambda_.Runtime.PYTHON_3_12,
            timeout=Duration.seconds(29),  # Twilio expects a response within 30 s
            memory_size=256,
            environment=shared_env,
            log_retention=logs.RetentionDays.ONE_WEEK,
            bundling=bundling,
        )

        # ── IAM permissions ───────────────────────────────────────────────────
        for fn in (scanner_fn, webhook_fn):
            processed_posts.grant_read_write_data(fn)
            pending_comments.grant_read_write_data(fn)

            # Bedrock foundation-model ARNs use an empty account segment (::)
            fn.add_to_role_policy(
                iam.PolicyStatement(
                    actions=["bedrock:InvokeModel"],
                    resources=[f"arn:aws:bedrock:{self.region}::foundation-model/*"],
                )
            )

        # ── EventBridge schedule (scanner every 2 hours) ──────────────────────
        events.Rule(
            self,
            "ScanSchedule",
            rule_name="newrise-scan-schedule",
            description="Triggers the NewRise feed scanner every 2 hours",
            schedule=events.Schedule.rate(Duration.hours(2)),
            targets=[targets.LambdaFunction(scanner_fn)],
        )

        # ── Lambda Function URL (Twilio webhook endpoint) ─────────────────────
        #
        # auth_type=NONE because Twilio signs its requests with HMAC-SHA1
        # in the X-Twilio-Signature header — validated at the application layer.
        #
        webhook_url = webhook_fn.add_function_url(
            auth_type=lambda_.FunctionUrlAuthType.NONE,
        )

        # ── Stack outputs ─────────────────────────────────────────────────────
        CfnOutput(
            self,
            "WebhookUrl",
            value=webhook_url.url,
            description=(
                "Paste this into Twilio → WhatsApp Sandbox → "
                "'When a message comes in' (HTTP POST)"
            ),
        )
        CfnOutput(self, "ProcessedPostsTable", value=processed_posts.table_name)
        CfnOutput(self, "PendingCommentsTable", value=pending_comments.table_name)
