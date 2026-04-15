# API Cost Radar

> Real-time LLM/API cost monitoring and budget alerts across OpenAI, Anthropic, Cohere, and custom providers.

## The Problem

Teams building AI-powered products often discover massive, unexpected bills at the end of the month. There's no easy way to:
- Track how much each project or feature is spending across different AI providers
- Get alerted *before* you hit your budget limit
- Understand which models/users are driving the most cost

API Cost Radar gives you a single dashboard to log, visualize, and budget every token you spend.

## Features

- **Multi-provider tracking** — OpenAI, Anthropic, Cohere, and custom providers
- **Auto-cost calculation** — Input token counts and auto-computes cost from built-in pricing tables
- **Budget alerts** — Set monthly limits per provider or project; get alerted at configurable thresholds (e.g. 80%)
- **Webhook notifications** — Post alerts to Slack or any HTTP endpoint when budgets are hit
- **Flexible summarization** — Group spend by provider, model, project, or day
- **Live dashboard** — HTML dashboard at `/` showing current month stats
- **REST API** — Easy to integrate into any application or CI pipeline

## Tech Stack

- **Python 3.11+**
- **FastAPI** — REST API framework
- **SQLite** — Zero-config persistent storage
- **Uvicorn** — ASGI server

## Installation

```bash
# Clone the repo
git clone https://github.com/Everaldtah/api-cost-radar.git
cd api-cost-radar

# Create virtualenv (recommended)
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Copy env vars
cp .env.example .env

# Start the server
python main.py
```

Visit **http://localhost:8000** for the dashboard and **http://localhost:8000/docs** for the API.

## Usage

### Log an API call

```bash
curl -X POST http://localhost:8000/usage \
  -H "Content-Type: application/json" \
  -d '{
    "provider": "openai",
    "model": "gpt-4o",
    "input_tokens": 1500,
    "output_tokens": 800,
    "project": "customer-support-bot"
  }'
```

### Get monthly summary by provider

```bash
curl "http://localhost:8000/summary?period=month&group_by=provider"
```

### Create a budget with alerts

```bash
curl -X POST http://localhost:8000/budgets \
  -H "Content-Type: application/json" \
  -d '{
    "name": "OpenAI Monthly",
    "provider": "openai",
    "monthly_limit_usd": 100,
    "alert_threshold_pct": 80,
    "webhook_url": "https://hooks.slack.com/services/YOUR/WEBHOOK"
  }'
```

### Run the demo seed script

```bash
# Start the server first, then in another terminal:
python demo.py
```

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| POST | `/usage` | Log an API usage record |
| GET | `/usage` | Query usage records with filters |
| GET | `/summary` | Spending summary grouped by provider/model/project/day |
| POST | `/budgets` | Create a budget with alert threshold |
| GET | `/budgets` | List budgets with current spend status |
| GET | `/budgets/alerts` | View triggered budget alerts |
| GET | `/pricing` | List built-in provider/model pricing |
| GET | `/` | HTML dashboard |
| GET | `/docs` | Interactive API docs (Swagger) |

## Integration Example

Add this middleware to your FastAPI app to auto-track all OpenAI calls:

```python
import requests

def log_to_radar(provider, model, input_tokens, output_tokens, project=None):
    requests.post("http://localhost:8000/usage", json={
        "provider": provider,
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "project": project
    }, timeout=1)  # fire-and-forget style
```

## Monetization Model

| Tier | Price | Limits |
|------|-------|--------|
| **Free** | $0/mo | 1 project, 10k records/mo, 1 budget |
| **Starter** | $19/mo | 5 projects, 500k records/mo, 10 budgets, email alerts |
| **Growth** | $49/mo | Unlimited projects, 5M records/mo, unlimited budgets, Slack/webhook alerts |
| **Enterprise** | $199/mo | Custom retention, SSO, audit logs, SLA |

**Add-ons**: Team seats ($5/user/mo), data export, custom provider pricing sheets.

## License

MIT
