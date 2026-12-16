"""Collect data from listmonk REST API into the standard model via a DataAdapter.

No outbound webhook in listmonk -> trigger-based analysis must poll. Run this
on a schedule (host scheduler: cron / WorkBuddy automation) to build a time
series of stats_snapshots.

Usage:
    python scripts/collect.py --config config.json
    python scripts/collect.py --config config.json --campaign 42
    python scripts/collect.py --config config.json --dry-run   # print, don't write
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from db import get_adapter
from models import Campaign, StatsSnapshot, Subscriber, to_dict


def _request(base_url: str, username: str, password: str, path: str) -> dict:
    import base64
    token = base64.b64encode(f"{username}:{password}".encode()).decode()
    url = base_url.rstrip("/") + "/api/v2/" + path.lstrip("/")
    req = Request(url, headers={"Authorization": f"Basic {token}", "Accept": "application/json"})
    try:
        with urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except HTTPError as e:
        raise RuntimeError(f"listmonk API {path} -> HTTP {e.code}: {e.read().decode()[:200]}") from e
    except URLError as e:
        raise RuntimeError(f"listmonk API {path} unreachable: {e.reason}") from e


def _as_int(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _as_dt(v):
    """Parse an ISO datetime string from the API into a datetime object.
    The standard model expects datetime; passing raw strings breaks is_active()
    and any date arithmetic downstream.
    """
    if not v or isinstance(v, datetime):
        return v
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def collect_campaigns(base_url, user, password, campaign_id=None) -> list[Campaign]:
    if campaign_id is not None:
        data = _request(base_url, user, password, f"campaigns/{campaign_id}")
        items = [data.get("data", data)]
    else:
        data = _request(base_url, user, password, "campaigns?per_page=100")
        items = data.get("data", [])
    out = []
    for c in items:
        if isinstance(c, dict) and c.get("id"):
            out.append(Campaign(
                id=_as_int(c.get("id")),
                subject=c.get("name") or c.get("subject") or "",
                status=c.get("status") or "draft",
                to_send=_as_int(c.get("to_send")),
                sent=_as_int(c.get("sent")),
                send_at=_as_dt(c.get("send_at")),
                started_at=_as_dt(c.get("started_at")),
            ))
    return out


def collect_stats(base_url, user, password, campaign_id) -> StatsSnapshot:
    data = _request(base_url, user, password, f"campaigns/{campaign_id}/stats")
    d = data.get("data", data)
    # listmonk stats field names vary slightly by version; map defensively.
    return StatsSnapshot(
        campaign_id=campaign_id,
        sent=_as_int(d.get("sent")),
        delivered=_as_int(d.get("delivered") or d.get("sent")),
        views=_as_int(d.get("views") or d.get("opened")),
        clicks=_as_int(d.get("clicks")),
        bounces=_as_int(d.get("bounces")),
        complaints=_as_int(d.get("complaints")),
        unsubscribes=_as_int(d.get("unsubscribes") or d.get("unsub")),
        captured_at=datetime.now(),
    )


def collect_subscribers(base_url, user, password, query="") -> list[Subscriber]:
    path = "subscribers?per_page=1000"
    if query:
        from urllib.parse import quote
        path += "&query=" + quote(query)
    data = _request(base_url, user, password, path)
    out = []
    for s in data.get("data", []):
        if isinstance(s, dict) and s.get("email"):
            out.append(Subscriber(
                email=s["email"],
                name=s.get("name") or "",
                status=s.get("status") or "active",
                tags=s.get("tags") or [],
                subscribed_at=_as_dt(s.get("created_at") or s.get("subscribed_at")),
                last_engaged_at=_as_dt(s.get("last_engaged_at")),
                engagement_score=float(s.get("engagement_score") or 0),
            ))
    return out


def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    # env override for secrets: never store credentials in committed config.
    cfg["listmonk_url"] = os.getenv("LISTMONK_URL", cfg.get("listmonk_url", ""))
    cfg["listmonk_user"] = os.getenv("LISTMONK_USER", cfg.get("listmonk_user", ""))
    cfg["listmonk_password"] = os.getenv("LISTMONK_PASSWORD", cfg.get("listmonk_password", ""))
    return cfg


def main(argv=None):
    ap = argparse.ArgumentParser(description="Collect listmonk data into the standard model")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--campaign", type=int, default=None, help="Only collect this campaign id")
    ap.add_argument("--dry-run", action="store_true", help="Print collected data, do not write")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    url, user, pw = cfg["listmonk_url"], cfg["listmonk_user"], cfg["listmonk_password"]
    if not all([url, user, pw]):
        print("ERROR: set listmonk_url/user/password in config or env (LISTMONK_*)", file=sys.stderr)
        return 2

    campaigns = collect_campaigns(url, user, pw, args.campaign)
    snapshots = [collect_stats(url, user, pw, c.id) for c in campaigns]
    subscribers = collect_subscribers(url, user, pw)

    if args.dry_run:
        print(json.dumps({
            "campaigns": [to_dict(c) for c in campaigns],
            "stats": [to_dict(s) for s in snapshots],
            "subscribers_count": len(subscribers),
        }, ensure_ascii=False, indent=2))
        return 0

    adapter = get_adapter(cfg.get("database", {"type": "sqlite", "path": "em.db"}))
    try:
        for c in campaigns:
            adapter.upsert_campaign(c)
        for s in snapshots:
            adapter.save_stats(s)
        for sub in subscribers:
            adapter.upsert_subscriber(sub)
    finally:
        # Release the DB handle (Windows locks the file until closed).
        conn = getattr(adapter, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    print(f"OK: {len(campaigns)} campaigns, {len(snapshots)} snapshots, {len(subscribers)} subscribers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
