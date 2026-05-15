# Newrise Marketing — Wiki Index

## Purpose

Automated Reddit marketing assistant that monitors curated subreddits, uses AWS Bedrock (Claude) to decide whether to engage with posts, drafts comments, and routes them through a WhatsApp confirmation loop before posting.

## Pages

- [Architecture](./architecture.md) — component responsibilities, data flow, state machine

## Quick Reference

| Concept                           | Location                 |
| --------------------------------- | ------------------------ |
| Entry point (feed scan)           | `scripts/scan_feed.py`   |
| Webhook server (WhatsApp replies) | `src/webhook_server.py`  |
| State / DB layer                  | `src/state_manager.py`   |
| Reddit API wrapper                | `src/reddit_client.py`   |
| Bedrock (AI) wrapper              | `src/bedrock_client.py`  |
| Twilio WhatsApp wrapper           | `src/whatsapp_client.py` |
| All env vars                      | `.env.example`           |
