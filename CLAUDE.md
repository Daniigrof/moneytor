# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

- Run the dashboard: `python3 app.py` (serves on port 8787, override with `PORT` env var)
- Run the daily budget script manually: `python3 daily_budget.py`
- Syntax check (no test suite exists): `python3 -m py_compile app.py moneytor_core.py daily_budget.py`

No build step, no linter, no external dependencies — everything is Python standard library only (`pip` isn't even installed on the dev box). Don't add third-party packages without a clear reason; prefer `urllib`-based HTTP calls to match the existing style.

## Architecture

Three Python files, split by responsibility:

- **`moneytor_core.py`** — all shared logic: `.env` parsing (`load_env()` re-reads the file on every call, no caching — preserve this so config changes take effect without a restart), billing-cycle math (`build_cycle`/`upcoming_cycles`, configurable via `MONEYTOR_CYCLE_CLOSE_DAY`/`MONEYTOR_CYCLE_CHARGE_DAY`), paginated Moneytor API fetching (`fetch_transactions`), and bill aggregation (`build_bill` — filters to `type == "CARD"` transactions within a cycle's date range and the `MONEYTOR_CARDS` last-4-digit filter, then sums/groups by account).
- **`app.py`** — HTTP server (stdlib `http.server`, no framework). `DualStackHTTPServer` binds both IPv4 and IPv6 (`IPV6_V6ONLY` disabled) — needed because SSH-tunnel/localhost resolution can hit either family. Serves `index.html` at `/` and JSON at `/api/current`, which computes the currently-open billing cycle and calls into `moneytor_core`.
- **`daily_budget.py`** — a separate script (not part of the HTTP server) that computes a daily spending budget for the rest of the open cycle: `(MONEYTOR_MONTHLY_LIMIT − spent so far) / days remaining`, reusing the exact same `moneytor_core` functions `app.py` uses so the numbers always agree. It's scheduled via cron (`crontab -l`) to run daily at 08:00 Israel time. **WhatsApp sending is intentionally not implemented** — `send_whatsapp(message)` is a stub that prints and appends to `whatsapp_outbox.log`; when wiring up real sending (Twilio, Meta's WhatsApp Cloud API, or a self-hosted bridge — undecided), that function is the only integration point to change.
- **`index.html`** — vanilla JS/CSS frontend; fetches `/api/current` and renders cycle summaries and per-card transaction tables client-side.

`.env` (not committed, holds secrets) drives all configuration — see the table in `README.md` for the full variable list.
