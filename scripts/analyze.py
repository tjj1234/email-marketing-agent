"""Analysis module: turn raw stats into an overall report.

listmonk gives raw numbers; this module is the skill's core value: trends,
campaign comparison, anomaly diagnosis, best send time, and next-step advice.
Reads only through DataAdapter, so switching DB never touches this file.

Usage:
    python scripts/analyze.py --config config.json --report overview
    python scripts/analyze.py --config config.json --report trend
    python scripts/analyze.py --config config.json --campaign 42
    python scripts/analyze.py --config config.json --report all --json
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime
from statistics import mean

from db import get_adapter
from models import StatsSnapshot

# Thresholds used for anomaly flags (documented, not invented industry benchmarks).
BOUNCE_RED = 0.02      # 2%
COMPLAINT_RED = 0.001  # 0.1%


def _rate(n, d):
    return n / d if d else None


def _pct(v):
    return None if v is None else round(v * 100, 2)


def _sort_key(s: "StatsSnapshot"):
    """Total order over snapshots, safe when captured_at is None.

    The old key `(x.captured_at or x.campaign_id * 0)` mixed int and datetime,
    raising TypeError whenever some snapshots lacked a timestamp. Use a
    uniform tuple: (has_time, time_or_min, campaign_id).
    """
    t = s.captured_at
    if t is not None and t.tzinfo is not None:
        t = t.replace(tzinfo=None)  # normalize aware -> naive for comparison
    return (t is not None, t or datetime.min, s.campaign_id)


def latest_per_campaign(history: list[StatsSnapshot]) -> dict[int, StatsSnapshot]:
    out = {}
    for s in sorted(history, key=_sort_key):
        out[s.campaign_id] = s  # last write wins -> latest snapshot
    return out


def overview(history: list[StatsSnapshot]) -> dict:
    latest = latest_per_campaign(history)
    totals = {
        "campaigns": len(latest),
        "sent": sum(s.sent for s in latest.values()),
        "views": sum(s.views for s in latest.values()),
        "clicks": sum(s.clicks for s in latest.values()),
        "bounces": sum(s.bounces for s in latest.values()),
        "complaints": sum(s.complaints for s in latest.values()),
        "unsubscribes": sum(s.unsubscribes for s in latest.values()),
    }
    sent = totals["sent"]
    return {
        "totals": totals,
        "rates_pct": {
            "open_rate": _pct(_rate(totals["views"], sent)),
            "click_rate": _pct(_rate(totals["clicks"], sent)),
            "click_to_open": _pct(_rate(totals["clicks"], totals["views"])),
            "bounce_rate": _pct(_rate(totals["bounces"], sent)),
            "complaint_rate": _pct(_rate(totals["complaints"], sent)),
            "unsubscribe_rate": _pct(_rate(totals["unsubscribes"], sent)),
        },
        "note": "sent = 提交给发信通道数，非送达数；比率口径按此计算。",
    }


def trend(history: list[StatsSnapshot]) -> dict:
    """List growth / engagement trend across collected snapshots."""
    points = sorted(history, key=_sort_key)
    series = []
    for s in points:
        series.append({
            "captured_at": s.captured_at.isoformat() if s.captured_at else None,
            "campaign_id": s.campaign_id,
            "sent": s.sent,
            "open_rate_pct": _pct(s.open_rate),
            "click_rate_pct": _pct(s.click_rate),
            "bounce_rate_pct": _pct(s.bounce_rate),
        })
    rates = [s.open_rate for s in points if s.open_rate is not None]
    return {
        "points": series,
        "open_rate_avg_pct": _pct(mean(rates)) if rates else None,
        "direction": _direction(rates) if len(rates) >= 2 else "insufficient_data",
    }


def _direction(values):
    half = len(values) // 2
    if half == 0:
        return "insufficient_data"
    early, late = mean(values[:half]), mean(values[half:])
    if late > early * 1.1:
        return "up"
    if late < early * 0.9:
        return "down"
    return "flat"


def compare(history: list[StatsSnapshot]) -> dict:
    latest = latest_per_campaign(history)
    rows = []
    for cid, s in latest.items():
        rows.append({
            "campaign_id": cid,
            "sent": s.sent,
            "open_rate_pct": _pct(s.open_rate),
            "click_rate_pct": _pct(s.click_rate),
            "click_to_open_pct": _pct(s.click_to_open),
            "bounce_rate_pct": _pct(s.bounce_rate),
        })
    rows.sort(key=lambda r: (r["open_rate_pct"] or 0), reverse=True)
    return {"ranked_by_open_rate": rows}


def diagnose(history: list[StatsSnapshot], campaign_id: int | None = None) -> dict:
    latest = latest_per_campaign(history)
    if campaign_id is not None and campaign_id not in latest:
        # Never silently fall back to all campaigns: the user thinks they are
        # looking at one campaign's diagnosis but sees everything instead.
        return {"findings": [{"level": "error", "campaign_id": campaign_id,
                              "message": f"活动 #{campaign_id} 不存在（或尚无采集数据），无法诊断。"}]}
    targets = {campaign_id: latest[campaign_id]} if campaign_id in latest else latest
    findings = []
    for cid, s in targets.items():
        if s.bounce_rate is not None and s.bounce_rate >= BOUNCE_RED:
            findings.append({
                "campaign_id": cid, "level": "red", "metric": "bounce_rate",
                "value_pct": _pct(s.bounce_rate), "threshold_pct": _pct(BOUNCE_RED),
                "advice": "退信率超红线：查名单质量（是否买的/陈旧的）、SPF/DKIM/DMARC 认证、域名是否预热。必要时暂停后续发送。",
            })
        if s.complaint_rate is not None and s.complaint_rate >= COMPLAINT_RED:
            findings.append({
                "campaign_id": cid, "level": "red", "metric": "complaint_rate",
                "value_pct": _pct(s.complaint_rate), "threshold_pct": _pct(COMPLAINT_RED),
                "advice": "投诉率超红线：立即停发排查——同意来源、内容相关性、退订入口是否明显。",
            })
        if s.open_rate is not None and s.open_rate < 0.1 and s.sent >= 100:
            findings.append({
                "campaign_id": cid, "level": "warn", "metric": "open_rate",
                "value_pct": _pct(s.open_rate),
                "advice": "打开率偏低：先确认是否进垃圾箱（种子测试），再看标题/发件人名称、发送时段。",
            })
    if not findings:
        findings.append({"level": "ok", "message": "各项指标在阈值内，未发现异常。"})
    return {"findings": findings}


def best_send_time(history: list[StatsSnapshot]) -> dict:
    # Honestly marked as not implemented. It used to return a placeholder that
    # looked like a feature while being advertised as core value in SKILL.md.
    return {
        "status": "not_implemented",
        "note": "最佳发送时段尚未实现：需要把 campaign.started_at 与 stats 关联后按周几/时段聚合。此项不计入已交付分析能力。",
    }


def build_report(adapter, which: str, campaign_id: int | None = None) -> dict:
    history = adapter.get_stats_history(campaign_id)
    if which == "overview":
        return overview(history)
    if which == "trend":
        return trend(history)
    if which == "compare":
        return compare(history)
    if which == "diagnose":
        return diagnose(history, campaign_id)
    if which == "best_time":
        return best_send_time(history)
    if which == "all":
        return {
            "overview": overview(history),
            "trend": trend(history),
            "compare": compare(history),
            "diagnose": diagnose(history, campaign_id),
            "best_send_time": best_send_time(history),
        }
    raise ValueError(f"Unknown report: {which}")


def render_text(report: dict) -> str:
    lines = []
    if "totals" in report:
        t, r = report["totals"], report["rates_pct"]
        lines.append("== 整体概览 ==")
        lines.append(f"活动 {t['campaigns']} 个 | 提交 {t['sent']} | 打开 {t['views']} | 点击 {t['clicks']} | 退信 {t['bounces']} | 投诉 {t['complaints']}")
        lines.append("比率(%)：" + "  ".join(f"{k}={v}" for k, v in r.items()))
        lines.append(report["note"])
    if "findings" in report:
        lines.append("\n== 异常诊断 ==")
        for f in report["findings"]:
            lines.append(f"[{f['level'].upper()}] " + str(f.get("message") or f.get("advice")))
    if "ranked_by_open_rate" in report:
        lines.append("\n== 活动对比（按打开率） ==")
        for row in report["ranked_by_open_rate"]:
            lines.append(f"#{row['campaign_id']} 打开率={row['open_rate_pct']}% 点击率={row['click_rate_pct']}% 退信率={row['bounce_rate_pct']}%")
    if "points" in report:
        lines.append(f"\n== 趋势 ==\n方向: {report['direction']} | 平均打开率: {report['open_rate_avg_pct']}%")
        for p in report["points"]:
            lines.append(f"  {p['captured_at']} c{p['campaign_id']} 打开率={p['open_rate_pct']}%")
    if "status" in report and report["status"] == "not_implemented":
        lines.append("\n== 最佳发送时段（未实现，仅供参考） ==\n" + report["note"])
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Analyze collected email stats")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--report", default="all", choices=["overview", "trend", "compare", "diagnose", "best_time", "all"])
    ap.add_argument("--campaign", type=int, default=None)
    ap.add_argument("--json", action="store_true", help="Output raw JSON")
    args = ap.parse_args(argv)

    with open(args.config, encoding="utf-8") as f:
        cfg = json.load(f)
    adapter = get_adapter(cfg.get("database", {"type": "sqlite", "path": "em.db"}))
    report = build_report(adapter, args.report, args.campaign)
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render_text(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
