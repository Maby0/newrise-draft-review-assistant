"""
DynamoDB-backed state manager for pending comment reviews.

Table names are resolved from environment variables set by CDK:
  PROCESSED_POSTS_TABLE   — tracks every post_id already scanned
  PENDING_COMMENTS_TABLE  — full lifecycle of each candidate comment

boto3 authentication:
  On Lambda  → uses the execution role (no explicit credentials needed).
  Locally    → uses ~/.aws/credentials or environment variables.
"""

from __future__ import annotations

import os
import random
import string
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

import boto3
from boto3.dynamodb.conditions import Attr
from botocore.exceptions import ClientError

# ── Table name resolution ─────────────────────────────────────────────────────
PROCESSED_POSTS_TABLE = os.environ.get(
    "PROCESSED_POSTS_TABLE", "newrise-processed-posts"
)
PENDING_COMMENTS_TABLE = os.environ.get(
    "PENDING_COMMENTS_TABLE", "newrise-pending-comments"
)


# ── Dataclass ─────────────────────────────────────────────────────────────────


@dataclass
class PendingComment:
    id: str
    post_id: str
    post_title: str
    subreddit: str
    post_url: str
    post_body: Optional[str]
    suggested_comment: str
    status: str
    final_comment: Optional[str]
    reddit_comment_id: Optional[str]
    created_at: str
    processed_at: Optional[str]
    whatsapp_sent: bool


# ── Helpers ───────────────────────────────────────────────────────────────────


def _db():
    return boto3.resource("dynamodb")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _generate_id(length: int = 4) -> str:
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=length))


def _item_to_pending(item: dict) -> PendingComment:
    return PendingComment(
        id=item["id"],
        post_id=item["post_id"],
        post_title=item["post_title"],
        subreddit=item["subreddit"],
        post_url=item["post_url"],
        post_body=item.get("post_body"),
        suggested_comment=item["suggested_comment"],
        status=item["status"],
        final_comment=item.get("final_comment"),
        reddit_comment_id=item.get("reddit_comment_id"),
        created_at=item["created_at"],
        processed_at=item.get("processed_at"),
        whatsapp_sent=bool(item.get("whatsapp_sent", False)),
    )


# ── Public API ────────────────────────────────────────────────────────────────


def init_db() -> None:
    """No-op on DynamoDB — tables are provisioned by CDK."""
    pass


def is_post_processed(post_id: str) -> bool:
    table = _db().Table(PROCESSED_POSTS_TABLE)
    response = table.get_item(
        Key={"post_id": post_id},
        ProjectionExpression="post_id",
    )
    return "Item" in response


def mark_post_processed(post_id: str, was_worthy: bool = False) -> None:
    table = _db().Table(PROCESSED_POSTS_TABLE)
    try:
        table.put_item(
            Item={
                "post_id": post_id,
                "scanned_at": _now(),
                "was_worthy": was_worthy,
            },
            # Equivalent to SQLite's INSERT OR IGNORE
            ConditionExpression="attribute_not_exists(post_id)",
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise


def add_pending(
    post_id: str,
    post_title: str,
    subreddit: str,
    post_url: str,
    suggested_comment: str,
    post_body: str = "",
) -> str:
    """Insert a new pending comment. Returns the generated short ID."""
    table = _db().Table(PENDING_COMMENTS_TABLE)
    for _ in range(10):
        item_id = _generate_id()
        try:
            table.put_item(
                Item={
                    "id": item_id,
                    "post_id": post_id,
                    "post_title": post_title,
                    "subreddit": subreddit,
                    "post_url": post_url,
                    "post_body": post_body or None,
                    "suggested_comment": suggested_comment,
                    "status": "pending",
                    "final_comment": None,
                    "reddit_comment_id": None,
                    "created_at": _now(),
                    "processed_at": None,
                    "whatsapp_sent": False,
                },
                ConditionExpression="attribute_not_exists(id)",
            )
            return item_id
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                continue  # ID collision — extremely rare, retry
            raise
    raise RuntimeError(
        "Could not generate a unique pending comment ID after 10 attempts"
    )


def get_pending(item_id: str) -> Optional[PendingComment]:
    table = _db().Table(PENDING_COMMENTS_TABLE)
    response = table.get_item(Key={"id": item_id})
    item = response.get("Item")
    return _item_to_pending(item) if item else None


def get_oldest_unsent_pending() -> Optional[PendingComment]:
    """Return the oldest pending item not yet sent via WhatsApp."""
    table = _db().Table(PENDING_COMMENTS_TABLE)
    response = table.scan(
        FilterExpression=Attr("status").eq("pending") & Attr("whatsapp_sent").eq(False),
    )
    items = response.get("Items", [])
    if not items:
        return None
    items.sort(key=lambda x: x.get("created_at", ""))
    return _item_to_pending(items[0])


def mark_whatsapp_sent(item_id: str) -> None:
    table = _db().Table(PENDING_COMMENTS_TABLE)
    table.update_item(
        Key={"id": item_id},
        UpdateExpression="SET whatsapp_sent = :val",
        ExpressionAttributeValues={":val": True},
    )


def update_status(
    item_id: str,
    status: str,
    final_comment: Optional[str] = None,
    reddit_comment_id: Optional[str] = None,
) -> None:
    table = _db().Table(PENDING_COMMENTS_TABLE)
    # 'status' is a DynamoDB reserved word — alias it via ExpressionAttributeNames
    update_expr = "SET #st = :status, processed_at = :ts"
    expr_names = {"#st": "status"}
    expr_values: dict = {":status": status, ":ts": _now()}

    if final_comment is not None:
        update_expr += ", final_comment = :fc"
        expr_values[":fc"] = final_comment
    if reddit_comment_id is not None:
        update_expr += ", reddit_comment_id = :rcid"
        expr_values[":rcid"] = reddit_comment_id

    table.update_item(
        Key={"id": item_id},
        UpdateExpression=update_expr,
        ExpressionAttributeNames=expr_names,
        ExpressionAttributeValues=expr_values,
    )


def list_pending() -> list[PendingComment]:
    table = _db().Table(PENDING_COMMENTS_TABLE)
    response = table.scan(FilterExpression=Attr("status").eq("pending"))
    items = response.get("Items", [])
    items.sort(key=lambda x: x.get("created_at", ""))
    return [_item_to_pending(i) for i in items]
