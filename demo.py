"""
Demo script — seeds the database with sample API usage data and budgets.
Run: python demo.py
"""

import requests
import random
from datetime import datetime, timedelta

BASE = "http://localhost:8000"

PROVIDERS = [
    ("openai", "gpt-4o", 800, 400),
    ("openai", "gpt-4o-mini", 500, 250),
    ("openai", "gpt-3.5-turbo", 300, 150),
    ("anthropic", "claude-sonnet-4", 600, 300),
    ("anthropic", "claude-haiku-4", 200, 100),
    ("cohere", "command-r", 400, 200),
]

PROJECTS = ["customer-support-bot", "content-generator", "code-reviewer", "data-extractor"]

print("Creating demo budgets...")
budgets = [
    {"name": "OpenAI Monthly", "provider": "openai", "monthly_limit_usd": 50, "alert_threshold_pct": 80},
    {"name": "Anthropic Monthly", "provider": "anthropic", "monthly_limit_usd": 30, "alert_threshold_pct": 75},
    {"name": "Content Generator Project", "project": "content-generator", "monthly_limit_usd": 20, "alert_threshold_pct": 90},
]

for b in budgets:
    r = requests.post(f"{BASE}/budgets", json=b)
    if r.status_code in (200, 409):
        print(f"  Budget '{b['name']}': {'created' if r.status_code==200 else 'already exists'}")
    else:
        print(f"  Budget '{b['name']}' error: {r.status_code}")

print("\nSeeding usage records (last 30 days)...")
count = 0
for days_ago in range(30, 0, -1):
    ts = datetime.utcnow() - timedelta(days=days_ago)
    daily_calls = random.randint(3, 15)
    for _ in range(daily_calls):
        provider, model, avg_in, avg_out = random.choice(PROVIDERS)
        record = {
            "provider": provider,
            "model": model,
            "input_tokens": int(random.gauss(avg_in, avg_in * 0.3)),
            "output_tokens": int(random.gauss(avg_out, avg_out * 0.3)),
            "project": random.choice(PROJECTS),
            "user_id": f"user_{random.randint(1,5)}",
        }
        record["input_tokens"] = max(1, record["input_tokens"])
        record["output_tokens"] = max(1, record["output_tokens"])
        r = requests.post(f"{BASE}/usage", json=record)
        if r.status_code == 200:
            count += 1

print(f"  Seeded {count} usage records")

print("\nFetching monthly summary...")
r = requests.get(f"{BASE}/summary?period=month&group_by=provider")
data = r.json()
print(f"  Total spend this month: ${data['total_cost_usd']:.6f}")
for b in data["breakdown"]:
    print(f"  {b['group_key']:20s}  {b['requests']:4d} requests  ${b['total_cost_usd']:.6f}")

print("\nBudget status:")
r = requests.get(f"{BASE}/budgets")
for b in r.json():
    print(f"  [{b['status'].upper():8s}] {b['name']:30s}  {b['pct_used']:.1f}% used  (${b['current_spend_usd']:.4f} / ${b['monthly_limit_usd']})")

print(f"\nDone! Visit http://localhost:8000 for the dashboard.")
