"""Twilio WhatsApp notification client."""

from __future__ import annotations

import logging

from twilio.rest import Client

from src import config
from src.state_manager import PendingComment

logger = logging.getLogger(__name__)


def _client() -> Client:
    return Client(config.TWILIO_ACCOUNT_SID, config.TWILIO_AUTH_TOKEN)


def send_suggestion(item: PendingComment) -> str:
    """
    Send a WhatsApp message to the owner with the post details and suggested comment.
    Returns the Twilio message SID.
    """
    body = _format_message(item)
    message = _client().messages.create(
        from_=config.TWILIO_WHATSAPP_FROM,
        to=config.TWILIO_WHATSAPP_TO,
        body=body,
    )
    logger.info("WhatsApp message sent for item %s — SID: %s", item.id, message.sid)
    return message.sid


def _format_message(item: PendingComment) -> str:
    """Format the WhatsApp notification message."""
    # Truncate suggested comment for readability
    comment_preview = item.suggested_comment
    if len(comment_preview) > 600:
        comment_preview = comment_preview[:597] + "..."

    return (
        f"*🚀 {config.APP_NAME} Marketing*\n"
        f"─────────────────────\n"
        f"*📌 Post:* {item.post_title}\n"
        f"*📍 Subreddit:* r/{item.subreddit}\n"
        f"*🔗 Link:* {item.post_url}\n"
        f"─────────────────────\n"
        f"*💬 Suggested comment:*\n"
        f"{comment_preview}\n"
        f"─────────────────────\n"
        f"*Post ID: {item.id}*\n\n"
        f"Reply with:\n"
        f"• *{item.id} YES* — post as-is\n"
        f"• *{item.id} NO* — skip this post\n"
        f"• *{item.id} <your text>* — post your custom reply"
    )
