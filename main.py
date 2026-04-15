"""
api-cost-radar: Multi-provider LLM/API cost monitoring with budget alerts.
Tracks OpenAI, Anthropic, Cohere, and custom provider API usage and costs.
"""

import sqlite3
import os
from datetime import datetime, timedelta
from typing import Optional, List
from contextlib import contextmanager

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
import uvicorn

app = FastAPI(
    title="API Cost Radar",
    description="Monitor LLM/API costs across providers with budget alerts",
    version="1.0.0"
)

DB_PATH = os.getenv("DATABASE_PATH", "api_costs.db")

PROVIDER_PRICING = {
    "openai": {
        "gpt-4o": {"input": 0.0025, "output": 0.01},
        "gpt-4o-mini": {"input": 0.00015, "output": 0.0006},
        "gpt-4-turbo": {"input": 0.01, "output": 0.03},
        "gpt-3.5-turbo": {"input": 0.0005, "output": 0.0015},
        "text-embedding-3-small": {"input": 0.00002, "output": 0.0},
        "text-embedding-3-large": {"input": 0.00013, "output": 0.0},
    },
    "anthropic": {
        "claude-opus-4": {"input": 0.015, "output": 0.075},
        "claude-sonnet-4": {"input": 0.003, "output": 0.015},
        "claude-haiku-4": {"input": 0.0008, "output": 0.004},
    },
    "cohere": {
        "command-r-plus": {"input": 0.003, "output": 0.015},
        "command-r": {"input": 0.0005, "output": 0.0015},
        "embed-english-v3": {"input": 0.0001, "output": 0.0},
    },
    "custom": {}
}


@contextmanager
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_db():
    with get_db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS usage_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                cost_usd REAL NOT NULL,
                project TEXT,
                user_id TEXT,
                request_id TEXT,
                notes TEXT
            );

            CREATE TABLE IF NOT EXISTS budgets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                provider TEXT,
                project TEXT,
                monthly_limit_usd REAL NOT NULL,
                alert_threshold_pct REAL NOT NULL DEFAULT 80.0,
                email_alert TEXT,
                webhook_url TEXT,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS budget_alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                budget_id INTEGER NOT NULL,
                triggered_at TEXT NOT NULL,
                current_spend_usd REAL NOT NULL,
                threshold_pct REAL NOT NULL,
                message TEXT,
                FOREIGN KEY(budget_id) REFERENCES budgets(id)
            );

            CREATE INDEX IF NOT EXISTS idx_usage_timestamp ON usage_records(timestamp);
            CREATE INDEX IF NOT EXISTS idx_usage_provider ON usage_records(provider);
            CREATE INDEX IF NOT EXISTS idx_usage_project ON usage_records(project);
        """)
        conn.commit()


init_db()


class UsageRecord(BaseModel):
    provider: str = Field(..., description="Provider name: openai, anthropic, cohere, custom")
    model: str = Field(..., description="Model identifier")
    input_tokens: int = Field(0, ge=0)
    output_tokens: int = Field(0, ge=0)
    cost_usd: Optional[float] = Field(None, description="If omitted, auto-calculated from token counts")
    project: Optional[str] = None
    user_id: Optional[str] = None
    request_id: Optional[str] = None
    notes: Optional[str] = None


class BudgetCreate(BaseModel):
    name: str
    provider: Optional[str] = None
    project: Optional[str] = None
    monthly_limit_usd: float = Field(..., gt=0)
    alert_threshold_pct: float = Field(80.0, ge=1, le=100)
    email_alert: Optional[str] = None
    webhook_url: Optional[str] = None


def calculate_cost(provider: str, model: str, input_tokens: int, output_tokens: int) -> float:
    provider_models = PROVIDER_PRICING.get(provider.lower(), {})
    pricing = provider_models.get(model.lower())
    if not pricing:
        return 0.0
    input_cost = (input_tokens / 1000) * pricing["input"]
    output_cost = (output_tokens / 1000) * pricing["output"]
    return round(input_cost + output_cost, 8)


def check_budget_alerts(conn: sqlite3.Connection):
    now = datetime.utcnow()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    budgets = conn.execute(
        "SELECT * FROM budgets WHERE active = 1"
    ).fetchall()

    for budget in budgets:
        query = """
            SELECT COALESCE(SUM(cost_usd), 0) as total_spend
            FROM usage_records
            WHERE timestamp >= ?
        """
        params = [month_start.isoformat()]

        if budget["provider"]:
            query += " AND provider = ?"
            params.append(budget["provider"])
        if budget["project"]:
            query += " AND project = ?"
            params.append(budget["project"])

        row = conn.execute(query, params).fetchone()
        current_spend = row["total_spend"]
        pct_used = (current_spend / budget["monthly_limit_usd"]) * 100

        if pct_used >= budget["alert_threshold_pct"]:
            last_alert = conn.execute(
                """SELECT triggered_at FROM budget_alerts
                   WHERE budget_id = ? ORDER BY triggered_at DESC LIMIT 1""",
                [budget["id"]]
            ).fetchone()

            should_alert = True
            if last_alert:
                last_time = datetime.fromisoformat(last_alert["triggered_at"])
                if (now - last_time).total_seconds() < 3600:
                    should_alert = False

            if should_alert:
                msg = (f"Budget '{budget['name']}' is at {pct_used:.1f}% "
                       f"(${current_spend:.4f} / ${budget['monthly_limit_usd']:.2f})")
                conn.execute(
                    """INSERT INTO budget_alerts
                       (budget_id, triggered_at, current_spend_usd, threshold_pct, message)
                       VALUES (?, ?, ?, ?, ?)""",
                    [budget["id"], now.isoformat(), current_spend, pct_used, msg]
                )
                conn.commit()

                if budget["webhook_url"]:
                    try:
                        import urllib.request, json as _json
                        payload = _json.dumps({"text": msg, "budget": dict(budget), "pct_used": pct_used}).encode()
                        req = urllib.request.Request(budget["webhook_url"], data=payload,
                                                      headers={"Content-Type": "application/json"}, method="POST")
                        urllib.request.urlopen(req, timeout=5)
                    except Exception:
                        pass


@app.post("/usage", summary="Log an API usage record")
def log_usage(record: UsageRecord):
    cost = record.cost_usd
    if cost is None:
        cost = calculate_cost(record.provider, record.model, record.input_tokens, record.output_tokens)

    now = datetime.utcnow().isoformat()
    with get_db() as conn:
        cursor = conn.execute(
            """INSERT INTO usage_records
               (timestamp, provider, model, input_tokens, output_tokens, cost_usd, project, user_id, request_id, notes)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [now, record.provider, record.model, record.input_tokens,
             record.output_tokens, cost, record.project, record.user_id,
             record.request_id, record.notes]
        )
        conn.commit()
        check_budget_alerts(conn)
        return {
            "id": cursor.lastrowid,
            "timestamp": now,
            "cost_usd": cost,
            "message": "Usage recorded"
        }


@app.get("/usage", summary="Query usage records")
def get_usage(
    provider: Optional[str] = None,
    project: Optional[str] = None,
    start_date: Optional[str] = Query(None, description="ISO date e.g. 2024-01-01"),
    end_date: Optional[str] = Query(None, description="ISO date e.g. 2024-01-31"),
    limit: int = Query(100, le=1000),
):
    query = "SELECT * FROM usage_records WHERE 1=1"
    params = []
    if provider:
        query += " AND provider = ?"
        params.append(provider)
    if project:
        query += " AND project = ?"
        params.append(project)
    if start_date:
        query += " AND timestamp >= ?"
        params.append(start_date)
    if end_date:
        query += " AND timestamp <= ?"
        params.append(end_date + "T23:59:59")
    query += " ORDER BY timestamp DESC LIMIT ?"
    params.append(limit)

    with get_db() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


@app.get("/summary", summary="Get spending summary")
def get_summary(
    period: str = Query("month", description="today | week | month | all"),
    group_by: str = Query("provider", description="provider | model | project | day"),
):
    now = datetime.utcnow()
    if period == "today":
        since = now.replace(hour=0, minute=0, second=0).isoformat()
    elif period == "week":
        since = (now - timedelta(days=7)).isoformat()
    elif period == "month":
        since = now.replace(day=1, hour=0, minute=0, second=0).isoformat()
    else:
        since = "1970-01-01T00:00:00"

    valid_groups = {"provider", "model", "project", "day"}
    if group_by not in valid_groups:
        raise HTTPException(400, f"group_by must be one of {valid_groups}")

    if group_by == "day":
        select_col = "substr(timestamp, 1, 10) as group_key"
    else:
        select_col = f"{group_by} as group_key"

    query = f"""
        SELECT {select_col},
               COUNT(*) as requests,
               SUM(input_tokens) as total_input_tokens,
               SUM(output_tokens) as total_output_tokens,
               SUM(cost_usd) as total_cost_usd
        FROM usage_records
        WHERE timestamp >= ?
        GROUP BY group_key
        ORDER BY total_cost_usd DESC
    """
    with get_db() as conn:
        rows = conn.execute(query, [since]).fetchall()
        total = conn.execute(
            "SELECT COALESCE(SUM(cost_usd),0) as t FROM usage_records WHERE timestamp >= ?",
            [since]
        ).fetchone()
        return {
            "period": period,
            "group_by": group_by,
            "total_cost_usd": round(total["t"], 6),
            "breakdown": [dict(r) for r in rows]
        }


@app.post("/budgets", summary="Create a budget with alert threshold")
def create_budget(budget: BudgetCreate):
    with get_db() as conn:
        try:
            cursor = conn.execute(
                """INSERT INTO budgets
                   (name, provider, project, monthly_limit_usd, alert_threshold_pct, email_alert, webhook_url, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                [budget.name, budget.provider, budget.project, budget.monthly_limit_usd,
                 budget.alert_threshold_pct, budget.email_alert, budget.webhook_url,
                 datetime.utcnow().isoformat()]
            )
            conn.commit()
            return {"id": cursor.lastrowid, "message": "Budget created"}
        except sqlite3.IntegrityError:
            raise HTTPException(409, "A budget with that name already exists")


@app.get("/budgets", summary="List all budgets with current spend")
def list_budgets():
    now = datetime.utcnow()
    month_start = now.replace(day=1, hour=0, minute=0, second=0).isoformat()

    with get_db() as conn:
        budgets = conn.execute("SELECT * FROM budgets WHERE active = 1").fetchall()
        result = []
        for b in budgets:
            q = "SELECT COALESCE(SUM(cost_usd),0) as spend FROM usage_records WHERE timestamp >= ?"
            params = [month_start]
            if b["provider"]:
                q += " AND provider = ?"; params.append(b["provider"])
            if b["project"]:
                q += " AND project = ?"; params.append(b["project"])
            spend = conn.execute(q, params).fetchone()["spend"]
            pct = (spend / b["monthly_limit_usd"]) * 100
            result.append({
                **dict(b),
                "current_spend_usd": round(spend, 6),
                "pct_used": round(pct, 2),
                "status": "critical" if pct >= 100 else "warning" if pct >= b["alert_threshold_pct"] else "ok"
            })
        return result


@app.get("/budgets/alerts", summary="View triggered budget alerts")
def get_alerts(limit: int = Query(50, le=200)):
    with get_db() as conn:
        rows = conn.execute(
            """SELECT ba.*, b.name as budget_name, b.monthly_limit_usd
               FROM budget_alerts ba
               JOIN budgets b ON ba.budget_id = b.id
               ORDER BY ba.triggered_at DESC LIMIT ?""",
            [limit]
        ).fetchall()
        return [dict(r) for r in rows]


@app.get("/pricing", summary="List known provider/model pricing")
def get_pricing():
    return PROVIDER_PRICING


@app.get("/", response_class=HTMLResponse, summary="Dashboard")
def dashboard():
    return """
    <!DOCTYPE html>
    <html>
    <head>
        <title>API Cost Radar</title>
        <style>
            body { font-family: system-ui, sans-serif; max-width: 960px; margin: 0 auto; padding: 2rem; background: #0f172a; color: #e2e8f0; }
            h1 { color: #38bdf8; } h2 { color: #7dd3fc; border-bottom: 1px solid #1e3a5f; padding-bottom: 0.5rem; }
            .card { background: #1e293b; border-radius: 8px; padding: 1.5rem; margin: 1rem 0; }
            .stat { display: inline-block; margin: 0.5rem 1rem; }
            .stat-value { font-size: 2rem; font-weight: bold; color: #38bdf8; }
            .stat-label { font-size: 0.85rem; color: #94a3b8; }
            table { width: 100%; border-collapse: collapse; }
            th, td { padding: 0.5rem; text-align: left; border-bottom: 1px solid #334155; }
            th { color: #7dd3fc; }
            .ok { color: #4ade80; } .warning { color: #facc15; } .critical { color: #f87171; }
            a { color: #38bdf8; }
            pre { background: #0f172a; padding: 1rem; border-radius: 4px; overflow-x: auto; font-size: 0.85rem; }
        </style>
    </head>
    <body>
        <h1>API Cost Radar</h1>
        <p>Real-time LLM/API cost monitoring across providers. <a href="/docs">API Docs</a></p>

        <div class="card">
            <h2>Quick Stats (This Month)</h2>
            <div id="stats">Loading...</div>
        </div>

        <div class="card">
            <h2>Cost by Provider (This Month)</h2>
            <div id="provider-table">Loading...</div>
        </div>

        <div class="card">
            <h2>Budgets</h2>
            <div id="budgets-table">Loading...</div>
        </div>

        <div class="card">
            <h2>Quick API Usage</h2>
            <pre>
# Log a usage record
curl -X POST http://localhost:8000/usage \\
  -H "Content-Type: application/json" \\
  -d '{"provider":"openai","model":"gpt-4o","input_tokens":1000,"output_tokens":500,"project":"my-app"}'

# Get monthly summary by provider
curl http://localhost:8000/summary?period=month&group_by=provider

# Create a budget alert
curl -X POST http://localhost:8000/budgets \\
  -H "Content-Type: application/json" \\
  -d '{"name":"OpenAI Monthly","provider":"openai","monthly_limit_usd":100,"alert_threshold_pct":80}'
            </pre>
        </div>

        <script>
        async function load() {
            try {
                const summary = await fetch('/summary?period=month&group_by=provider').then(r=>r.json());
                document.getElementById('stats').innerHTML = `
                    <div class="stat"><div class="stat-value">$${summary.total_cost_usd.toFixed(4)}</div><div class="stat-label">Total Spend (Month)</div></div>
                    <div class="stat"><div class="stat-value">${summary.breakdown.length}</div><div class="stat-label">Providers Used</div></div>
                `;
                if (summary.breakdown.length === 0) {
                    document.getElementById('provider-table').innerHTML = '<p style="color:#64748b">No data yet. Start logging usage records.</p>';
                } else {
                    const rows = summary.breakdown.map(r =>
                        `<tr><td>${r.group_key||'unknown'}</td><td>${r.requests}</td><td>${(r.total_input_tokens||0).toLocaleString()}</td><td>${(r.total_output_tokens||0).toLocaleString()}</td><td>$${(r.total_cost_usd||0).toFixed(6)}</td></tr>`
                    ).join('');
                    document.getElementById('provider-table').innerHTML = `<table><tr><th>Provider</th><th>Requests</th><th>Input Tokens</th><th>Output Tokens</th><th>Cost (USD)</th></tr>${rows}</table>`;
                }

                const budgets = await fetch('/budgets').then(r=>r.json());
                if (budgets.length === 0) {
                    document.getElementById('budgets-table').innerHTML = '<p style="color:#64748b">No budgets configured. <a href="/docs#/default/create_budget_budgets_post">Create one</a>.</p>';
                } else {
                    const rows = budgets.map(b =>
                        `<tr><td>${b.name}</td><td>${b.provider||'all'}</td><td>$${b.monthly_limit_usd}</td><td class="${b.status}">${b.pct_used}%</td><td class="${b.status}">${b.status.toUpperCase()}</td></tr>`
                    ).join('');
                    document.getElementById('budgets-table').innerHTML = `<table><tr><th>Budget</th><th>Provider</th><th>Limit</th><th>Used</th><th>Status</th></tr>${rows}</table>`;
                }
            } catch(e) {
                document.getElementById('stats').innerHTML = 'Error loading data';
            }
        }
        load();
        setInterval(load, 30000);
        </script>
    </body>
    </html>
    """


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=int(os.getenv("PORT", 8000)), reload=True)
