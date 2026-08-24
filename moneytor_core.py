import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")
API_BASE = "https://app.moneytor.co.il"


def load_env():
    env = {}
    with open(ENV_PATH) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip()
    return env


def load_token():
    token = load_env().get("MONEYTOR_API")
    if not token:
        raise RuntimeError("MONEYTOR_API not found in .env")
    return token


def load_card_filter():
    """Last-4-digit card numbers to monitor, from MONEYTOR_CARDS in .env
    (comma-separated, e.g. "1234,5678"). Empty/unset means monitor all cards."""
    raw = load_env().get("MONEYTOR_CARDS", "")
    return {part.strip() for part in raw.split(",") if part.strip()}


def card_matches_filter(account_number, last4_filter):
    if not last4_filter:
        return True
    return bool(account_number) and str(account_number)[-4:] in last4_filter


def load_cycle_days():
    """(close_day, charge_day) from MONEYTOR_CYCLE_CLOSE_DAY / MONEYTOR_CYCLE_CHARGE_DAY
    in .env, defaulting to 9 and 10."""
    env = load_env()
    close_day = int(env.get("MONEYTOR_CYCLE_CLOSE_DAY") or 9)
    charge_day = int(env.get("MONEYTOR_CYCLE_CHARGE_DAY") or 10)
    return close_day, charge_day


def month_add(year, month, delta):
    idx = year * 12 + (month - 1) + delta
    return idx // 12, idx % 12 + 1


def build_cycle(end_year, end_month, close_day, charge_day):
    """A billing cycle that closes on close_day of (end_year, end_month)
    and is charged on charge_day of the following month."""
    cycle_end = date(end_year, end_month, close_day)
    sy, sm = month_add(end_year, end_month, -1)
    cycle_start = date(sy, sm, close_day + 1)
    cy, cm = month_add(end_year, end_month, 1)
    charge_date = date(cy, cm, charge_day)
    return cycle_start, cycle_end, charge_date


def upcoming_cycles(today, close_day, charge_day):
    """Returns [next-to-be-charged cycle (closed, final), following cycle (still open)]."""
    if today.day >= close_day + 1:
        open_end_year, open_end_month = month_add(today.year, today.month, 1)
    else:
        open_end_year, open_end_month = today.year, today.month
    open_cycle = build_cycle(open_end_year, open_end_month, close_day, charge_day)
    prev_end_year, prev_end_month = month_add(open_end_year, open_end_month, -1)
    prev_cycle = build_cycle(prev_end_year, prev_end_month, close_day, charge_day)
    return [prev_cycle, open_cycle]


def fetch_transactions(token, date_from, date_to):
    transactions = []
    offset = 0
    while True:
        query = urllib.parse.urlencode({
            "from": date_from,
            "to": date_to,
            "limit": 2000,
            "offset": offset,
        })
        url = f"{API_BASE}/api/v1/transactions?{query}"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            body = e.read().decode()
            try:
                err = json.loads(body)
            except ValueError:
                err = {"error": body}
            raise RuntimeError(err.get("message") or err.get("error") or f"HTTP {e.code}")
        except urllib.error.URLError as e:
            raise RuntimeError(f"Could not reach Moneytor API: {e.reason}")

        if not data.get("ok"):
            raise RuntimeError(data.get("error", "Unknown error"))

        transactions.extend(data.get("transactions", []))

        if data.get("hasMore") and data.get("nextOffset") is not None:
            offset = data["nextOffset"]
        else:
            break

    return transactions


def build_bill(cycle_start, cycle_end, charge_date, transactions, today, last4_filter=None):
    start_s, end_s = cycle_start.isoformat(), cycle_end.isoformat()
    in_cycle = [
        t for t in transactions
        if t.get("type") == "CARD"
        and start_s <= t.get("date", "") <= end_s
        and card_matches_filter(t.get("accountNumber"), last4_filter)
    ]

    spent = sum(-t["amount"] for t in in_cycle if t.get("amount", 0) < 0)
    income = sum(t["amount"] for t in in_cycle if t.get("amount", 0) > 0)
    currencies = {t.get("currency") for t in in_cycle if t.get("currency")}
    currency = next(iter(currencies)) if len(currencies) == 1 else ("Mixed" if currencies else "ILS")

    groups = {}
    for t in in_cycle:
        key = t.get("accountNumber") or "Unknown account"
        groups.setdefault(key, []).append(t)

    cards = []
    for account_number, txns in groups.items():
        g_spent = sum(-t["amount"] for t in txns if t.get("amount", 0) < 0)
        g_income = sum(t["amount"] for t in txns if t.get("amount", 0) > 0)
        cards.append({
            "accountNumber": account_number,
            "type": txns[0].get("type") if txns else None,
            "totalSpent": round(g_spent, 2),
            "totalIncome": round(g_income, 2),
            "transactionCount": len(txns),
            "transactions": sorted(txns, key=lambda t: t.get("date", ""), reverse=True),
        })
    cards.sort(key=lambda c: c["totalSpent"], reverse=True)

    return {
        "cycleStart": start_s,
        "cycleEnd": end_s,
        "chargeDate": charge_date.isoformat(),
        "closed": cycle_end < today,
        "totalSpent": round(spent, 2),
        "totalIncome": round(income, 2),
        "netChange": round(income - spent, 2),
        "transactionCount": len(in_cycle),
        "currency": currency,
        "cards": cards,
    }
