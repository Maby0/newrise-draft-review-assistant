"""AWS Bedrock client for post analysis and comment generation.

boto3 authentication:
  On Lambda  → uses the execution role (AWS_ACCESS_KEY_ID / SECRET not set).
  Locally    → uses explicit keys from config if present, otherwise falls back
               to ~/.aws/credentials or the default credential chain.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

import boto3

from src import config

logger = logging.getLogger(__name__)

_ANALYSIS_SYSTEM_PROMPT = """You are a sharp marketing analyst for a startup called {app_name}.

About the app:
{app_description}

App URL: {app_url}
Target audience: {app_target_audience}

Your task is to evaluate Reddit posts and decide whether commenting would be a genuine,
valuable contribution — either by helping the poster discover {app_name}, or by participating
meaningfully in the discussion in a way that naturally showcases what {app_name} offers.

Criteria for a WORTHY post:
- The poster is describing a problem or need that {app_name} directly solves
- The post is asking for tool/product recommendations in {app_name}'s category
- It's an entrepreneurial discussion where sharing {app_name} adds real value
- The thread is genuinely relevant to {app_target_audience}

Criteria for NOT worthy:
- The post has nothing to do with {app_name}'s use-case
- Commenting would feel forced or spammy
- The post already has many similar product recommendations
- It's a meme, news article, or rant with no actionable angle

Respond with ONLY valid JSON in this exact format:
{{
  "worthy": true or false,
  "score": 1-10,
  "reason": "one short sentence explaining your decision"
}}"""

_COMMENT_SYSTEM_PROMPT = """You are a thoughtful, authentic founder of {app_name} engaging on Reddit.

About {app_name}:
{app_description}

App URL: {app_url}
Target audience: {app_target_audience}

Your goal is to write a comment that:
1. Feels natural and adds genuine value to the conversation — NOT a sales pitch
2. Briefly mentions {app_name} as a solution in context, with the URL
3. Matches the tone of the subreddit (startup/entrepreneurial communities value authenticity)
4. Is concise — ideally 3-6 sentences
5. Acknowledges the poster's situation before introducing {app_name}
6. Includes a soft call-to-action (e.g. "Happy to answer any questions" or "feel free to check it out")

Do NOT:
- Open with "As the founder of {app_name}..." (it's too formal)
- Be overly promotional or use marketing buzzwords
- Write more than 150 words

Respond with ONLY the comment text — no JSON, no explanation, no preamble."""


def _bedrock_client():
    """
    Return a boto3 bedrock-runtime client.
    On Lambda the execution role provides credentials automatically.
    Locally we pass explicit keys only when they are set in the environment.
    """
    kwargs: dict = {"region_name": config.AWS_REGION}
    if config.AWS_ACCESS_KEY_ID and config.AWS_SECRET_ACCESS_KEY:
        kwargs["aws_access_key_id"] = config.AWS_ACCESS_KEY_ID
        kwargs["aws_secret_access_key"] = config.AWS_SECRET_ACCESS_KEY
    return boto3.client("bedrock-runtime", **kwargs)


def _invoke(prompt: str, system: str, max_tokens: int = 512) -> str:
    body = {
        "anthropic_version": "bedrock-2023-05-31",
        "max_tokens": max_tokens,
        "system": system,
        "messages": [{"role": "user", "content": prompt}],
    }
    response = _bedrock_client().invoke_model(
        modelId=config.BEDROCK_MODEL_ID,
        body=json.dumps(body),
    )
    result = json.loads(response["body"].read())
    return result["content"][0]["text"].strip()


def _build_system(template: str) -> str:
    return template.format(
        app_name=config.APP_NAME,
        app_description=config.APP_DESCRIPTION,
        app_url=config.APP_URL,
        app_target_audience=config.APP_TARGET_AUDIENCE,
    )


@dataclass
class AnalysisResult:
    worthy: bool
    score: int
    reason: str


def analyze_post(title: str, subreddit: str, body: str = "") -> AnalysisResult:
    """Ask Bedrock whether this post is worth commenting on."""
    post_snippet = body[:500] if body else "(link/image post — no body text)"
    prompt = (
        f"Subreddit: r/{subreddit}\n"
        f"Post title: {title}\n"
        f"Post body (excerpt): {post_snippet}\n\n"
        "Should I comment on this post?"
    )
    system = _build_system(_ANALYSIS_SYSTEM_PROMPT)
    try:
        raw = _invoke(prompt, system, max_tokens=256)
        raw = re.sub(r"^```[a-z]*\n?", "", raw).rstrip("```").strip()
        data = json.loads(raw)
        return AnalysisResult(
            worthy=bool(data.get("worthy", False)),
            score=int(data.get("score", 0)),
            reason=data.get("reason", ""),
        )
    except (json.JSONDecodeError, KeyError) as exc:
        logger.warning("Failed to parse Bedrock analysis response: %s", exc)
        return AnalysisResult(worthy=False, score=0, reason="Parse error")


def generate_comment(title: str, subreddit: str, body: str = "") -> str:
    """Ask Bedrock to draft a marketing comment for this post."""
    post_snippet = body[:800] if body else "(link/image post — no body text)"
    prompt = (
        f"Subreddit: r/{subreddit}\n"
        f"Post title: {title}\n"
        f"Post body (excerpt): {post_snippet}\n\n"
        "Draft a comment I can post on this thread."
    )
    system = _build_system(_COMMENT_SYSTEM_PROMPT)
    return _invoke(prompt, system, max_tokens=512)
