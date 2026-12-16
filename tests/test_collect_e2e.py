"""End-to-end test for collect.py against a local mock listmonk REST server.

No real listmonk, no network beyond localhost, no credentials. Verifies:
auth header, campaign/stats/subscriber mapping, dry-run, and the full
collect -> SQLite -> analyze chain.

Run: python tests/test_collect_e2e.py
"""
import base64
import json
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

from db import SQLiteAdapter
from analyze import build_report

NOW = datetime.now()

CAMPAIGNS = [
    {"id": 1, "name": "Welcome", "status": "finished", "to_send": 1000, "sent": 1000,
     "started_at": (NOW - timedelta(days=3)).isoformat()},
    {"id": 2, "name": "Promo", "status": "running", "to_send": 3200, "sent": 2180,
     "started_at": (NOW - timedelta(hours=2)).isoformat()},
]
STATS = {
    1: {"sent": 1000, "delivered": 980, "views": 250, "clicks": 40, "bounces": 6, "complaints": 1, "unsubscribes": 2},
    2: {"sent": 2180, "delivered": 2100, "views": 300, "clicks": 70, "bounces": 60, "complaints": 4, "unsubscribes": 5},
}
SUBSCRIBERS = [
    {"email": "a@x.com", "name": "A", "status": "active", "tags": ["active"],
     "created_at": (NOW - timedelta(days=60)).isoformat(), "last_engaged_at": (NOW - timedelta(days=2)).isoformat()},
    {"email": "b@x.com", "name": "B", "status": "active", "tags": [],
     "created_at": (NOW - timedelta(days=30)).isoformat(), "last_engaged_at": (NOW - timedelta(days=120)).isoformat()},
    {"email": "c@x.com", "name": "C", "status": "unsubscribed", "tags": [],
     "created_at": (NOW - timedelta(days=90)).isoformat()},
]

AUTH = "Basic " + base64.b64encode(b"testuser:testpass").decode()


class Handler(BaseHTTPRequestHandler):
    seen_auth = []
    seen_paths = []

    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        Handler.seen_auth.append(self.headers.get("Authorization"))
        Handler.seen_paths.append(self.path)
        if self.headers.get("Authorization") != AUTH:
            return self._send({"error": "unauthorized"}, 401)
        path = self.path.split("?")[0]
        if path == "/api/v2/campaigns":
            return self._send({"data": CAMPAIGNS})
        if path.startswith("/api/v2/campaigns/") and path.endswith("/stats"):
            cid = int(path.split("/")[4])
            return self._send({"data": STATS.get(cid, {})})
        if path.startswith("/api/v2/campaigns/"):
            cid = int(path.split("/")[4])
            c = next((x for x in CAMPAIGNS if x["id"] == cid), None)
            return self._send({"data": c}) if c else self._send({"error": "not found"}, 404)
        if path == "/api/v2/subscribers":
            return self._send({"data": SUBSCRIBERS})
        return self._send({"error": "not found"}, 404)


def start_server():
    srv = HTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, srv.server_address[1]


def main():
    import collect as collect_mod
    L = []
    srv, port = start_server()
    base = f"http://127.0.0.1:{port}"
    try:
        # 1. direct API collection with correct auth
        camps = collect_mod.collect_campaigns(base, "testuser", "testpass")
        assert len(camps) == 2 and camps[1].subject == "Promo", camps
        assert camps[1].queued_approx == 1020
        L.append("PASS collect_campaigns (2 campaigns, queue approx=1020)")

        st = collect_mod.collect_stats(base, "testuser", "testpass", 2)
        assert st.sent == 2180 and st.views == 300 and st.bounces == 60, st
        assert abs(st.bounce_rate - 60/2180) < 1e-6
        L.append("PASS collect_stats (field mapping + bounce_rate)")

        subs = collect_mod.collect_subscribers(base, "testuser", "testpass")
        assert len(subs) == 3
        active = [s for s in subs if s.is_active(30)]
        assert [s.email for s in active] == ["a@x.com"], active
        L.append("PASS collect_subscribers (3 subs, 1 active within 30d)")

        assert all(a == AUTH for a in Handler.seen_auth), Handler.seen_auth
        L.append("PASS auth header on every request")

        # 2. dry-run path
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            cfg = {
                "listmonk_url": base, "listmonk_user": "testuser", "listmonk_password": "testpass",
                "database": {"type": "sqlite", "path": os.path.join(td, "em.db")},
            }
            cfg_path = os.path.join(td, "config.json")
            Path(cfg_path).write_text(json.dumps(cfg), encoding="utf-8")
            rc = collect_mod.main(["--config", cfg_path, "--dry-run"])
            assert rc == 0
            L.append("PASS main --dry-run (rc=0)")

            # 3. full collect -> SQLite -> analyze chain
            rc = collect_mod.main(["--config", cfg_path])
            assert rc == 0
            db = SQLiteAdapter(cfg["database"]["path"])
            assert len(db.get_stats_history()) == 2
            rep = build_report(db, "overview")
            assert rep["totals"]["sent"] == 3180, rep["totals"]
            diag = build_report(db, "diagnose")
            levels = [f["level"] for f in diag["findings"]]
            assert "red" in levels, diag
            L.append("PASS E2E collect->SQLite->analyze (sent=3180, anomalies flagged)")
    finally:
        srv.shutdown()

    Path(__file__).parent.joinpath("_e2e_result.txt").write_text("\n".join(L), encoding="utf-8")
    print("E2E OK")
    return L


if __name__ == "__main__":
    result = main()
    print("\n".join(result))
