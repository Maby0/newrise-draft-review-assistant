"""
FastAPI webhook server that receives Twilio WhatsApp replies and
processes pending comment approvals.

Run with:
    uvicorn src.webhook_server:app --host 0.0.0.0 --port 8000 --reload

Twilio must be configured to POST to:
    <your public URL>/webhook/whatsapp
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Form
from fastapi.responses import PlainTextResponse
from mangum import Mangum

from src import reddit_client, state_manager, whatsapp_client

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(title="Newrise Marketing Webhook")


# ── Health check ──────────────────────────────────────────────────────────────


@app.get("/health")
def health():
    return {"status": "ok"}


# ── Twilio WhatsApp webhook ───────────────────────────────────────────────────


@app.post("/webhook/whatsapp", response_class=PlainTextResponse)
async def whatsapp_webhook(
    Body: str = Form(default=""),
    From: str = Form(default=""),
):
    """
    Twilio posts here when the user sends a WhatsApp message.

    Expected reply format:
        <ID> YES            → post the suggested comment
        <ID> NO             → skip / discard
        <ID> <custom text>  → post the custom text instead
    """
    message = Body.strip()
    logger.info("Incoming WhatsApp from %s: %r", From, message)

    parts = message.split(None, 2)  # Split into at most 3 parts
    if len(parts) < 2:
        return _twiml_reply(
            "⚠️ Couldn't parse your reply. Use the format: *ID YES*, *ID NO*, or *ID your custom comment*."
        )

    item_id = parts[0].upper()
    action = parts[1].upper()
    custom_text = parts[2].strip() if len(parts) == 3 else ""

    item = state_manager.get_pending(item_id)

    if item is None:
        return _twiml_reply(
            f"⚠️ No pending post found with ID *{item_id}*. It may have already been processed."
        )

    if item.status != "pending":
        return _twiml_reply(
            f"⚠️ Post *{item_id}* has already been {item.status}. Nothing to do."
        )

    # ── NO: skip ─────────────────────────────────────────────────────────────
    if action == "NO":
        state_manager.update_status(item_id, "skipped")
        logger.info("Item %s skipped.", item_id)
        reply = f"✅ Skipped post *{item_id}*.\n\n_{item.post_title}_"
        _maybe_send_next_pending(item_id)
        return _twiml_reply(reply)

    # ── YES: post suggested comment ───────────────────────────────────────────
    if action == "YES":
        comment_to_post = item.suggested_comment
        final_status = "approved"
    else:
        # Treat everything after the ID as a custom comment
        # e.g. "AB3C I'd actually phrase this differently..."
        # Recombine action + custom_text since the split was at 3 parts
        comment_to_post = (action + (" " + custom_text if custom_text else "")).strip()
        # If it looks like they passed the whole custom comment starting from word 2
        if len(parts) == 3:
            comment_to_post = parts[1] + " " + parts[2]
        final_status = "modified"

    try:
        reddit_comment_id = reddit_client.post_comment(item.post_id, comment_to_post)
        state_manager.update_status(
            item_id,
            status="posted",
            final_comment=comment_to_post,
            reddit_comment_id=reddit_comment_id,
        )
        comment_url = f"https://www.reddit.com/r/{item.subreddit}/comments/{item.post_id}/_/{reddit_comment_id}/"
        reply = (
            f"✅ Comment posted on r/{item.subreddit}!\n"
            f"🔗 {comment_url}\n\n"
            f"_{item.post_title}_"
        )
        logger.info("Item %s posted as Reddit comment %s", item_id, reddit_comment_id)
    except Exception as exc:
        state_manager.update_status(item_id, "failed")
        reply = f"❌ Failed to post comment for *{item_id}*: {exc}"
        logger.error("Failed to post comment for item %s: %s", item_id, exc)

    _maybe_send_next_pending(item_id)
    return _twiml_reply(reply)


# ── Helpers ───────────────────────────────────────────────────────────────────


def _twiml_reply(message: str) -> PlainTextResponse:
    """Return a TwiML MessagingResponse that sends a WhatsApp reply."""
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        f"<Message>{message}</Message>"
        "</Response>"
    )
    return PlainTextResponse(content=xml, media_type="application/xml")


# ── Lambda / Mangum entry point ──────────────────────────────────────────────
# Mangum translates Lambda Function URL events → ASGI → FastAPI.
# For local dev, run with uvicorn directly (handler is ignored).
handler = Mangum(app)


def _maybe_send_next_pending(just_processed_id: str) -> None:
    """After processing an item, automatically send the next unsent pending one."""
    next_item = state_manager.get_oldest_unsent_pending()
    if next_item:
        try:
            whatsapp_client.send_suggestion(next_item)
            state_manager.mark_whatsapp_sent(next_item.id)
            logger.info("Auto-sent next pending item %s", next_item.id)
        except Exception as exc:
            logger.error("Failed to send next pending item %s: %s", next_item.id, exc)
