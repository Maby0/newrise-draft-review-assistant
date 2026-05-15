"""
Feed scanner — the main entry point.

Run manually or via cron:
    python -m scripts.scan_feed

Suggested cron (every 2 hours):
    0 */2 * * * cd /path/to/newrise-marketing && .venv/bin/python -m scripts.scan_feed >> logs/scan.log 2>&1
"""

from __future__ import annotations

import logging
import os
import sys

# Allow running as `python -m scripts.scan_feed` from the project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import bedrock_client, config, reddit_client, state_manager, whatsapp_client

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s — %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("scan_feed")


def main() -> None:
    state_manager.init_db()
    logger.info(
        "Starting feed scan (limit=%d, min_score=%d)",
        config.SCAN_LIMIT,
        config.MIN_WORTHY_SCORE,
    )

    posts = reddit_client.get_feed_posts(limit=config.SCAN_LIMIT)
    logger.info("Fetched %d posts", len(posts))

    new_posts = [p for p in posts if not state_manager.is_post_processed(p.id)]
    logger.info("%d posts are new (not yet scanned)", len(new_posts))

    worthy_count = 0
    skipped_count = 0
    error_count = 0

    for post in new_posts:
        logger.info("Analyzing: [%s] %s", post.subreddit, post.title)

        try:
            analysis = bedrock_client.analyze_post(
                title=post.title,
                subreddit=post.subreddit,
                body=post.body,
            )
        except Exception as exc:
            logger.error("Bedrock analysis failed for post %s: %s", post.id, exc)
            error_count += 1
            continue

        logger.info(
            "  → worthy=%s score=%d/10 reason=%s",
            analysis.worthy,
            analysis.score,
            analysis.reason,
        )

        if not analysis.worthy or analysis.score < config.MIN_WORTHY_SCORE:
            state_manager.mark_post_processed(post.id, was_worthy=False)
            skipped_count += 1
            continue

        # Generate a comment draft
        try:
            comment = bedrock_client.generate_comment(
                title=post.title,
                subreddit=post.subreddit,
                body=post.body,
            )
        except Exception as exc:
            logger.error("Comment generation failed for post %s: %s", post.id, exc)
            state_manager.mark_post_processed(post.id, was_worthy=True)
            error_count += 1
            continue

        # Save to DB
        item_id = state_manager.add_pending(
            post_id=post.id,
            post_title=post.title,
            subreddit=post.subreddit,
            post_url=post.url,
            suggested_comment=comment,
            post_body=post.body,
        )
        state_manager.mark_post_processed(post.id, was_worthy=True)
        worthy_count += 1

        logger.info("  → Saved as pending item %s", item_id)

    # Send WhatsApp notifications for any unsent pending items
    # (sends the oldest one first; the webhook will chain the rest)
    unsent = state_manager.get_oldest_unsent_pending()
    if unsent:
        try:
            whatsapp_client.send_suggestion(unsent)
            state_manager.mark_whatsapp_sent(unsent.id)
            logger.info("WhatsApp notification sent for item %s", unsent.id)
        except Exception as exc:
            logger.error("Failed to send WhatsApp notification: %s", exc)

    logger.info(
        "Scan complete — worthy: %d | skipped: %d | errors: %d",
        worthy_count,
        skipped_count,
        error_count,
    )


def lambda_handler(event, context):
    """AWS Lambda entry point — EventBridge calls this on schedule."""
    main()


if __name__ == "__main__":
    main()
