"""Regression tests for the P1/P2/P3 issues found in the audit checklist.

Every test here failed before the fix and passes after. No network, no real
listmonk, no sending.
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import collect as collect_mod       # noqa: E402
import analyze as analyze_mod       # noqa: E402
from models import StatsSnapshot    # noqa: E402

PASS = []
FAIL = []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (" :: " + detail if detail and not cond else ""))


def main():
    # ---------- P1-1: delivered=0 must NOT fall back to sent ----------
    d = {"sent": 500, "delivered": 0, "views": 0, "opened": 999, "unsubscribes": 0, "unsub": 777}
    check("P1-1 delivered=0 preserved", collect_mod._first_present(d, "delivered", "sent") == 0)
    check("P1-1 views=0 preserved (not fallback to opened)", collect_mod._first_present(d, "views", "opened") == 0)
    check("P1-1 unsubscribes=0 preserved", collect_mod._first_present(d, "unsubscribes", "unsub") == 0)
    check("P1-1 missing key still falls back", collect_mod._first_present({"sent": 500}, "delivered", "sent") == 500)

    # ---------- P1-2: mixed None / datetime captured_at must not crash ----------
    now = datetime.now()
    hist = [
        StatsSnapshot(campaign_id=1, sent=100, views=30, captured_at=now),
        StatsSnapshot(campaign_id=2, sent=100, views=10, captured_at=None),
        StatsSnapshot(campaign_id=3, sent=100, views=20, captured_at=now - timedelta(days=1)),
    ]
    try:
        ov = analyze_mod.overview(hist)
        tr = analyze_mod.trend(hist)
        check("P1-2 overview with None captured_at", ov["totals"]["campaigns"] == 3)
        check("P1-2 trend with None captured_at", len(tr["points"]) == 3)
    except TypeError as e:
        check("P1-2 no TypeError on mixed timestamps", False, str(e))

    # aware + naive mixed
    aware = StatsSnapshot(campaign_id=4, sent=10, captured_at=datetime.now().replace(tzinfo=__import__("datetime").timezone.utc))
    naive = StatsSnapshot(campaign_id=5, sent=10, captured_at=datetime.now())
    try:
        analyze_mod.trend([aware, naive])
        check("P1-2 aware+naive timestamps ok", True)
    except TypeError as e:
        check("P1-2 aware+naive timestamps ok", False, str(e))

    # ---------- P1-3: pagination helper exists and loops ----------
    # Verify _collect_paged by monkeypatching _request with a fake paged source.
    orig_request = collect_mod._request
    pages = {1: [{"id": i} for i in range(1000)], 2: [{"id": i} for i in range(1000, 1005)]}
    calls = []

    def fake_request(base, user, pw, path):
        calls.append(path)
        # parse the real 'page=' param, not the substring inside 'per_page='
        page = 1
        for part in path.split("&"):
            if part.startswith("page="):
                page = int(part.split("=", 1)[1])
        return {"data": pages.get(page, [])}

    try:
        collect_mod._request = fake_request
        items, cap = collect_mod._collect_paged("http://x", "u", "p", "subscribers", per_page=1000)
        check("P1-3 paginates past 1000", len(items) == 1005 and any("page=2" in c for c in calls))
        check("P1-3 hit_cap false on short last page", cap is False)
    finally:
        collect_mod._request = orig_request

    # ---------- P3-1: diagnose with unknown campaign_id must not dump all ----------
    hist2 = [
        StatsSnapshot(campaign_id=1, sent=1000, views=100, bounces=50, complaints=5, captured_at=now),
    ]
    diag_missing = analyze_mod.diagnose(hist2, 999)
    check("P3-1 unknown id returns explicit error", diag_missing["findings"][0].get("level") == "error"
          and "不存在" in diag_missing["findings"][0].get("message", ""))
    diag_ok = analyze_mod.diagnose(hist2, 1)
    check("P3-1 existing id still diagnoses", any(f.get("metric") for f in diag_ok["findings"]))

    # ---------- P2-4: best_send_time no longer masquerades as implemented ----------
    bst = analyze_mod.best_send_time(hist2)
    check("P2-4 best_time marked not_implemented", bst.get("status") == "not_implemented")

    print(f"\nRESULT: {len(PASS)} PASS / {len(FAIL)} FAIL")
    if FAIL:
        print("FAILED: " + ", ".join(FAIL))
        return 1
    print("REGRESSION TESTS ALL PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
