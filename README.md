# Moneytor Dashboard

A small stdlib-only Python dashboard for tracking upcoming credit-card charges via the [Moneytor API](https://app.moneytor.co.il/docs), plus a daily budget-notification script.

## Setup

1. Create a Moneytor API token (Settings → API in the Moneytor app) and add it to `.env`:
   ```
   MONEYTOR_API=<your JWT token>
   ```
2. (Optional) Configure the rest of `.env` — see below.

No external dependencies are required; everything runs on the Python standard library.

## Running the dashboard

```bash
python3 app.py
```

Serves the dashboard at `http://localhost:8787` (binds both IPv4 and IPv6, so it also works over an SSH tunnel or VS Code Remote port-forwarding). Override the port with the `PORT` environment variable.

Click **Get Current** to fetch the currently open billing cycle and see totals, per-card breakdowns, and individual transactions.

## Configuration (`.env`)

| Variable | Purpose | Default |
|---|---|---|
| `MONEYTOR_API` | Moneytor API bearer token (required) | — |
| `MONEYTOR_CARDS` | Comma-separated last-4 digits of cards to monitor. Leave blank to monitor all cards. | all cards |
| `MONEYTOR_CYCLE_CLOSE_DAY` | Day of the month the billing cycle closes | `9` |
| `MONEYTOR_CYCLE_CHARGE_DAY` | Day of the following month the closed cycle is charged | `10` |
| `MONEYTOR_MONTHLY_LIMIT` | Monthly spending limit used by `daily_budget.py`. Leave blank to skip the daily budget message. | — |
| `MONEYTOR_TIMEZONE` | IANA timezone name `MONEYTOR_ALERT_TIME` is interpreted in. | `Asia/Jerusalem` |
| `MONEYTOR_ALERT_TIME` | Time of day, 24-hour `HH:MM`, to send the daily budget message. | `08:00` |
| `MONEYTOR_WHATSAPP_TO` | Recipient WhatsApp number, `<countrycode><number>` (e.g. `972501234567`), no `+`/leading zero. | — |
| `MONEYTOR_WHATSAPP_BRIDGE_URL` | URL of the local WhatsApp bridge's send endpoint. | `http://127.0.0.1:3300/send` |
| `MONEYTOR_WHATSAPP_BRIDGE_TOKEN` | Shared secret the bridge requires on every request. | — |
| `MONEYTOR_WHATSAPP_BRIDGE_PORT` | Port the bridge listens on (must match the URL above). | `3300` |

## Daily WhatsApp budget message

`daily_budget.py` reports two numbers each day:

1. **Fixed daily budget** — `MONEYTOR_MONTHLY_LIMIT` spread evenly across every day in the cycle, unaffected by actual spending:
   ```
   fixed_daily_budget = MONEYTOR_MONTHLY_LIMIT / total days in the cycle
   ```
   Comparing cumulative spend against the cumulative fixed allowance up to today tells you whether you're ahead of or behind that pace ("in minus" if you've overspent it).
2. **Adaptive daily budget** — whatever remains of the limit, spread over whatever remains of the cycle, recalculated daily:
   ```
   adaptive_daily_budget = (MONEYTOR_MONTHLY_LIMIT − spent so far this cycle) / days remaining in the cycle
   ```

Run it manually to test:
```bash
python3 daily_budget.py
```

**Scheduling — important cron quirk on this box:** this system's `cron` package does **not** support per-crontab timezones — `man 5 crontab`'s own LIMITATIONS section confirms a `CRON_TZ=` or `TZ=` line only affects the executed command's environment, never when cron actually fires the job (that's always evaluated in the system's own timezone, UTC here). So the crontab entry is deliberately `* * * * *` (every minute, in UTC) — `daily_budget.py`'s `main()` itself checks the real wall-clock time in `MONEYTOR_TIMEZONE` against `MONEYTOR_ALERT_TIME` and does nothing on the ~1439 other runs per day. Change the send time/timezone purely via `.env` — no crontab or code change needed. This self-corrects across DST automatically, unlike a fixed UTC cron time would. **Do not "fix" this by adding `CRON_TZ=` back, or by reverting to an hourly/specific-hour crontab entry** — it silently schedules against UTC, not the configured timezone — this exact mistake already happened once. Logs to `daily_budget.log` (only written by the one run per day that actually matches `MONEYTOR_ALERT_TIME` — the rest produce no output, this is expected and not a sign anything is broken).

### WhatsApp sending (self-hosted bridge)

Messages are actually delivered via a small self-hosted bridge (`whatsapp-bridge/`) that logs into WhatsApp as a linked device (QR code, same as WhatsApp Web) using [Baileys](https://github.com/WhiskeySockets/Baileys) — not Meta's official Business API, so no business verification or template approval is needed, at the cost of being an unofficial integration (small, non-zero risk of the linked number being flagged by WhatsApp).

**One-time setup:**
```bash
cd whatsapp-bridge
export MONEYTOR_WHATSAPP_BRIDGE_TOKEN=<same value as in .env>
node index.js
```
Scan the printed QR from the phone that owns the number you want to send from: **WhatsApp → Settings → Linked Devices → Link a Device**. Once you see `WhatsApp bridge connected.`, `Ctrl+C` and then enable it as a persistent service:
```bash
sudo systemctl enable --now whatsapp-bridge
```
The session persists in `whatsapp-bridge/auth/` — no need to rescan after restarts or reboots unless the device gets unlinked. Bridge logs: `whatsapp-bridge/bridge.log`.

**Sending to a group instead of a person:** the linked number must already be a member of the target group (same rule as regular WhatsApp — a bot account can't message a group it hasn't joined). Once it's a member, look up the group's JID:
```bash
curl -s -H "X-Bridge-Token: <MONEYTOR_WHATSAPP_BRIDGE_TOKEN from .env>" http://127.0.0.1:3300/groups
```
Set `MONEYTOR_WHATSAPP_TO` in `.env` to the returned `id` (looks like `1203xxxxxxxxxxxx@g.us`) instead of a phone number — everything else works identically, since the bridge treats any JID (person or group) the same way.

## Troubleshooting

### Dashboard (`app.py`) not reachable

1. Confirm the process is actually running and listening: `ss -tlnp | grep 8787`.
2. Test locally first: `curl -s http://localhost:8787/api/current`. If this works but a remote browser can't connect, it's a network-path issue, not an app bug:
   - Over SSH tunnel / VS Code Remote port-forwarding: usually just works (the server binds both IPv4 and IPv6, so `localhost` resolving to either `127.0.0.1` or `::1` on the remote side both connect).
   - Via the VM's public IP: requires the cloud provider's firewall (e.g. an AWS Security Group) to allow inbound TCP on the port — this can't be fixed from inside the VM, it's a console/CLI-level change on the provider side.
3. If `curl` to `/api/current` returns `"ok": false`, the `error` field names the real cause (usually an expired/invalid `MONEYTOR_API` token — check `Settings → API` in the Moneytor app).

### `daily_budget.py` doesn't send a message

Check `daily_budget.log` first — every failure path logs a clear `ERROR: ...` line there, it never crashes silently:

| Log message | Cause | Fix |
|---|---|---|
| `MONEYTOR_MONTHLY_LIMIT not set in .env — skipping...` | Intentional — no limit configured | Set `MONEYTOR_MONTHLY_LIMIT` in `.env` |
| `Invalid API key` / similar Moneytor error | `MONEYTOR_API` token expired or wrong | Generate a fresh token in the Moneytor app |
| `WhatsApp bridge not configured — set ...` | One of `MONEYTOR_WHATSAPP_BRIDGE_URL` / `_TOKEN` / `MONEYTOR_WHATSAPP_TO` is blank | Fill in the missing `.env` variable(s) |
| `Could not reach WhatsApp bridge: [Errno 111] Connection refused` | The bridge service isn't running | `sudo systemctl status whatsapp-bridge` — see below |
| `WhatsApp bridge returned HTTP 401 ...` | `MONEYTOR_WHATSAPP_BRIDGE_TOKEN` doesn't match what the bridge was started with | Make sure `.env`'s token matches; `sudo systemctl restart whatsapp-bridge` after changing it (the bridge only reads `.env` at startup, unlike the rest of the app) |
| `WhatsApp bridge returned ... "whatsapp not connected"` | The bridge is running but its WhatsApp session isn't linked/ready yet | See below |

To test the bridge in isolation, without going through `daily_budget.py`:
```bash
curl -s -X POST http://127.0.0.1:3300/send \
  -H "Content-Type: application/json" -H "X-Bridge-Token: <MONEYTOR_WHATSAPP_BRIDGE_TOKEN from .env>" \
  -d '{"to":"<MONEYTOR_WHATSAPP_TO from .env>","message":"test"}'
```
Expect `{"ok":true}` and the message actually arriving on WhatsApp.

### WhatsApp bridge service issues

1. Check it's running: `sudo systemctl status whatsapp-bridge`.
2. Check its logs: `tail -f whatsapp-bridge/bridge.log`. Some noise here is normal and not a sign of failure — occasional `"unexpected error in 'init queries'"` (`Timed Out`) during a reconnect, or `"failed to decrypt message"` / `SessionError: No session record"` for a stray group message, are known-benign Baileys internals as long as `WhatsApp bridge connected.` keeps reappearing afterward and real sends keep succeeding (verify with the `curl` smoke test above if unsure).
3. If the log shows `Logged out — delete auth/ and re-run interactively to rescan QR` (e.g. after unlinking the device from the phone's Linked Devices list, or after a long period offline), the session needs relinking:
   ```bash
   sudo systemctl stop whatsapp-bridge
   rm -rf whatsapp-bridge/auth
   cd whatsapp-bridge && MONEYTOR_WHATSAPP_BRIDGE_TOKEN=<token from .env> node index.js
   ```
   Scan the new QR (see "WhatsApp sending" setup above), confirm `WhatsApp bridge connected.`, `Ctrl+C`, then `sudo systemctl start whatsapp-bridge`.
4. After changing anything in `.env` that the bridge reads (`MONEYTOR_WHATSAPP_BRIDGE_TOKEN`/`_PORT`), restart it: `sudo systemctl restart whatsapp-bridge` — it only reads `.env` once at startup via systemd's `EnvironmentFile`, unlike `app.py`/`daily_budget.py` which re-read `.env` on every run.

## Files

- `app.py` — HTTP server and dashboard request handler.
- `moneytor_core.py` — shared logic (env loading, billing-cycle math, API fetching, bill building) used by both `app.py` and `daily_budget.py`.
- `daily_budget.py` — daily budget calculation, message composition, and WhatsApp sending (see above).
- `whatsapp-bridge/` — self-hosted WhatsApp sending bridge (Node.js/Baileys); see above.
- `index.html` — dashboard frontend.
