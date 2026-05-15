"""
Reddit client with a two-mode design:

READ  (get_feed_posts) — uses Reddit's unauthenticated public JSON endpoints.
      No API key or app registration required. Falls back to PRAW if credentials
      are present and you want to use your personalised front page instead.

WRITE (post_comment)   — uses PRAW with script-app credentials.
      Requires an approved Reddit API app. If credentials are missing, raises a
      clear error so the caller can decide whether to skip posting.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import httpx

from src import config

logger = logging.getLogger(__name__)

# Reddit rate-limits unauthenticated requests to ~1 req/sec.
# We stay well under that by sleeping between subreddit fetches.
_REQUEST_DELAY_SECS = 2

_HEADERS = {
    "User-Agent": config.REDDIT_USER_AGENT,
    "Accept": "application/json",
}


@dataclass
class RedditPost:
    id: str
    title: str
    subreddit: str
    url: str
    permalink: str
    body: str
    score: int
    num_comments: int


# ── Reading (no API key required) ─────────────────────────────────────────────


def get_feed_posts(limit: int = 50) -> list[RedditPost]:
    """
    Fetch hot posts from configured subreddits using Reddit's public JSON API.
    No app credentials needed — works with zero setup.

    Fetches each subreddit separately and deduplicates by post ID so that
    cross-posts don't appear twice.
    """
    seen: set[str] = set()
    posts: list[RedditPost] = []

    # Reddit allows multireddit-style combined URLs (sub1+sub2+sub3), but
    # unauthenticated access works more reliably per-subreddit for larger lists.
    per_sub = max(1, limit // len(config.REDDIT_SUBREDDITS))

    with httpx.Client(headers=_HEADERS, timeout=15) as client:
        for subreddit in config.REDDIT_SUBREDDITS:
            url = f"https://www.reddit.com/r/{subreddit}/hot.json?limit={per_sub}"
            try:
                response = client.get(url)
                response.raise_for_status()
                data = response.json()
            except Exception as exc:
                logger.warning("Failed to fetch r/%s: %s", subreddit, exc)
                time.sleep(_REQUEST_DELAY_SECS)
                continue

            for child in data.get("data", {}).get("children", []):
                post = child.get("data", {})
                post_id = post.get("id", "")

                # Skip stickied mod posts and duplicates
                if post.get("stickied") or post_id in seen:
                    continue

                seen.add(post_id)
                permalink = post.get("permalink", "")
                posts.append(
                    RedditPost(
                        id=post_id,
                        title=post.get("title", ""),
                        subreddit=post.get("subreddit", subreddit),
                        url=f"https://www.reddit.com{permalink}",
                        permalink=permalink,
                        body=post.get("selftext", "")[:2000],
                        score=post.get("score", 0),
                        num_comments=post.get("num_comments", 0),
                    )
                )

            logger.debug("Fetched %d posts from r/%s", len(posts), subreddit)
            time.sleep(_REQUEST_DELAY_SECS)

    logger.info(
        "Fetched %d total posts across %d subreddits",
        len(posts),
        len(config.REDDIT_SUBREDDITS),
    )
    return posts


# ── Writing (requires approved Reddit API app) ────────────────────────────────


def post_comment(post_id: str, comment_text: str) -> str:
    """
    Post a top-level comment on a Reddit submission using PRAW.

    Requires REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET, REDDIT_USERNAME, and
    REDDIT_PASSWORD to be set. Raises RuntimeError with a clear message if
    credentials are missing (so callers can decide whether to skip posting).

    Returns the new comment's ID.
    """
    _assert_credentials()

    import praw  # imported here so the rest of the module works without praw creds

    reddit = praw.Reddit(
        client_id=config.REDDIT_CLIENT_ID,
        client_secret=config.REDDIT_CLIENT_SECRET,
        username=config.REDDIT_USERNAME,
        password=config.REDDIT_PASSWORD,
        user_agent=config.REDDIT_USER_AGENT,
    )
    submission = reddit.submission(id=post_id)
    comment = submission.reply(comment_text)
    logger.info(
        "Posted comment %s on post %s (r/%s)",
        comment.id,
        post_id,
        submission.subreddit.display_name,
    )
    return comment.id


def credentials_available() -> bool:
    """Return True if Reddit API credentials are configured."""
    return bool(
        config.REDDIT_CLIENT_ID
        and config.REDDIT_CLIENT_SECRET
        and config.REDDIT_USERNAME
        and config.REDDIT_PASSWORD
    )


def _assert_credentials() -> None:
    if not credentials_available():
        raise RuntimeError(
            "Reddit API credentials are not configured. "
            "Set REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET, REDDIT_USERNAME, and "
            "REDDIT_PASSWORD in .env to enable comment posting. "
            "See README for how to request Reddit API access."
        )
