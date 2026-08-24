import json
import os
import socket
import urllib.parse
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from moneytor_core import (
    BASE_DIR,
    build_bill,
    fetch_transactions,
    load_card_filter,
    load_cycle_days,
    load_token,
    upcoming_cycles,
)

INDEX_PATH = os.path.join(BASE_DIR, "index.html")


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path

        if path in ("/", "/index.html"):
            with open(INDEX_PATH, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/api/current":
            today = date.today()
            try:
                token = load_token()
                last4_filter = load_card_filter()
                close_day, charge_day = load_cycle_days()
                _, open_cycle = upcoming_cycles(today, close_day, charge_day)
                fetch_from = open_cycle[0]
                transactions = fetch_transactions(token, fetch_from.isoformat(), today.isoformat())
            except Exception as e:
                self._send_json(502, {"ok": False, "error": str(e)})
                return

            bills = [build_bill(*open_cycle, transactions, today, last4_filter)]

            self._send_json(200, {
                "ok": True,
                "asOf": today.isoformat(),
                "bills": bills,
            })
            return

        self._send_json(404, {"ok": False, "error": "Not found"})

    def log_message(self, format, *args):
        pass


class DualStackHTTPServer(ThreadingHTTPServer):
    """Binds on :: with IPV6_V6ONLY disabled so both IPv4 and IPv6
    clients (e.g. localhost resolving to ::1 over an SSH tunnel) connect."""
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def main():
    port = int(os.environ.get("PORT", 8787))
    server = DualStackHTTPServer(("::", port), Handler)
    print(f"Moneytor dashboard running at http://localhost:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
