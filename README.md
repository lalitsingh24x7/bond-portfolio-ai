# Bond Portfolio Intelligence — Databricks App

A Databricks App for bond portfolio analytics with a GenAI multi-agent layer built on top of Unity Catalog data.

---

## Overview

The app gives a fixed-income portfolio team two capabilities in one interface:

- **Conversational AI (Chat tab)** — ask free-text questions about holdings, risk, and analytics; a Databricks-hosted LLM routes to the right agent automatically.
- **Pre-built dashboards** — Portfolio overview, Yield Analysis, and Risk Dashboard powered by cached SQL queries.

---

## Architecture & Flow

![Architecture and data flow](docs/arch.jpg)

---


### 1. Orchestration — `src/agents/orchestrator.py`

**An LLM acts as the supervisor** — served by the Databricks Foundation Model serving endpoint `databricks-llama-4-maverick` (Llama 4 Maverick), called with OpenAI-style tool calling via the Databricks SDK. All routing is handled at the application layer, and the model is swappable by changing one constant (`ENDPOINT_NAME`).

```
User question
      │
      ▼
LLM supervisor decides routing (tool-calling loop)
      ├── call_genie_agent  →  natural language / ad-hoc data lookup
      └── call_risk_agent   →  quantitative risk calculations
      │         (can call both for compound questions)
      ▼
LLM synthesizes final answer + cites sources
```

- Maintains **multi-turn chat history** — prior messages passed as context on each call.
- **Agentic loop** — keeps executing tool calls until `finish_reason == "stop"`.
- Returns `{ answer, sources, tool_results }` — UI renders the answer and optionally exposes raw SQL and data tables.

**Routing heuristics (defined in system prompt):**

| Question type | Agent called |
|---|---|
| "show me", "list", "top holdings", "find", "lookup" | `call_genie_agent` |
| "yield curve", "OAS", "duration", "DV01", "stress test", "bps" | `call_risk_agent` |
| Compound — data lookup + risk analysis | Both |

---

### 2. Agents

#### Genie Agent — `src/agents/genie_agent.py`

Wraps the **Databricks Genie Spaces REST API** to answer free-text data questions.

```
POST /api/2.0/genie/spaces/{id}/start-conversation  { content: question }
      │
      └── Poll GET .../conversations/{conv_id}/messages/{msg_id}
                until status == COMPLETED  (max 30 polls × 2s = 60s timeout)
                │
                └── GET .../messages/{msg_id}/query-result/{attachment_id}
                      → returns: sql, description, results (list of row dicts)
```

Returns `{ sql, description, results, error }`. The Chat tab surfaces the SQL in a collapsible expander and renders results as a dataframe.

#### Risk Agent — `src/agents/risk_agent.py`

Five **hardcoded SQL functions** that run directly against Unity Catalog via the Databricks SQL connector (JDBC over HTTP). Fast, predictable, and schema-aware.

| Function | SQL logic |
|---|---|
| `yield_curve_analysis()` | Avg YTM, OAS, duration grouped by computed maturity bucket (0-2y / 2-5y / 5-10y / 10y+) |
| `credit_spread_analysis()` | OAS avg/min/max grouped by sector |
| `duration_risk_analysis()` | DV01 = mod_duration × market_value × 0.0001, summed by maturity bucket |
| `concentration_risk()` | Top 20 issuers + all sectors by market value |
| `stress_test(rate_shock_bps)` | P&L impact = −mod_duration × (shock/10000) × market_value, top 50 positions |

---

### 3. Data Layer — `src/utils/sql_runner.py`

Connects via **Databricks SQL connector** to the `demo_catalog.gold_dev` schema in Unity Catalog.

#### Unity Catalog Tables

| Table | Description |
|-------|-------------|
| `dim_bond` | Bond master — IBBGID, CUSIP/CINS, issuer name, sector, region, maturity date. `is_current` flag for SCD2. |
| `dim_portfolio` | Fund metadata — name, mandate, benchmark |
| `fact_bond_daily_prices` | Daily pricing — YTM, OAS, modified duration, DV01, clean/dirty price |
| `fact_portfolio_holdings` | Holdings snapshot — market value, benchmark weight, active weight, keyed by `ibbgid + pricing_date` |

---


---

### Key Design Decisions

| Decision | Rationale |
|---|---|
| LLM supervisor at the app layer | oracstation workspace does not use Databricks Supervisor; routing is fully controlled at the app layer. Endpoint is swappable via `ENDPOINT_NAME` (e.g., Databricks-hosted Claude) |
| Two query paths (Genie vs. Risk Agent) | Genie handles flexible/unknown questions; Risk Agent provides fast, schema-safe analytics |
| Secret scope first, `.env.local` fallback | Same code runs on Databricks Apps (secrets) and locally (env file) without branching |
| Stateless tabs 2–4, stateful Chat | Dashboards only need cached SQL; Chat requires session state for multi-turn history |
| `@st.cache_data(ttl=300)` on all data fetches | Avoids redundant warehouse queries on every Streamlit re-run |

---

## Project Structure

```
dbx-app-2/
├── src/
│   ├── app.py                   # Streamlit UI — 4 tabs
│   ├── config.py                # Pydantic Settings — reads .env.local / env vars
│   ├── app.yaml                 # Databricks App runtime config
│   ├── requirements.txt         # Python dependencies
│   ├── agents/
│   │   ├── orchestrator.py      # LLM tool-calling agentic loop (supervisor)
│   │   ├── genie_agent.py       # Genie Spaces REST API wrapper
│   │   └── risk_agent.py        # SQL-based risk analysis functions
│   └── utils/
│       ├── sql_runner.py        # Databricks SQL connection + secret helper
│       └── formatters.py        # Number / markdown formatters
├── tests/                       # Unit tests (no Databricks connection needed)
├── config/
│   └── genie_space_setup.md     # One-time Genie Space setup guide
├── .github/workflows/ci-cd.yml  # GitHub Actions — test → deploy
├── databricks.yml               # Databricks Asset Bundle (DABs)
└── pyproject.toml               # pytest config
```

---


## Test Questions

Use these in the **Chat** tab to test all agents and routing logic.

### Genie Agent — data lookup (`call_genie_agent`)

| # | Question | Tests |
|---|----------|-------|
| 1 | What are the top 10 holdings by benchmark weight? | Top holdings query |
| 2 | Show me all bonds in the Agency MBS sector | Sector filter |
| 3 | Which fund has the most bonds? | Fund aggregation |
| 4 | List bonds from Italy or Spain | Country/region filter |
| 5 | What is the total market value of the portfolio? | Sum aggregation |

### Risk Agent — quantitative analysis (`call_risk_agent`)

| # | Question | Risk Function |
|---|----------|---------------|
| 6 | What does the yield curve look like for our portfolio? | `yield_curve` |
| 7 | Which sectors have the widest OAS credit spreads? | `credit_spread` |
| 8 | What is our duration risk and DV01 exposure by maturity bucket? | `duration_risk` |
| 9 | Show me the top issuer and sector concentrations | `concentration_risk` |
| 10 | What would be the P&L impact of a +100 basis point rate shock? | `stress_test` (+100 bps) |
| 11 | Run a stress test assuming rates rally by 50 bps | `stress_test` (-50 bps) |

### Both agents together

| # | Question | Expected routing |
|---|----------|-----------------|
| 12 | Show me the top 5 holdings and also tell me our overall duration risk | Genie + Risk |
| 13 | Which bonds are in the Government sector, and what is the yield curve shape? | Genie + Risk |
| 14 | What is our total market value and what would happen in a +200 bps rate shock? | Genie + Risk |
