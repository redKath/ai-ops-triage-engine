# Config-Driven AI & Automation Triage Engine

A reusable, zero-dependency Python 3.14 + HTML/JS operations automation that ingests inbound tickets, classifies and prioritizes them (offline rule engine or live OpenAI-compatible LLM API), drafts customer replies, writes a JSONL audit trail, and renders a static ops dashboard.

Ships with a **BINI Operations Desk** sample dataset (`config/bini_rules.json` + `data/bini_inbox.json`). Swap the JSON config to reuse the exact same engine for real estate leads, SaaS support, or e-commerce ops without changing Python code.

## Quick Start

```powershell
# 1. Run doctests, end-to-end checks, and retry/fail-closed verification
python verify.py

# 2. Run the BINI triage batch (generates outputs/report.json and outputs/audit.jsonl)
$env:PYTHONPATH = "src"
python -m triage_engine.cli --rules config/bini_rules.json --inbox data/bini_inbox.json --out outputs

# 3. View the ops dashboard
python -m http.server 8000
# Open http://localhost:8000/dashboard/
```

## Live AI Mode (Optional)

Set environment variables to route classification through any OpenAI-compatible API endpoint (OpenAI, Groq, xAI Grok, OpenRouter, etc.) with strict JSON schema validation and bounded exponential backoff on HTTP 429/5xx:

```powershell
$env:AI_PROVIDER = "openai-compatible"
$env:AI_ENDPOINT_URL = "https://api.openai.com/v1/chat/completions"
$env:AI_MODEL = "gpt-4o-mini"
$env:AI_API_KEY = "<your-key>"
python -m triage_engine.cli
```

## Reusing for Another Domain

1. Copy `config/bini_rules.json` to `config/<domain>_rules.json`.
2. Edit `domain_name`, `categories`, `keywords`, `urgent_keywords`, and `reply_template`.
3. Run `python -m triage_engine.cli --rules config/<domain>_rules.json --inbox data/<domain>_inbox.json`.
