"""Offline tests: no listmonk, no PostgreSQL, no network, no credentials.
Run: python tests/test_pipeline.py
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from models import Campaign, ProviderProfile, StatsSnapshot, Subscriber
from db import SQLiteAdapter
from analyze import build_report, overview, diagnose, compare


def make_adapter():
    a = SQLiteAdapter(":memory:")
    now = datetime.now()
    # subscribers
    a.upsert_subscriber(Subscriber("a@x.com", "A", tags=["active"],
                                   last_engaged_at=now - timedelta(days=2), engagement_score=8))
    a.upsert_subscriber(Subscriber("b@x.com", "B", tags=[],
                                   last_engaged_at=now - timedelta(days=90), engagement_score=1))
    a.upsert_subscriber(Subscriber("c@x.com", "C", status="unsubscribed"))
    # campaigns + two snapshots each to form a trend
    a.upsert_campaign(Campaign(1, "Welcome", "finished", to_send=1000, sent=1000,
                               started_at=now - timedelta(days=7)))
    a.upsert_campaign(Campaign(2, "Promo", "running", to_send=3200, sent=2180,
                               started_at=now - timedelta(hours=2)))
    a.save_stats(StatsSnapshot(1, sent=1000, views=250, clicks=40, bounces=8,
                               captured_at=now - timedelta(days=7)))
    a.save_stats(StatsSnapshot(1, sent=1000, views=280, clicks=45, bounces=8,
                               captured_at=now - timedelta(days=6)))
    a.save_stats(StatsSnapshot(2, sent=2180, views=300, clicks=70, bounces=60, complaints=4,
                               captured_at=now - timedelta(hours=1)))
    return a, now


def test_subscribers_active():
    a, _ = make_adapter()
    all_subs = a.get_subscribers()
    active = a.get_subscribers(active_within_days=30)
    assert len(all_subs) == 3, all_subs
    assert [s.email for s in active] == ["a@x.com"], active
    print("PASS subscribers/active-filter (active count = real query result, not estimated)")


def test_campaign_queue():
    a, _ = make_adapter()
    c = a.get_campaign(2)
    assert c.status == "running"
    assert c.queued_approx == 1020
    print(f"PASS campaign queue approx = {c.queued_approx} (to_send - sent, approximate)")


def test_overview():
    a, _ = make_adapter()
    rep = build_report(a, "overview")
    assert rep["totals"]["campaigns"] == 2
    assert rep["rates_pct"]["open_rate"] is not None
    print("PASS overview:", rep["rates_pct"])


def test_diagnose_flags():
    a, _ = make_adapter()
    rep = build_report(a, "diagnose")
    # campaign 2 bounce_rate = 60/2180 ~ 2.75% > 2% -> red; complaint 4/2180 ~0.18% >0.1% -> red
    levels = [f["level"] for f in rep["findings"]]
    assert "red" in levels, rep
    print("PASS diagnose flagged anomalies:", [f.get("metric") for f in rep["findings"] if f["level"] == "red"])


def test_compare():
    a, _ = make_adapter()
    rep = build_report(a, "compare")
    rows = rep["ranked_by_open_rate"]
    assert len(rows) == 2
    assert rows[0]["open_rate_pct"] >= rows[1]["open_rate_pct"]
    print("PASS compare ranking:", [(r["campaign_id"], r["open_rate_pct"]) for r in rows])


def test_profile_quota():
    p = ProviderProfile("ses", max_per_day=50000, rate_per_min=1000)
    plan = p.plan_quota(audience_size=45000, remaining_quota=45000)
    assert plan["batches"] == 1 and not plan["over_quota"]
    plan2 = p.plan_quota(audience_size=60000, remaining_quota=45000)
    assert plan2["over_quota"] and plan2["batches"] == 2
    print("PASS provider quota plan:", plan2)


if __name__ == "__main__":
    test_subscribers_active()
    test_campaign_queue()
    test_overview()
    test_diagnose_flags()
    test_compare()
    test_profile_quota()
    print("\nALL TESTS PASSED")
