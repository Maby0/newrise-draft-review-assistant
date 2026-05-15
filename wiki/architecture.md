# Architecture

## Components

### `scripts/scan_feed.py` — Feed Scanner

- Runs every 2 hours via **EventBridge** → **Lambda** (also runnable locally)
- Pulls recent hot posts from configured subreddits via PRAW
- Skips posts already seen (tracked in `processed_posts` DynamoDB table)
- Calls Bedrock to score each post and generate a draft comment
- Saves worthy posts to `pending_comments` DynamoDB table
- Sends the first unsent pending item via WhatsApp

### `src/reddit_client.py`

- Wraps PRAW using script-type OAuth (username + password)
- `get_feed_posts(limit)` — fetches hot posts from configured subreddits
- `post_comment(post_id, text)` — posts a comment and returns the comment ID

### `src/bedrock_client.py`

- Wraps AWS Bedrock using boto3 (`anthropic.claude-3-5-haiku` model)
- `analyze_post(title, subreddit, body)` — returns `AnalysisResult(worthy, score, reason)`
- `generate_comment(title, subreddit, body)` — returns drafted comment text
- App context (name, description, URL) injected via config
- **IAM-aware**: passes explicit keys locally, uses execution role on Lambda

### `src/whatsapp_client.py`

- Wraps Twilio API to send WhatsApp messages
- `send_suggestion(item)` — formats and sends a pending comment card
- Message includes a **4-char ID** so the user can reference it in replies

### `src/webhook_server.py` — FastAPI + Mangum

- FastAPI app receives Twilio POST webhook when the user replies on WhatsApp
- **Mangum** adapter (`handler = Mangum(app)`) translates Lambda Function URL events → ASGI
- Parses reply format: `ID YES` | `ID NO` | `ID <custom text>`
- Looks up the pending item, calls `reddit_client.post_comment`, updates state

### `src/state_manager.py` — DynamoDB Persistence

Two tables (provisioned by CDK, `PAY_PER_REQUEST` billing):

- **`newrise-processed-posts`** — post IDs already scanned (idempotent guard)
- **`newrise-pending-comments`** — full state machine per candidate comment

### `infrastructure/marketing_stack.py` — CDK Stack

Provisions all AWS resources. Reads secrets from local `.env` at deploy time
and injects them as Lambda environment variables (encrypted at rest by Lambda KMS).

## Data Flow

```
[EventBridge every 2h] → Lambda: scan_feed.lambda_handler
    → reddit_client.get_feed_posts()
    → for each new post:
        → bedrock_client.analyze_post()        # worthy?
        → bedrock_client.generate_comment()    # draft
        → state_manager.add_pending()          # save to DynamoDB
    → state_manager.get_oldest_unsent_pending()
    → whatsapp_client.send_suggestion()

[user WhatsApp reply]
    → Twilio → Lambda Function URL → webhook_server (Mangum → FastAPI)
        → parse ID + action
        → state_manager.get_pending(id)
        → if YES/custom: reddit_client.post_comment()
        → state_manager.update_status()
        → state_manager.get_oldest_unsent_pending() → next WhatsApp message
```

## Pending Comment State Machine

```
pending → posted    (YES or custom reply → Reddit comment created)
        → skipped   (NO reply)
        → failed    (Reddit API error during posting)
```

## Reply Protocol (WhatsApp)

User replies to any notification with:

- `ABCD YES` — post the suggested comment as-is
- `ABCD NO` — skip this post
- `ABCD <anything else>` — post the custom text as the comment

The 4-char ID is embedded in every WhatsApp notification.

## AWS Infrastructure (CDK)

| Resource                   | Type                     | Purpose                  |
| -------------------------- | ------------------------ | ------------------------ |
| `newrise-scanner`          | Lambda (5m timeout)      | Feed scan, Bedrock calls |
| `newrise-webhook`          | Lambda (29s timeout)     | Twilio reply handler     |
| EventBridge Rule           | `rate(2 hours)`          | Triggers scanner         |
| Lambda Function URL        | HTTPS, auth=NONE         | Twilio webhook endpoint  |
| `newrise-processed-posts`  | DynamoDB PAY_PER_REQUEST | Seen post IDs            |
| `newrise-pending-comments` | DynamoDB PAY_PER_REQUEST | Comment state machine    |
| CloudWatch Log Groups      | 1-week retention         | Lambda logs              |

## Key Invariants

- A `post_id` is only scanned once (idempotent: `attribute_not_exists` condition)
- Comments are never posted without explicit user confirmation
- Lambda uses IAM execution role — no long-lived credentials in the environment
- DynamoDB tables use `RemovalPolicy.RETAIN` — data survives stack deletion
- `status` is a DynamoDB reserved word — always aliased via `ExpressionAttributeNames`

## Environment / Config

Secrets live in `.env` locally (gitignored). CDK reads `.env` at deploy time
and injects values as Lambda env vars. On Lambda, `AWS_REGION` and IAM credentials
are provided automatically by the runtime — they are never set in shared_env.
See `.env.example` for the full reference.
