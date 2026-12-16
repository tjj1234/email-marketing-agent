"""End-to-end test for the offline simulation backend.

Drives the FULL workflow a user will walk through in a fresh WorkBuddy
conversation, and asserts the send gate, state machine, undo flavors and
analysis reuse all behave. No real sending, no network.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

# Isolate test state so running the suite never wipes an in-progress real drill.
_TMP = tempfile.TemporaryDirectory(prefix="em-sim-test-")
os.environ["SIM_STATE_PATH"] = str(Path(_TMP.name) / "sim-state.json")

import simulator as sim  # noqa: E402

PASS = []
FAIL = []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (" :: " + detail if detail and not cond else ""))


def run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = sim.main(args)
    return rc, json.loads(buf.getvalue())


def make_csv(path, rows):
    lines = ["email,name,status,tags,last_engaged_at,engagement_score"]
    for r in rows:
        lines.append(",".join([
            r["email"], r.get("name", ""), r.get("status", "active"),
            "|".join(r.get("tags", [])), r.get("last_engaged_at", ""),
            str(r.get("engagement_score", 0)),
        ]))
    path.write_text("\n".join(lines), encoding="utf-8")


def main():
    # fresh state
    run(["reset"])

    # init provider profile
    _, r = run(["init", "--sender", "ses", "--quota", "45000"])
    check("sim.init ok", r["ok"] and r["provider"]["max_per_day"] == 45000)

    # import subscribers (mix active/inactive/unsubscribed)
    with tempfile.TemporaryDirectory() as td:
        csv = Path(td) / "subs.csv"
        make_csv(csv, [
            {"email": "a@x.com", "name": "A", "status": "active", "tags": ["active"], "engagement_score": 0.9},
            {"email": "b@x.com", "name": "B", "status": "active", "tags": ["active"], "engagement_score": 0.1},
            {"email": "c@x.com", "name": "C", "status": "unsubscribed", "tags": ["active"]},
            {"email": "d@x.com", "name": "D", "status": "active", "tags": ["vip"], "engagement_score": 0.5},
        ])
        _, r = run(["import", "--csv", str(csv)])
        check("sim.import 4 rows", r["ok"] and r["imported"] == 4, str(r))

    # segment: tag=active within 30d -> real count, not estimated.
    # a,b engaged recently? no last_engaged_at here => is_active(within_days) False for all.
    # Use no within-days filter: tag=active & status=active => 2 (a,b), excludes unsubscribed c.
    _, r = run(["segment", "--tag", "active", "--name", "active"])
    check("sim.segment real count=2", r["ok"] and r["segment"]["count"] == 2, str(r))

    # template WITHOUT unsubscribe
    run(["template", "--name", "welcome", "--subject", "新品通知", "--preview", "看看新到的"])
    # draft
    _, r = run(["draft", "--subject", "新品通知", "--template", "welcome", "--segment", "active"])
    check("sim.draft created id=1", r["ok"] and r["campaign"]["id"] == 1 and r["campaign"]["status"] == "draft")

    # GATE 1: try to schedule before approval -> refused
    _, r = run(["schedule", "--campaign", "1", "--at", "2026-12-20T09:00:00"])
    check("sim.gate: unapproved schedule refused", (not r["ok"]) and "批准" in r["message"], str(r))

    # confirmation with template lacking unsubscribe + no auth + no seed -> not satisfied
    _, r = run(["confirmation", "--campaign", "1"])
    check("sim.confirmation flags missing items", (not r["ok"]) and "unsubscribe" in r.get("missing", []), str(r))

    # approve should be refused while confirmation incomplete
    _, r = run(["approve", "--campaign", "1"])
    check("sim.gate: approve refused when incomplete", not r["ok"])

    # fix: template with unsubscribe, seed test inbox, auth verified
    run(["template", "--name", "welcome", "--subject", "新品通知", "--preview", "看看新到的", "--with-unsubscribe"])
    run(["seed-test", "--campaign", "1", "--result", "inbox"])
    _, r = run(["confirmation", "--campaign", "1", "--auth-verified"])
    check("sim.confirmation all satisfied", r["ok"] and r["confirmation"]["all_satisfied"], str(r))
    check("sim.confirmation count from query", r["confirmation"]["audience"]["count"] == 2)

    # approve now succeeds
    _, r = run(["approve", "--campaign", "1", "--by", "tester"])
    check("sim.approve ok", r["ok"] and r["approved"])

    # schedule
    _, r = run(["schedule", "--campaign", "1", "--at", "2026-12-20T09:00:00"])
    check("sim.schedule ok after approval", r["ok"] and r["campaign"]["status"] == "scheduled")

    # status shows queued approximation
    _, r = run(["status", "--campaign", "1"])
    check("sim.status queued approx", r["ok"] and r["status"]["queued_approx"] == 2 and "近似" in r["status"]["queued_note"])

    # undo flavor 1: scheduled -> draft (full undo), approval invalidated
    _, r = run(["cancel", "--campaign", "1"])
    check("sim.cancel scheduled->draft full undo", r["ok"] and r["campaign"]["status"] == "draft" and "一封未发" in r["message"])
    check("P3-2 approval cleared after full undo", r["campaign"]["approved"] is False and r["campaign"]["confirmation"] is None)
    # re-schedule without fresh approval must be refused
    _, r = run(["schedule", "--campaign", "1", "--at", "2026-12-20T09:00:00"])
    check("P3-2 re-schedule needs fresh approval", (not r["ok"]) and "批准" in r["message"])
    # fresh confirmation + approval then re-schedule
    run(["confirmation", "--campaign", "1", "--auth-verified"])
    run(["approve", "--campaign", "1", "--by", "tester"])
    run(["schedule", "--campaign", "1", "--at", "2026-12-20T09:00:00"])

    # advance to running, then pause/resume
    _, r = run(["advance", "--campaign", "1", "--delta", "1"])
    check("sim.advance -> running", r["ok"] and r["campaign"]["status"] == "running" and r["campaign"]["sent"] == 1)

    _, r = run(["pause", "--campaign", "1"])
    check("sim.pause running->paused", r["ok"] and r["campaign"]["status"] == "paused")
    _, r = run(["resume", "--campaign", "1"])
    check("sim.resume paused->running", r["ok"] and r["campaign"]["status"] == "running")

    # illegal transition: running -> scheduled should be refused
    run(["advance", "--campaign", "1", "--delta", "5"])  # finishes
    _, r = run(["resume", "--campaign", "1"])
    check("sim.gate: illegal transition refused", (not r["ok"]) and "非法" in r["message"], str(r))

    # collect + analyze reuses real module
    _, r = run(["collect", "--campaign", "1", "--preset", "bounce"])
    check("sim.collect snapshot", r["ok"] and r["snapshot"]["bounces"] > 0)
    _, r = run(["analyze", "--report", "all"])
    check("sim.analyze all", r["ok"] and "overview" in r["report"] and "findings" in r["report"]["diagnose"])
    check("sim.analyze flags bounce anomaly", any(f.get("metric") == "bounce_rate" for f in r["report"]["diagnose"]["findings"]))
    check("sim.analyze text rendered", "整体概览" in r.get("text", ""))

    # state persistence sanity
    _, r = run(["state"])
    check("sim.state persisted", r["ok"] and r["state"]["campaigns"]["1"]["status"] == "finished"
          and r["state"]["snapshots"] == 1 and r["state"]["subscribers"] == 4)

    # reset cleans (only the isolated temp state file, never the real drill state)
    run(["reset"])
    _, r = run(["state"])
    check("sim.reset cleans state", r["ok"] and r["state"]["subscribers"] == 0 and r["state"]["campaigns"] == {})

    print(f"\nRESULT: {len(PASS)} PASS / {len(FAIL)} FAIL")
    if FAIL:
        print("FAILED: " + ", ".join(FAIL))
        return 1
    print("SIMULATION E2E ALL PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
