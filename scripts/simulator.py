"""Offline simulation backend for the email-marketing skill.

Lets an agent drive the FULL email-marketing workflow through conversation,
with NO listmonk server, NO MCP tools, NO sender account and NO real sending.
State is persisted to a local JSON file, so a multi-turn conversation stays
continuous across commands. The analysis step reuses the REAL analyze.py module
so the numbers a user sees in a drill match a real deployment.

This is a TRAINING / ACCEPTANCE harness. Every "send" is simulated: it cannot
email anyone. The send gate (six-item confirmation + explicit human approval)
is enforced exactly as in the real skill -- scheduling or advancing a campaign
without approval is refused.

Usage (all commands print one JSON object to stdout):
    python scripts/simulator.py reset
    python scripts/simulator.py init --sender ses --quota 45000
    python scripts/simulator.py upload-emails --text "a@x.com, b@y.com" --tag active   # paste emails
    python scripts/simulator.py import --csv examples/subscribers-template.csv          # or CSV
    python scripts/simulator.py setup-sender --domain example.com --spf --dkim --dmarc  # authorize domain
    python scripts/simulator.py templates                                                # list template library
    python scripts/simulator.py segment --tag active --within-days 30
    python scripts/simulator.py template --name welcome --subject "Hi {{ .Subscriber.Name }}" --with-unsubscribe
    python scripts/simulator.py draft --subject "新品通知" --template welcome --segment active
    python scripts/simulator.py preview --campaign 1
    python scripts/simulator.py seed-test --campaign 1 --result inbox
    python scripts/simulator.py confirmation --campaign 1
    python scripts/simulator.py approve --campaign 1
    python scripts/simulator.py schedule --campaign 1 --at 2026-12-17T09:00:00
    python scripts/simulator.py status --campaign 1
    python scripts/simulator.py advance --campaign 1 --delta 40
    python scripts/simulator.py pause --campaign 1
    python scripts/simulator.py resume --campaign 1
    python scripts/simulator.py cancel --campaign 1
    python scripts/simulator.py collect --campaign 1 --preset good
    python scripts/simulator.py analyze --report all
    python scripts/simulator.py state
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Reuse the real model + analysis modules (same directory).
from models import Subscriber, Campaign, StatsSnapshot, ProviderProfile, to_dict
import analyze as analyze_mod

# Tests (and power users) can override the state file via env so running the
# test suite never wipes an in-progress drill in the global state file.
STATE_PATH = Path(os.environ.get("SIM_STATE_PATH", str(Path(__file__).resolve().parent / ".sim-state.json")))

# Allowed status transitions, mirrored from SKILL.md / references/campaign-status.md.
TRANSITIONS = {
    "draft": {"scheduled"},
    "scheduled": {"running", "draft"},           # scheduled->draft = full undo
    "running": {"finished", "paused", "cancelled"},
    "paused": {"running", "cancelled"},
    "cancelled": set(),
    "finished": set(),
}


# ---------------------------------------------------------------------------
# state helpers
# ---------------------------------------------------------------------------
def _blank() -> dict:
    return {
        "mode": "simulation",
        "note": "所有发送均为模拟，不会对任何真实收件人发信。",
        "initialized_at": None,
        "provider": None,
        "subscribers": [],
        "segments": {},
        "templates": {},
        "campaigns": {},
        "next_campaign_id": 1,
        "snapshots": [],
        "actions": [],
    }


def load() -> dict:
    if not STATE_PATH.exists():
        return _blank()
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return _blank()


def save(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def audit(state: dict, action: str, detail: str) -> None:
    state["actions"].append({
        "at": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "detail": detail,
    })


def emit(action: str, ok: bool, message: str, **data) -> int:
    payload = {"action": action, "ok": ok, "message": message}
    payload.update(data)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if ok else 2


def _parse_dt(value):
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    text = str(value).strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _get_campaign(state: dict, cid: int):
    c = state["campaigns"].get(str(cid))
    return c


def _count_active(state: dict, tag: str | None, within_days: int | None) -> tuple[int, str]:
    """Real count from stored subscribers, never estimated."""
    subs = []
    for raw in state["subscribers"]:
        sub = Subscriber(
            email=raw["email"],
            name=raw.get("name", ""),
            status=raw.get("status", "active"),
            tags=raw.get("tags", []),
            subscribed_at=_parse_dt(raw.get("subscribed_at")),
            last_engaged_at=_parse_dt(raw.get("last_engaged_at")),
            engagement_score=float(raw.get("engagement_score") or 0),
        )
        if tag and tag not in sub.tags:
            continue
        if not sub.is_active(within_days=within_days):
            continue
        subs.append(sub)
    parts = []
    if tag:
        parts.append(f"tag={tag}")
    if within_days is not None:
        parts.append(f"engaged<={within_days}d")
    flt = " & ".join(parts) if parts else "status=active"
    return len(subs), flt


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------
def cmd_reset(args, state):
    fresh = _blank()
    save(fresh)
    return emit("reset", True, "演练状态已清空，可以重新开始完整流程。")


def cmd_init(args, state):
    p = ProviderProfile(
        name=args.sender,
        max_per_day=args.quota,
        rate_per_min=args.rate,
        supports_batch=not args.no_batch,
        bounce_webhook=args.bounce_webhook,
    )
    state["provider"] = to_dict(p)
    state["initialized_at"] = datetime.now(timezone.utc).isoformat()
    audit(state, "init", f"provider={p.name} quota={p.max_per_day}/day")
    save(state)
    return emit("init", True, "演练环境已初始化（发件商 profile 已设定，仅用于配额预估，不会真实发信）。",
                provider=state["provider"])


def _valid_email(email: str) -> bool:
    """Basic public-email format check.

    Rejects malformed addresses (bad@@bad, a@, @b.com, plainaddress,
    no-dot domains) that would otherwise inflate the confirmed audience count
    and, in a real deployment, turn into bounces that damage sender reputation.
    Deliberately conservative: only accepts local@domain.tld form.
    """
    import re
    return bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email))


def _add_subscribers(state, rows: list[dict], tags: list[str] | None = None) -> tuple[int, int]:
    """Upsert subscriber rows by email. Returns (added, skipped).

    added counts distinct emails actually written; duplicate emails within the
    same batch overwrite (last wins) but count once, so callers can trust the
    number as the real audience size contribution.
    """
    added, skipped = 0, 0
    touched: set[str] = set()
    index = {s["email"]: i for i, s in enumerate(state["subscribers"])}
    for row in rows:
        email = (row.get("email") or "").strip()
        if not email or not _valid_email(email):
            skipped += 1
            continue
        raw = dict(row)
        raw["email"] = email
        row_tags = [t.strip() for t in (row.get("tags") or "").split("|") if t.strip()] if isinstance(row.get("tags"), str) else list(row.get("tags") or [])
        if tags:
            row_tags = list(dict.fromkeys(row_tags + tags))
        raw["tags"] = row_tags
        if email in index:
            state["subscribers"][index[email]] = raw
        else:
            index[email] = len(state["subscribers"])
            state["subscribers"].append(raw)
        if email not in touched:
            touched.add(email)
            added += 1
    return added, skipped


def cmd_import(args, state):
    path = Path(args.csv)
    if not path.exists():
        return emit("import", False, f"CSV 不存在：{path}")
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    added, skipped = _add_subscribers(state, rows)
    audit(state, "import", f"csv={path.name} added={added} skipped={skipped}")
    save(state)
    return emit("import", True, f"已导入 {added} 位订阅者（跳过 {skipped} 行空邮箱）。",
                imported=added, skipped=skipped, total=len(state["subscribers"]))


def cmd_upload_emails(args, state):
    """Paste emails directly (one per line / comma or semicolon separated).

    Lets a user in a fresh conversation 'upload' their list without first
    creating a CSV file -- agent passes the pasted text via --text or --file.
    """
    raw_text = ""
    if args.text:
        raw_text = args.text
    elif args.file:
        p = Path(args.file)
        if not p.exists():
            return emit("upload-emails", False, f"文件不存在：{p}")
        raw_text = p.read_text(encoding="utf-8-sig")
    else:
        return emit("upload-emails", False, "请提供 --text（粘贴的邮箱文本）或 --file（文本文件路径）。")
    import re
    emails = re.split(r"[\s,;，；]+", raw_text)
    rows = [{"email": e, "name": "", "status": "active", "tags": "|".join(args.tag or []),
             "last_engaged_at": "", "engagement_score": args.score} for e in emails if e.strip()]
    added, skipped = _add_subscribers(state, rows)
    audit(state, "upload-emails", f"pasted added={added} skipped={skipped} tags={args.tag}")
    save(state)
    return emit("upload-emails", True,
                f"已从粘贴内容导入 {added} 个邮箱（跳过 {skipped} 个无效/空值）。" +
                (f" 已打标签：{args.tag}" if args.tag else ""),
                imported=added, skipped=skipped, total=len(state["subscribers"]), tags=args.tag or [])


def cmd_setup_sender(args, state):
    """Authorize the sending domain: provider, domain and SPF/DKIM/DMARC status.

    In a drill nothing is really authenticated -- the user declares status, and
    the confirmation package's Authentication item reads from here.
    """
    auth = {"spf": args.spf, "dkim": args.dkim, "dmarc": args.dmarc}
    verified = all(auth.values())
    state["sender_auth"] = {
        "provider": args.sender,
        "domain": args.domain,
        "from_email": args.from_email or f"newsletter@{args.domain}",
        "auth": auth,
        "all_verified": verified,
        "note": "演练：仅记录用户声明，不做真实 DNS 校验；真实环境请在发件商处完成认证。",
        "set_at": datetime.now(timezone.utc).isoformat(),
    }
    # keep provider profile in sync if user gave quota/rate
    if args.quota:
        p = ProviderProfile(args.sender, args.quota, args.rate or 1000, True, False)
        state["provider"] = to_dict(p)
    audit(state, "setup-sender", f"provider={args.sender} domain={args.domain} verified={verified}")
    save(state)
    msg = (f"发件授权设置完成：{args.sender} / {args.domain} / 发件人 {state['sender_auth']['from_email']}。"
           + (" SPF/DKIM/DMARC 全部声明通过。" if verified else " ⚠ 认证未全部声明通过，确认包的 Authentication 项会不满足。"))
    return emit("setup-sender", verified, msg, sender_auth=state["sender_auth"])


def cmd_list_templates(args, state):
    tpls = state.get("templates", {})
    if not tpls:
        return emit("templates", True, "模板库为空。用 template 命令创建，或在演练里先建一个。", templates=[])
    items = [{"name": v["name"], "subject": v.get("subject", ""),
              "has_unsubscribe": v.get("has_unsubscribe", False)} for v in tpls.values()]
    return emit("templates", True, f"模板库共 {len(items)} 个。建草稿时用 --template <name> 选择。", templates=items)


def cmd_segment(args, state):
    if not state["subscribers"]:
        return emit("segment", False, "还没有订阅者——人数查不到就绝不估算，请先 import。", count=None)
    count, flt = _count_active(state, args.tag, args.within_days)
    key = args.name or (args.tag or "active")
    state["segments"][key] = {
        "name": key, "filter": flt, "count": count,
        "queried_at": datetime.now(timezone.utc).isoformat(),
        "source": "list_subscribers (simulated, real count from state)",
    }
    audit(state, "segment", f"{key}: {count} subscribers via {flt}")
    save(state)
    return emit("segment", True, f"分群「{key}」实时查询：{count} 人（来自名单实际条数，非估算）。",
                segment=state["segments"][key])


def cmd_template(args, state):
    body = args.body or ""
    has_unsub = args.with_unsubscribe or ("{{ UnsubscribeURL }}" in body)
    state["templates"][args.name] = {
        "name": args.name,
        "subject": args.subject,
        "preview_text": args.preview or "",
        "body": body,
        "has_unsubscribe": has_unsub,
    }
    audit(state, "template", f"created/updated template={args.name} unsubscribe={has_unsub}")
    save(state)
    if not has_unsub:
        return emit("template", True,
                    "模板已保存，但未检测到退订链接——确认包的 Unsubscribe 项会标为未满足，请补 {{ UnsubscribeURL }}。",
                    template=state["templates"][args.name])
    return emit("template", True, "模板已保存（含退订链接）。", template=state["templates"][args.name])


def cmd_draft(args, state):
    seg = state["segments"].get(args.segment)
    if not seg:
        return emit("draft", False,
                    f"分群「{args.segment}」不存在或尚未实时查询——人数必须来自查询结果，不能估算。请先 segment。")
    tpl = state["templates"].get(args.template)
    if not tpl:
        return emit("draft", False, f"模板「{args.template}」不存在，请先 template。")
    cid = state["next_campaign_id"]
    state["next_campaign_id"] += 1
    c = {
        "id": cid,
        "subject": args.subject or tpl["subject"],
        "preview_text": tpl.get("preview_text", ""),
        "status": "draft",
        "template": args.template,
        "audience_segment": args.segment,
        "to_send": seg["count"],
        "sent": 0,
        "send_at": None,
        "started_at": None,
        "confirmation": None,
        "approved": False,
        "seed_test_done": False,
        "seed_test_result": None,
        "history": [{"status": "draft", "at": datetime.now(timezone.utc).isoformat()}],
    }
    state["campaigns"][str(cid)] = c
    audit(state, "draft", f"campaign {cid} created as draft (to_send={c['to_send']})")
    save(state)
    return emit("draft", True,
                f"已创建草稿 #{cid}（draft），目标 {c['to_send']} 人。草稿不会被发送。",
                campaign=c)


def cmd_preview(args, state):
    c = _get_campaign(state, args.campaign)
    if not c:
        return emit("preview", False, f"活动 #{args.campaign} 不存在。")
    tpl = state["templates"].get(c["template"], {})
    preview = {
        "campaign_id": c["id"], "status": c["status"],
        "subject": c["subject"], "preview_text": c.get("preview_text", ""),
        "body": tpl.get("body", ""), "has_unsubscribe": tpl.get("has_unsubscribe", False),
        "note": "这是渲染预览（模拟）。真实环境用 preview_campaign 看逐条个性化结果。",
    }
    return emit("preview", True, "草稿预览如上。", preview=preview)


def cmd_seed_test(args, state):
    c = _get_campaign(state, args.campaign)
    if not c:
        return emit("seed-test", False, f"活动 #{args.campaign} 不存在。")
    c["seed_test_done"] = True
    c["seed_test_result"] = args.result
    audit(state, "seed_test", f"campaign {c['id']} seed result={args.result}")
    save(state)
    hint = "已进收件箱。" if args.result == "inbox" else "落入推广/垃圾箱——请查认证与内容后再决定是否继续。"
    return emit("seed-test", True, f"种子测试记录完成（{args.result}）。{hint}",
                result=args.result, campaign_id=c["id"])


def cmd_confirmation(args, state):
    """Build the six-item confirmation package from live state; never invent numbers."""
    c = _get_campaign(state, args.campaign)
    if not c:
        return emit("confirmation", False, f"活动 #{args.campaign} 不存在。")
    seg = state["segments"].get(c["audience_segment"], {})
    tpl = state["templates"].get(c["template"], {})
    provider = state["provider"]
    aud_count = seg.get("count")
    sender_auth = state.get("sender_auth")
    provider_name = (sender_auth or {}).get("provider") or (provider["name"] if provider else "未设定")
    # Authentication truth comes from the setup-sender declaration; --auth-verified
    # is kept as a backward-compatible shortcut. Never auto-true.
    auth_declared = (sender_auth.get("all_verified", False) if sender_auth else False) or bool(args.auth_verified)
    pkg = {
        "campaign_id": c["id"],
        "audience": {
            "segment": c["audience_segment"],
            "filter": seg.get("filter"),
            "count": aud_count,
            "count_source": seg.get("source", "query"),
            "ok": aud_count is not None,
        },
        "suppressions": {
            "excluded": ["unsubscribed", "blacklisted", "hard_bounce"],
            "ok": True,
            "note": "演练状态已按 status/tag 过滤；真实环境由 listmonk  suppression 处理。",
        },
        "subject_preheader": {
            "subject": c["subject"], "preheader": c.get("preview_text", ""), "ok": bool(c["subject"]),
        },
        "unsubscribe": {
            "inserted": bool(tpl.get("has_unsubscribe")), "ok": bool(tpl.get("has_unsubscribe")),
        },
        "authentication": {
            "provider": provider_name,
            "domain": (sender_auth or {}).get("domain"),
            "from_email": (sender_auth or {}).get("from_email"),
            "spf_dkim_dmarc_verified": auth_declared, "ok": auth_declared,
            "note": "演练里由你声明；真实环境需在发件商域名处完成认证。" if not auth_declared else "已由 setup-sender 声明通过（模拟）。",
        },
        "seed_test": {
            "done": c["seed_test_done"], "result": c["seed_test_result"],
            "ok": c["seed_test_done"] and c["seed_test_result"] == "inbox",
        },
    }
    pkg["all_satisfied"] = all(v["ok"] for v in pkg.values() if isinstance(v, dict))
    c["confirmation"] = pkg
    audit(state, "confirmation", f"campaign {c['id']} confirmation built all_satisfied={pkg['all_satisfied']}")
    save(state)
    if not pkg["all_satisfied"]:
        missing = [k for k, v in pkg.items() if isinstance(v, dict) and not v["ok"]]
        return emit("confirmation", False,
                    "确认包有未满足项，禁止发送：" + ", ".join(missing) + "。请补齐后重新生成。",
                    confirmation=pkg, missing=missing)
    return emit("confirmation", True,
                "六项确认包齐全。等用户明确批准（approve）后才可排期/发送。",
                confirmation=pkg)


def cmd_approve(args, state):
    c = _get_campaign(state, args.campaign)
    if not c:
        return emit("approve", False, f"活动 #{args.campaign} 不存在。")
    pkg = c.get("confirmation")
    if not pkg or not pkg.get("all_satisfied"):
        return emit("approve", False, "确认包不齐或未生成，不能批准。请先 confirmation 且六项全满足。")
    c["approved"] = True
    c["approved_by"] = args.by
    c["approved_at"] = datetime.now(timezone.utc).isoformat()
    audit(state, "approve", f"campaign {c['id']} approved by {args.by}")
    save(state)
    return emit("approve", True, f"已记录人工批准（by={args.by}）。现在可以排期/发送。",
                campaign_id=c["id"], approved=True)


def _gate(c) -> str | None:
    """Return a refusal reason if the send gate is not satisfied."""
    if c["status"] not in ("draft", "scheduled"):
        return f"状态 {c['status']} 不允许该发送操作。"
    if not c.get("approved"):
        return "未取得人工批准：驳回发送。请先生成六项确认包并由用户明确批准。"
    return None


def cmd_schedule(args, state):
    c = _get_campaign(state, args.campaign)
    if not c:
        return emit("schedule", False, f"活动 #{args.campaign} 不存在。")
    reason = _gate(c)
    if reason:
        return emit("schedule", False, reason)
    if c["status"] != "draft":
        return emit("schedule", False, f"状态 {c['status']} 不能排期，只有 draft 可排期。")
    # quota preflight, using the real ProviderProfile logic
    provider = state["provider"]
    if provider:
        p = ProviderProfile(provider["name"], provider["max_per_day"], provider["rate_per_min"],
                            provider.get("supports_batch", True), provider.get("bounce_webhook", False))
        plan = p.plan_quota(c["to_send"])
    else:
        plan = None
    when = _parse_dt(args.at) or (datetime.now(timezone.utc) + timedelta(hours=1))
    c["status"] = "scheduled"
    c["send_at"] = when.isoformat()
    c["history"].append({"status": "scheduled", "at": datetime.now(timezone.utc).isoformat(), "send_at": c["send_at"]})
    audit(state, "schedule", f"campaign {c['id']} scheduled at {c['send_at']}")
    save(state)
    over = plan and plan.get("over_quota")
    msg = f"已排期 #{c['id']} → {c['send_at']}（scheduled，到点前可退回 draft 完全撤销）。"
    if over:
        msg += " 注意：受众超过日配额，真实环境需分批/排队。"
    return emit("schedule", True, msg, campaign=c, quota_plan=plan)


def cmd_status(args, state):
    c = _get_campaign(state, args.campaign)
    if not c:
        return emit("status", False, f"活动 #{args.campaign} 不存在。")
    queued = max(0, c["to_send"] - c["sent"])
    view = {
        "campaign_id": c["id"], "subject": c["subject"], "status": c["status"],
        "to_send": c["to_send"], "sent": c["sent"],
        "queued_approx": queued,
        "queued_note": "queued ≈ to_send − sent，为近似值；listmonk API 不暴露精确队列长度。",
        "send_at": c.get("send_at"), "started_at": c.get("started_at"),
        "approved": c.get("approved", False),
    }
    return emit("status", True, f"活动 #{c['id']} 状态={c['status']}，已提交 {c['sent']}/{c['to_send']}，待发约 {queued}。",
                status=view)


def cmd_advance(args, state):
    """Simulated sending progress. scheduled->running->finished; enforces gate."""
    c = _get_campaign(state, args.campaign)
    if not c:
        return emit("advance", False, f"活动 #{args.campaign} 不存在。")
    reason = _gate(c)
    if reason and c["status"] == "draft":
        return emit("advance", False, reason)
    if c["status"] not in ("scheduled", "running", "paused"):
        return emit("advance", False, f"状态 {c['status']} 不能推进发送。")
    if c["status"] == "scheduled":
        c["status"] = "running"
        c["started_at"] = datetime.now(timezone.utc).isoformat()
        c["history"].append({"status": "running", "at": c["started_at"]})
    c["sent"] = min(c["to_send"], c["sent"] + max(0, args.delta))
    if c["sent"] >= c["to_send"]:
        c["status"] = "finished"
        c["history"].append({"status": "finished", "at": datetime.now(timezone.utc).isoformat()})
    audit(state, "advance", f"campaign {c['id']} +{args.delta} -> {c['status']} sent={c['sent']}")
    save(state)
    return emit("advance", True,
                f"模拟发送推进：{c['sent']}/{c['to_send']}，状态={c['status']}。（模拟，未真实发信）",
                campaign=c)


def _transition(state, c, target: str) -> str | None:
    cur = c["status"]
    if target not in TRANSITIONS.get(cur, set()):
        return f"非法状态迁移 {cur}→{target}（服务端会返回 400）。允许：{sorted(TRANSITIONS.get(cur, set()))}"
    c["status"] = target
    c["history"].append({"status": target, "at": datetime.now(timezone.utc).isoformat()})
    return None


def cmd_pause(args, state):
    c = _get_campaign(state, args.campaign)
    if not c:
        return emit("pause", False, f"活动 #{args.campaign} 不存在。")
    err = _transition(state, c, "paused")
    if err:
        return emit("pause", False, err)
    audit(state, "pause", f"campaign {c['id']} paused")
    save(state)
    return emit("pause", True, f"已暂停 #{c['id']}（running→paused），可 resume 恢复。已提交的邮件收不回。",
                campaign=c)


def cmd_resume(args, state):
    c = _get_campaign(state, args.campaign)
    if not c:
        return emit("resume", False, f"活动 #{args.campaign} 不存在。")
    err = _transition(state, c, "running")
    if err:
        return emit("resume", False, err)
    audit(state, "resume", f"campaign {c['id']} resumed")
    save(state)
    return emit("resume", True, f"已恢复 #{c['id']}（paused→running）。", campaign=c)


def cmd_cancel(args, state):
    """Two flavors: scheduled->draft (full undo) vs running/paused->cancelled (stop)."""
    c = _get_campaign(state, args.campaign)
    if not c:
        return emit("cancel", False, f"活动 #{args.campaign} 不存在。")
    cur = c["status"]
    if cur == "scheduled":
        err = _transition(state, c, "draft")
        # Full undo invalidates the earlier approval: audience/content may have
        # changed, so re-scheduling requires a fresh confirmation + approval.
        c["approved"] = False
        c.pop("approved_by", None)
        c.pop("approved_at", None)
        c["confirmation"] = None
        flavor = "完全撤销：退回 draft，一封未发；原批准已失效，重排需重新确认+批准。"
    elif cur in ("running", "paused"):
        err = _transition(state, c, "cancelled")
        flavor = "叫停后续；已提交给发信通道的邮件收不回。"
    elif cur == "draft":
        return emit("cancel", True, "活动仍是 draft，本就未发送，无需撤销。", campaign=c)
    else:
        return emit("cancel", False, f"状态 {cur} 不能撤销。")
    if err:
        return emit("cancel", False, err)
    c["sent"] = 0 if c["status"] == "draft" else c["sent"]
    audit(state, "cancel", f"campaign {c['id']} cancelled from {cur}")
    save(state)
    return emit("cancel", True, f"已撤销 #{c['id']}：{flavor}", campaign=c)


def cmd_collect(args, state):
    """Create a stats snapshot from preset or explicit numbers, then feed real analyze module."""
    c = _get_campaign(state, args.campaign)
    if not c:
        return emit("collect", False, f"活动 #{args.campaign} 不存在。")
    presets = {
        "good":   {"views": 0.28, "clicks": 0.05, "bounces": 0.006, "complaints": 0.0002, "unsubscribes": 0.001},
        "bounce": {"views": 0.15, "clicks": 0.02, "bounces": 0.035, "complaints": 0.002, "unsubscribes": 0.004},
    }
    sent = c["sent"] if c["sent"] > 0 else (args.sent or c["to_send"])
    if args.preset:
        rates = presets.get(args.preset, presets["good"])
        views = int(sent * rates["views"]); clicks = int(sent * rates["clicks"])
        bounces = int(sent * rates["bounces"]); complaints = int(sent * rates["complaints"])
        unsubs = int(sent * rates["unsubscribes"])
        # A small drill audience would round every rate to 0, hiding the very
        # anomaly the "bounce" preset is meant to demonstrate. Guarantee at
        # least one bounce/complaint so the diagnosis path is exercised.
        if args.preset == "bounce" and sent > 0:
            bounces = max(1, bounces)
            complaints = max(1, complaints)
    else:
        views = args.views or 0; clicks = args.clicks or 0
        bounces = args.bounces or 0; complaints = args.complaints or 0
        unsubs = args.unsubscribes or 0
    snap = StatsSnapshot(
        campaign_id=c["id"], sent=sent, delivered=sent - bounces,
        views=views, clicks=clicks, bounces=bounces,
        complaints=complaints, unsubscribes=unsubs,
        captured_at=datetime.now(timezone.utc),
    )
    state["snapshots"].append(to_dict(snap))
    audit(state, "collect", f"campaign {c['id']} stats snapshot saved (sent={sent})")
    save(state)
    return emit("collect", True, f"已采集活动 #{c['id']} 数据并入库（模拟）。现在可以 analyze。",
                snapshot=to_dict(snap))


def cmd_analyze(args, state):
    """Run the REAL analyze module on simulated snapshots."""
    if not state["snapshots"]:
        return emit("analyze", False, "还没有采集数据，请先 collect。")
    history = []
    for raw in state["snapshots"]:
        history.append(StatsSnapshot(
            campaign_id=raw["campaign_id"], sent=raw.get("sent", 0), delivered=raw.get("delivered", 0),
            views=raw.get("views", 0), clicks=raw.get("clicks", 0), bounces=raw.get("bounces", 0),
            complaints=raw.get("complaints", 0), unsubscribes=raw.get("unsubscribes", 0),
            captured_at=_parse_dt(raw.get("captured_at")),
        ))
    which = args.report
    if which == "all":
        report = {
            "overview": analyze_mod.overview(history),
            "trend": analyze_mod.trend(history),
            "compare": analyze_mod.compare(history),
            "diagnose": analyze_mod.diagnose(history, args.campaign),
            "best_send_time": analyze_mod.best_send_time(history),
        }
        blocks = [analyze_mod.render_text(report["overview"])]
        blocks += [analyze_mod.render_text(report[k])
                   for k in ("diagnose", "compare", "trend", "best_send_time")]
        text = "\n\n".join(b for b in blocks if b)
    else:
        fn = {"overview": analyze_mod.overview, "trend": analyze_mod.trend,
              "compare": analyze_mod.compare, "diagnose": analyze_mod.diagnose,
              "best_time": analyze_mod.best_send_time}[which]
        report = fn(history, args.campaign) if which == "diagnose" else fn(history)
        text = analyze_mod.render_text(report)
    audit(state, "analyze", f"report={which}")
    save(state)
    return emit("analyze", True, "分析报告已生成（复用真实分析模块）。", report=report, text=text)


def cmd_state(args, state):
    brief = {
        "mode": state.get("mode"),
        "provider": state.get("provider"),
        "subscribers": len(state.get("subscribers", [])),
        "segments": state.get("segments", {}),
        "templates": list(state.get("templates", {}).keys()),
        "campaigns": {k: {"status": v["status"], "subject": v["subject"], "to_send": v["to_send"],
                          "sent": v["sent"], "approved": v.get("approved")}
                      for k, v in state.get("campaigns", {}).items()},
        "snapshots": len(state.get("snapshots", [])),
        "actions": len(state.get("actions", [])),
    }
    return emit("state", True, "当前演练状态如下。", state=brief)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser():
    ap = argparse.ArgumentParser(description="Offline email-marketing simulation backend")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("reset", help="清空演练状态")

    p = sub.add_parser("init", help="初始化发件商 profile")
    p.add_argument("--sender", default="ses")
    p.add_argument("--quota", type=int, default=45000)
    p.add_argument("--rate", type=int, default=1000)
    p.add_argument("--no-batch", action="store_true")
    p.add_argument("--bounce-webhook", action="store_true")

    p = sub.add_parser("import", help="从标准字段 CSV 导入订阅者")
    p.add_argument("--csv", required=True)

    p = sub.add_parser("upload-emails", help="直接粘贴邮箱文本导入（无需 CSV 文件）")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--text", help="粘贴的邮箱文本（换行/逗号/分号分隔）")
    src.add_argument("--file", help="含邮箱的文本文件路径")
    p.add_argument("--tag", action="append", help="给导入的邮箱打标签，可多次")
    p.add_argument("--score", type=float, default=0.5)

    p = sub.add_parser("setup-sender", help="授权发件设置（发件商/域名/SPF·DKIM·DMARC 声明）")
    p.add_argument("--sender", default="ses")
    p.add_argument("--domain", required=True)
    p.add_argument("--from-email")
    p.add_argument("--quota", type=int)
    p.add_argument("--rate", type=int)
    p.add_argument("--spf", action="store_true")
    p.add_argument("--dkim", action="store_true")
    p.add_argument("--dmarc", action="store_true")

    sub.add_parser("templates", help="列出可选模板库")

    p = sub.add_parser("segment", help="实时查询活跃分群人数")
    p.add_argument("--tag")
    p.add_argument("--within-days", type=int)
    p.add_argument("--name")

    p = sub.add_parser("template", help="创建模板")
    p.add_argument("--name", required=True)
    p.add_argument("--subject", default="")
    p.add_argument("--preview", default="")
    p.add_argument("--body", default="")
    p.add_argument("--with-unsubscribe", action="store_true")

    p = sub.add_parser("draft", help="创建草稿（不会发送）")
    p.add_argument("--subject")
    p.add_argument("--template", required=True)
    p.add_argument("--segment", required=True)

    p = sub.add_parser("preview", help="预览草稿")
    p.add_argument("--campaign", type=int, required=True)

    p = sub.add_parser("seed-test", help="记录种子测试结果")
    p.add_argument("--campaign", type=int, required=True)
    p.add_argument("--result", choices=["inbox", "spam"], default="inbox")

    p = sub.add_parser("confirmation", help="生成六项确认包")
    p.add_argument("--campaign", type=int, required=True)
    p.add_argument("--auth-verified", action="store_true", help="声明域名 SPF/DKIM/DMARC 已验证（演练）")

    p = sub.add_parser("approve", help="记录人工批准")
    p.add_argument("--campaign", type=int, required=True)
    p.add_argument("--by", default="user")

    p = sub.add_parser("schedule", help="排期（需已批准）")
    p.add_argument("--campaign", type=int, required=True)
    p.add_argument("--at")

    p = sub.add_parser("status", help="查看状态与进度")
    p.add_argument("--campaign", type=int, required=True)

    p = sub.add_parser("advance", help="模拟推进发送")
    p.add_argument("--campaign", type=int, required=True)
    p.add_argument("--delta", type=int, default=10)

    for name, help_text in (("pause", "暂停"), ("resume", "恢复"), ("cancel", "撤销")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--campaign", type=int, required=True)

    p = sub.add_parser("collect", help="采集统计快照")
    p.add_argument("--campaign", type=int, required=True)
    p.add_argument("--preset", choices=["good", "bounce"])
    p.add_argument("--sent", type=int)
    p.add_argument("--views", type=int); p.add_argument("--clicks", type=int)
    p.add_argument("--bounces", type=int); p.add_argument("--complaints", type=int)
    p.add_argument("--unsubscribes", type=int)

    p = sub.add_parser("analyze", help="出分析报告（复用真实模块）")
    p.add_argument("--report", default="all",
                   choices=["overview", "trend", "compare", "diagnose", "best_time", "all"])
    p.add_argument("--campaign", type=int)

    sub.add_parser("state", help="查看演练全局状态")
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    state = load()
    handlers = {
        "reset": cmd_reset, "init": cmd_init, "import": cmd_import,
        "upload-emails": cmd_upload_emails, "setup-sender": cmd_setup_sender,
        "templates": cmd_list_templates, "segment": cmd_segment,
        "template": cmd_template, "draft": cmd_draft, "preview": cmd_preview,
        "seed-test": cmd_seed_test, "confirmation": cmd_confirmation, "approve": cmd_approve,
        "schedule": cmd_schedule, "status": cmd_status, "advance": cmd_advance,
        "pause": cmd_pause, "resume": cmd_resume, "cancel": cmd_cancel,
        "collect": cmd_collect, "analyze": cmd_analyze, "state": cmd_state,
    }
    return handlers[args.cmd](args, state)


if __name__ == "__main__":
    sys.exit(main())
