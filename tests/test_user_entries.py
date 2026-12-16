"""Tests for the three user-facing entry points added per user feedback:
upload-emails (paste emails), setup-sender (authorize sending domain),
templates (list & pick a template).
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

_TMP = tempfile.TemporaryDirectory(prefix="em-entries-test-")
os.environ["SIM_STATE_PATH"] = str(Path(_TMP.name) / "sim-state.json")

import simulator as sim  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (" :: " + detail if detail and not cond else ""))


def run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = sim.main(args)
    return rc, json.loads(buf.getvalue())


def main():
    run(["reset"])

    # 1. upload-emails: paste text, multiple separators, dedupe + invalid skip
    text = "a@x.com\n b@y.com, c@z.com；bad-email\n a@x.com"
    _, r = run(["upload-emails", "--text", text, "--tag", "active"])
    check("upload-emails imports pasted emails", r["ok"] and r["imported"] == 3 and r["skipped"] == 1, str(r))
    check("upload-emails dedupes", r["total"] == 3)

    # 2. setup-sender: auth declaration flows into confirmation
    _, r = run(["setup-sender", "--domain", "example.com", "--sender", "ses",
                "--from-email", "hi@example.com", "--spf", "--dkim", "--dmarc", "--quota", "45000"])
    check("setup-sender ok when all auth declared", r["ok"] and r["sender_auth"]["all_verified"])

    # template + segment + draft so confirmation can be built
    run(["template", "--name", "welcome", "--subject", "Hi", "--with-unsubscribe"])
    run(["segment", "--tag", "active", "--name", "active"])
    run(["draft", "--subject", "Hi", "--template", "welcome", "--segment", "active"])
    run(["seed-test", "--campaign", "1", "--result", "inbox"])
    _, r = run(["confirmation", "--campaign", "1"])  # no --auth-verified: must read setup-sender
    check("confirmation reads auth from setup-sender", r["ok"] and r["confirmation"]["authentication"]["ok"], str(r))
    check("confirmation shows domain/from", r["confirmation"]["authentication"]["domain"] == "example.com")

    # 3. templates list
    _, r = run(["templates"])
    check("templates lists library", r["ok"] and len(r["templates"]) == 1 and r["templates"][0]["name"] == "welcome")

    # setup-sender with missing auth -> confirmation should fail auth item
    run(["reset"])
    run(["setup-sender", "--domain", "example.com", "--spf"])  # dkim/dmarc missing
    run(["upload-emails", "--text", "x@y.com", "--tag", "active"])
    run(["template", "--name", "t", "--subject", "S", "--with-unsubscribe"])
    run(["segment", "--tag", "active", "--name", "active"])
    run(["draft", "--subject", "S", "--template", "t", "--segment", "active"])
    run(["seed-test", "--campaign", "1", "--result", "inbox"])
    _, r = run(["confirmation", "--campaign", "1"])
    check("confirmation blocks incomplete domain auth", (not r["ok"]) and "authentication" in r.get("missing", []), str(r))

    # 4. malformed emails must be skipped (found in acceptance-report recheck)
    run(["reset"])
    messy = "good@x.com\nbad@@bad\na@\n@b.com\nplainaddress\nAlso.Good+tag@y.co.uk"
    _, r = run(["upload-emails", "--text", messy, "--tag", "active"])
    # only good@x.com and Also.Good+tag@y.co.uk are valid -> 2 imported, 4 skipped
    check("malformed emails skipped, valid kept", r["ok"] and r["imported"] == 2 and r["skipped"] == 4, str(r))
    check("no malformed email stored", r["total"] == 2, str(r))

    print(f"\nRESULT: {len(PASS)} PASS / {len(FAIL)} FAIL")
    if FAIL:
        print("FAILED: " + ", ".join(FAIL))
        return 1
    print("USER ENTRY TESTS ALL PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
