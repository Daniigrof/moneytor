import json
import sys
import urllib.error
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

from moneytor_core import (
    BASE_DIR,
    build_bill,
    fetch_transactions,
    load_card_filter,
    load_cycle_days,
    load_env,
    load_token,
    upcoming_cycles,
)

OUTBOX_PATH = f"{BASE_DIR}/whatsapp_outbox.log"


def load_monthly_limit():
    raw = load_env().get("MONEYTOR_MONTHLY_LIMIT", "").strip()
    if not raw:
        return None
    return float(raw)


def load_timezone():
    """Timezone (IANA name, e.g. "Asia/Jerusalem") the alert time is interpreted
    in, from MONEYTOR_TIMEZONE in .env. Defaults to Asia/Jerusalem if unset."""
    raw = load_env().get("MONEYTOR_TIMEZONE", "").strip()
    return ZoneInfo(raw or "Asia/Jerusalem")


def load_alert_time():
    """(hour, minute) to send the daily budget message, from MONEYTOR_ALERT_TIME
    in .env, 24-hour "HH:MM" format (e.g. "08:00", "14:30"). Defaults to 08:00."""
    raw = load_env().get("MONEYTOR_ALERT_TIME", "").strip()
    if not raw:
        return 8, 0
    hour_s, minute_s = raw.split(":")
    return int(hour_s), int(minute_s)


def compute_flat_budget(cycle_start, cycle_end, today, total_spent, monthly_limit):
    """Fixed daily allowance: monthly_limit spread evenly across every day in the
    cycle, unaffected by how much has actually been spent. Comparing cumulative
    spend against the cumulative allowance up to today tells you whether you're
    ahead of or behind (\"in minus\") that flat pace."""
    total_days = (cycle_end - cycle_start).days + 1
    flat_daily_budget = monthly_limit / total_days
    days_elapsed = (today - cycle_start).days + 1
    allowance_to_date = flat_daily_budget * days_elapsed
    flat_balance = allowance_to_date - total_spent
    return total_days, flat_daily_budget, days_elapsed, flat_balance


def compute_budget(today, cycle_start, cycle_end, total_spent, monthly_limit):
    """Adaptive daily allowance: whatever remains of the monthly limit, spread
    across whatever remains of the cycle. Recalculates every day based on actual
    spending so far."""
    days_remaining = max((cycle_end - today).days + 1, 1)
    remaining_budget = monthly_limit - total_spent
    daily_budget = remaining_budget / days_remaining
    return days_remaining, remaining_budget, daily_budget


def compose_message(
    today, bill, monthly_limit,
    total_days, flat_daily_budget, days_elapsed, flat_balance,
    days_remaining, remaining_budget, daily_budget,
):
    currency = bill["currency"]
    on_minus = flat_balance < 0
    status_icon = "🔴" if on_minus else "🟢"

    lines = [
        f"{status_icon} Spent so far: *{bill['totalSpent']:.2f}* {currency} of *{monthly_limit:.2f}* {currency} limit",
        "",
        f"Fixed daily budget: *{flat_daily_budget:.2f}* {currency}/day (*{total_days}*-day cycle)",
    ]
    if on_minus:
        lines.append(
            f"🔴 You are *{-flat_balance:.2f}* {currency} OVER your fixed pace after *{days_elapsed}* days — in minus."
        )
    else:
        lines.append(
            f"You are *{flat_balance:.2f}* {currency} under your fixed pace after *{days_elapsed}* days."
        )

    lines += [
        "",
        f"Days left: *{days_remaining}* (incl. today)",
    ]
    if remaining_budget < 0:
        lines.append(f"Adaptive daily budget: you are *{-remaining_budget:.2f}* {currency} OVER budget for this cycle.")
    else:
        lines.append(f"Adaptive daily budget: *{daily_budget:.2f}* {currency}/day")

    lines += [
        "",
        f"Cycle: {bill['cycleStart']} to {bill['cycleEnd']} (charged {bill['chargeDate']})",
    ]
    return "\n".join(lines)


def send_whatsapp(message):
    """Sends via the self-hosted WhatsApp bridge (whatsapp-bridge/), which must be
    running (see the whatsapp-bridge systemd service) and already linked via QR."""
    env = load_env()
    url = env.get("MONEYTOR_WHATSAPP_BRIDGE_URL", "").strip()
    token = env.get("MONEYTOR_WHATSAPP_BRIDGE_TOKEN", "").strip()
    to = env.get("MONEYTOR_WHATSAPP_TO", "").strip()
    if not (url and token and to):
        raise RuntimeError(
            "WhatsApp bridge not configured — set MONEYTOR_WHATSAPP_BRIDGE_URL, "
            "MONEYTOR_WHATSAPP_BRIDGE_TOKEN, and MONEYTOR_WHATSAPP_TO in .env"
        )

    payload = json.dumps({"to": to, "message": message}).encode()
    req = urllib.request.Request(
        url, data=payload, method="POST",
        headers={"Content-Type": "application/json", "X-Bridge-Token": token},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"WhatsApp bridge returned HTTP {e.code}: {e.read().decode()}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"Could not reach WhatsApp bridge: {e.reason}")

    if not result.get("ok"):
        raise RuntimeError(result.get("error", "Unknown WhatsApp bridge error"))

    with open(OUTBOX_PATH, "a") as f:
        f.write(f"{datetime.now().isoformat()}\n{message}\n\n")


def main():
    try:
        now_local = datetime.now(load_timezone())
        if (now_local.hour, now_local.minute) != load_alert_time():
            return
        today = now_local.date()

        monthly_limit = load_monthly_limit()
        if monthly_limit is None:
            print("MONEYTOR_MONTHLY_LIMIT not set in .env — skipping daily budget message.")
            return

        token = load_token()
        last4_filter = load_card_filter()
        close_day, charge_day = load_cycle_days()
        _, open_cycle = upcoming_cycles(today, close_day, charge_day)
        cycle_start, cycle_end, charge_date = open_cycle

        transactions = fetch_transactions(token, cycle_start.isoformat(), today.isoformat())
        bill = build_bill(cycle_start, cycle_end, charge_date, transactions, today, last4_filter)

        total_days, flat_daily_budget, days_elapsed, flat_balance = compute_flat_budget(
            cycle_start, cycle_end, today, bill["totalSpent"], monthly_limit
        )
        days_remaining, remaining_budget, daily_budget = compute_budget(
            today, cycle_start, cycle_end, bill["totalSpent"], monthly_limit
        )
        message = compose_message(
            today, bill, monthly_limit,
            total_days, flat_daily_budget, days_elapsed, flat_balance,
            days_remaining, remaining_budget, daily_budget,
        )
        send_whatsapp(message)
    except Exception as e:
        print(f"ERROR: could not compute daily budget: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
