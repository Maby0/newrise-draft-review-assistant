# NewRise Marketing — Reddit Engagement Bot

Automatically monitors startup/SaaS subreddits, uses AWS Bedrock (Claude) to decide
whether a post is worth engaging with, drafts a comment, and sends it to you via
WhatsApp for review before posting.

## How It Works

```
[EventBridge every 2h] → Lambda: scan_feed
    → Fetches posts from configured subreddits
    → Bedrock scores each post (1–10) and drafts a comment for worthy ones
    → Saves to DynamoDB, sends you the first pending item via WhatsApp

[you reply on WhatsApp]
    → "AB3C YES"           → posts the suggested comment to Reddit
    → "AB3C NO"            → skips the post
    → "AB3C custom text"   → posts your custom text instead
    → next pending item is automatically sent after each reply

[Twilio webhook] → Lambda Function URL → webhook handler
    → Receives your reply, posts to Reddit (or skips), chains next suggestion
```

---

## Prerequisites

| Requirement      | Notes                                                  |
| ---------------- | ------------------------------------------------------ |
| **Python 3.12+** | For the local venv                                     |
| **Node.js 18+**  | Required by the AWS CDK CLI                            |
| **Docker**       | CDK uses Docker to bundle Lambda packages              |
| **AWS CLI**      | Configured with an IAM user that can deploy CDK stacks |
| **AWS CDK CLI**  | `npm install -g aws-cdk`                               |

The deploying IAM user needs permissions to create Lambda, DynamoDB, IAM roles,
EventBridge rules, and CloudWatch log groups. `AdministratorAccess` works for
personal accounts; scope it down for shared environments.

---

## One-time Setup

### 1. Clone and create virtual environment

```bash
cd newrise-marketing
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
```

### 2. Install app + CDK dependencies

```bash
pip install -r requirements.txt
pip install -r cdk_requirements.txt
```

### 3. Configure `.env`

```bash
cp .env.example .env
```

Edit `.env` and fill in all values:

| Variable                                   | Where to get it                                                                           |
| ------------------------------------------ | ----------------------------------------------------------------------------------------- |
| `REDDIT_CLIENT_ID` / `CLIENT_SECRET`       | [reddit.com/prefs/apps](https://www.reddit.com/prefs/apps) → create a **Script** type app |
| `REDDIT_USERNAME` / `PASSWORD`             | Your Reddit account                                                                       |
| `AWS_ACCESS_KEY_ID` / `SECRET_ACCESS_KEY`  | Local dev only — IAM user with Bedrock access                                             |
| `APP_NAME` / `APP_DESCRIPTION` / `APP_URL` | Your app's details (drives all Bedrock prompts)                                           |
| `TWILIO_ACCOUNT_SID` / `AUTH_TOKEN`        | [console.twilio.com](https://console.twilio.com)                                          |
| `TWILIO_WHATSAPP_FROM`                     | Your Twilio WhatsApp number, e.g. `whatsapp:+14155238886`                                 |
| `TWILIO_WHATSAPP_TO`                       | Your personal number, e.g. `whatsapp:+447700900000`                                       |

> **Tip:** The more precise and honest `APP_DESCRIPTION` is, the better Bedrock's
> relevance scoring and comment drafts will be. Write it as if pitching to a skeptical peer.

### 4. Enable Bedrock model access

AWS Console → Bedrock → Model access → request:

- **Anthropic → Claude 3.5 Haiku**

### 5. Bootstrap CDK (once per AWS account/region)

```bash
cdk bootstrap
```

### 6. Deploy

```bash
cdk deploy
```

CDK reads your `.env`, bundles the Lambda packages via Docker, and prints the
webhook URL at the end:

```
Outputs:
NewRiseMarketing.WebhookUrl = https://abc123.lambda-url.us-east-1.on.aws/
```

### 7. Connect Twilio

1. Go to [Twilio Console → Messaging → Try it out → WhatsApp](https://console.twilio.com/us1/develop/sms/try-it-out/whatsapp-learn)
2. Join the sandbox by sending the join code to the Twilio WhatsApp number
3. Set **"When a message comes in"** → paste the `WebhookUrl` from step 6 (HTTP POST)

> For production: apply for a WhatsApp Business number in Twilio and update
> `TWILIO_WHATSAPP_FROM` in `.env`, then `cdk deploy` again.

---

## Usage

The scanner runs automatically every 2 hours. You can also trigger it manually:

**Invoke the Lambda directly:**

```bash
aws lambda invoke --function-name newrise-scanner --payload '{}' /dev/null
```

**Or run the scanner locally** (uses your `.env` credentials, reads/writes DynamoDB):

```bash
python -m scripts.scan_feed
```

**Run the webhook server locally** (for debugging):

```bash
uvicorn src.webhook_server:app --host 0.0.0.0 --port 8000 --reload
```

---

## Updating config or secrets

Edit `.env` and re-deploy:

```bash
cdk deploy
```

CDK only replaces the Lambda environment variables — no cold-start interruption.

---

## Tuning

| Variable            | Default            | Effect                                               |
| ------------------- | ------------------ | ---------------------------------------------------- |
| `MIN_WORTHY_SCORE`  | `6`                | Raise to `7–8` for fewer, higher-quality suggestions |
| `SCAN_LIMIT`        | `50`               | Posts to fetch per run                               |
| `REDDIT_SUBREDDITS` | see `.env.example` | Add/remove subreddits                                |
| `BEDROCK_MODEL_ID`  | Claude 3.5 Haiku   | Swap for Sonnet for higher quality (costs more)      |

---

## Project Structure

```
newrise-marketing/
├── app.py                     # CDK entry point
├── cdk.json                   # CDK config
├── cdk_requirements.txt       # CDK toolchain deps (local only)
├── requirements.txt           # Lambda + local app deps
├── .env.example               # All env vars documented
├── infrastructure/
│   └── marketing_stack.py     # CDK stack (all AWS resources)
├── scripts/
│   └── scan_feed.py           # Feed scanner + lambda_handler
├── src/
│   ├── config.py              # Env-var config (IAM-aware)
│   ├── reddit_client.py       # PRAW wrapper (fetch + post)
│   ├── bedrock_client.py      # AWS Bedrock Claude wrapper
│   ├── whatsapp_client.py     # Twilio WhatsApp sender
│   ├── state_manager.py       # DynamoDB state (pending / processed)
│   └── webhook_server.py      # FastAPI + Mangum Lambda handler
└── wiki/                      # Architecture docs
```

---

## AWS Resources Provisioned

| Resource                             | Cost                            |
| ------------------------------------ | ------------------------------- |
| 2× Lambda functions                  | ~$0/month (free tier)           |
| EventBridge schedule                 | ~$0/month (free tier)           |
| Lambda Function URL                  | ~$0/month (free tier)           |
| 2× DynamoDB tables (PAY_PER_REQUEST) | ~$0/month (free tier)           |
| CloudWatch Logs (1-week retention)   | ~$0/month                       |
| **Bedrock (Claude 3.5 Haiku)**       | **~$2–5/month** (dominant cost) |

> Both DynamoDB tables use `RemovalPolicy.RETAIN` — they survive `cdk destroy`.

---

## Comment State Machine

```
pending → posted    (YES or custom reply → Reddit comment created)
        → skipped   (NO reply)
        → failed    (Reddit API error)
```

Each pending comment has a 4-character ID (e.g. `AB3C`) referenced in WhatsApp replies.
