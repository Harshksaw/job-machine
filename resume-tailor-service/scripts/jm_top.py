#!/usr/bin/env python3
"""Live ANSI terminal Mission Control monitor for Job Machine (zero extra dependencies).

    python3 scripts/jm_top.py               # live refresh every 3 seconds
    python3 scripts/jm_top.py --every 5     # custom refresh interval
    python3 scripts/jm_top.py --once        # print one frame and exit
    python3 scripts/jm_top.py --json        # print raw monitor JSON and exit
    python3 scripts/jm_top.py --url http://127.0.0.1:8420
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

_EXPORT_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)\s*$")


def load_target(cli_url: str = "") -> tuple[str, str]:
    """Resolve API base URL and token from flags, env, or ~/.jm-remote."""
    env = dict(os.environ)
    rc = Path.home() / ".jm-remote"
    if (not cli_url and not env.get("JOB_MACHINE_API")) or not env.get("JOB_MACHINE_API_TOKEN"):
        if rc.is_file():
            try:
                for line in rc.read_text(encoding="utf-8").splitlines():
                    stripped = line.strip()
                    if not stripped or stripped.startswith("#"):
                        continue
                    match = _EXPORT_RE.match(stripped)
                    if not match:
                        continue
                    key, val = match.group(1), match.group(2).strip()
                    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                        val = val[1:-1]
                    env.setdefault(key, val)
            except OSError:
                pass
    base = (cli_url or env.get("JOB_MACHINE_API") or "http://127.0.0.1:8420").strip().rstrip("/")
    token = (env.get("JOB_MACHINE_API_TOKEN") or "").strip()
    return base, token


def fetch_monitor(base: str, token: str, timeout: float = 10.0) -> dict:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{base}/api/pipeline/monitor", headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fmt_age(seconds: int | float | None) -> str:
    if seconds is None:
        return "never"
    sec = max(0, int(seconds))
    if sec < 60:
        return f"{sec}s"
    if sec < 3600:
        return f"{sec // 60}m"
    if sec < 86400:
        return f"{sec // 3600}h{(sec % 3600) // 60:02d}m"
    return f"{sec // 86400}d"


def bar(pct: float, width: int = 14) -> str:
    clamped = max(0.0, min(100.0, float(pct)))
    filled = int(round((clamped / 100.0) * width))
    return "#" * filled + "-" * (width - filled)


def _c(text: str, code: str, color: bool) -> str:
    return f"\033[{code}m{text}\033[0m" if color else text


def _fit(text: str, width: int) -> str:
    if width <= 4:
        return text[:width]
    return text if len(text) <= width else text[: width - 3] + "..."


def render_snapshot(data: dict, *, target: str = "", width: int | None = None, color: bool = True) -> str:
    """Render one terminal frame from a /api/pipeline/monitor JSON dict."""
    cols = max(60, min(width or shutil.get_terminal_size((100, 30)).columns, 140))
    rule = "-" * cols

    bold = lambda s: _c(s, "1", color)
    dim = lambda s: _c(s, "2", color)
    green = lambda s: _c(s, "32", color)
    yellow = lambda s: _c(s, "33", color)
    red = lambda s: _c(s, "31", color)
    cyan = lambda s: _c(s, "36", color)

    pool = data.get("worker_pool") or {}
    live = data.get("live") or {}
    watcher = data.get("watcher") or {}
    pacing = watcher.get("pacing") or {}
    email = data.get("email") or {}
    e_pacing = email.get("pacing") or {}
    e_drafts = email.get("drafts") or {}
    mail_sync = email.get("mail_sync") or {}
    mac = data.get("mac") or {}
    tasks = data.get("tasks") or []
    alerts = data.get("alerts") or []
    ac = data.get("alert_counts") or {}
    q_by = live.get("queued_by_pipeline") or {}
    quotas = watcher.get("quotas") or {}
    plans = watcher.get("plan_limits") or {}

    lines: list[str] = []
    at_short = str(data.get("at") or "")[:19].replace("T", " ")
    badge_txt = f"CRIT:{ac.get('critical', 0)} WARN:{ac.get('warn', 0)} INFO:{ac.get('info', 0)}"
    badge = red(badge_txt) if ac.get("critical") else (yellow(badge_txt) if ac.get("warn") else green(badge_txt))
    lines.append(f"{bold(cyan('JOB MACHINE MONITOR'))}  {dim(target)}  {dim(at_short + ' UTC')}  {badge}")
    lines.append(rule)

    # Vitals row
    w_str = f"{pool.get('workers', 0)}/{pool.get('max_workers', 0)}"
    if not pool.get("running"):
        w_str += " (off)"
    p_rec = pacing.get("recommended", 0)
    p_str = f"pace {p_rec}/{pacing.get('configured', 0)} ({pacing.get('reason') or 'ok'})"
    q_str = (
        f"queue {live.get('queued_total', 0)} "
        f"[task:{q_by.get('task', 0)} pkt:{q_by.get('packet', 0)} out:{q_by.get('outreach', 0)}]"
    )
    lines.append(_fit(f"Workers {w_str}  |  {p_str}  |  {q_str}", cols))

    wait_s = int(e_pacing.get("wait_seconds") or 0)
    e_wait = f"wait {fmt_age(wait_s)}" if wait_s > 0 else "ready"
    e_str = (
        f"Email {e_pacing.get('sent_today', 0)}/{e_pacing.get('daily_cap', 0)} ({e_wait}) "
        f"drafts:{e_drafts.get('draft', 0)}  |  mail_sync interviews:{mail_sync.get('interviews', 0)} "
        f"waiting:{mail_sync.get('waiting_on_harsh', 0)}"
    )
    lines.append(_fit(e_str, cols))

    if mac.get("seen"):
        li_state = mac.get("linkedin_breaker") or "unknown"
        li_colored = red(li_state) if li_state == "stopped" else green(li_state)
        cpu_txt = f"{mac['cpu_pct']:.0f}%" if mac.get("cpu_pct") is not None else "n/a"
        load_txt = f"{mac['load_1m']:.2f}" if mac.get("load_1m") is not None else "n/a"
        stale_tag = yellow(" STALE") if mac.get("stale") else green(" LIVE")
        mac_str = (
            f"Mac {mac.get('host') or 'mac'}{stale_tag} ({fmt_age(mac.get('age_seconds'))} ago)  "
            f"CPU {cpu_txt} load {load_txt} paused:{mac.get('cpu_guard_paused', 0)}  LI:{li_colored}"
        )
    else:
        mac_str = f"Mac heartbeat: {dim('not seen yet')}"
    lines.append(mac_str)

    # Active running steps
    lines.append("")
    running = live.get("running") or []
    lines.append(bold(f"ACTIVE STEPS ({len(running)})"))
    if not running:
        lines.append(dim("  idle"))
    else:
        for row in running[:8]:
            elapsed = fmt_age(row.get("elapsed_seconds"))
            adapter = str(row.get("adapter") or "-")[:16]
            step = f"{row.get('pipeline', '')}.{row.get('step', '')}"
            target_label = f"{row.get('company') or ''} {row.get('role') or ''}".strip()
            lines.append(_fit(f"  {elapsed:>6}  {adapter:<16}  {step:<22}  {target_label}", cols))

    # Scheduled tasks
    lines.append("")
    lines.append(bold("SCHEDULED TASKS"))
    if not tasks:
        lines.append(dim("  none configured"))
    else:
        for t in tasks:
            name = str(t.get("name") or "")[:16]
            sched = f"every {t['every_minutes']}m" if t.get("enabled") and t.get("every_minutes") else "disabled"
            st = str(t.get("last_status") or "never")
            st_fmt = green(f"{st:<10}") if st == "completed" else (red(f"{st:<10}") if st == "failed" else dim(f"{st:<10}"))
            age = fmt_age(t.get("age_seconds"))
            err = f"  {red(str(t.get('last_error'))[:40])}" if t.get("last_error") else ""
            lines.append(f"  {name:<16}  {sched:<11}  {st_fmt}  {age:>6} ago{err}")

    # Quotas and plan headroom
    lines.append("")
    lines.append(bold("QUOTAS & PLAN HEADROOM"))
    shown_q = 0
    for family, info in plans.items():
        if not info:
            continue
        rem = float(info.get("remaining_pct") or 0)
        tag = green("harvest") if info.get("harvest_boost") else "ok"
        lines.append(f"  plan:{family:<12}  [{bar(rem)}] {rem:5.1f}% left  {tag}")
        shown_q += 1
    for key, q in sorted(quotas.items()):
        if not isinstance(q, dict):
            continue
        day_used = q.get("day_used", 0)
        cd = int(q.get("cooldown_seconds") or 0)
        if day_used == 0 and cd == 0 and not key.startswith("gemini:"):
            continue
        rem = float(q.get("headroom_pct") if q.get("headroom_pct") is not None else 100.0)
        g = bar(rem)
        cd_txt = f"  {red('cool ' + fmt_age(cd))}" if cd > 0 else ""
        lim = q.get("day_limit")
        lim_txt = f"{day_used}/{lim}" if lim else f"{day_used}"
        toks = int(q.get("day_tokens_in") or 0) + int(q.get("day_tokens_out") or 0)
        tok_txt = f" {toks // 1000}ktok" if toks >= 1000 else ""
        lines.append(_fit(f"  {key:<26} [{g}] {rem:5.1f}%  {lim_txt}{tok_txt}{cd_txt}", cols))
        shown_q += 1
        if shown_q >= 8:
            break
    if shown_q == 0:
        lines.append(dim("  no active quota usage reported"))

    # Alerts
    lines.append("")
    lines.append(bold(f"ALERTS ({len(alerts)})"))
    if not alerts:
        lines.append(green("  all clear"))
    else:
        for alert in alerts[:8]:
            sev = str(alert.get("severity") or "info")
            tag = red("[CRIT]") if sev == "critical" else (yellow("[WARN]") if sev == "warn" else cyan("[INFO]"))
            title = str(alert.get("title") or "")
            detail = str(alert.get("detail") or "")
            lines.append(_fit(f"  {tag} {title}: {detail}", cols))

    lines.append(rule)
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="", help="API base URL override")
    ap.add_argument("--every", type=float, default=3.0, help="seconds between refreshes (default 3)")
    ap.add_argument("--once", action="store_true", help="render once and exit")
    ap.add_argument("--json", action="store_true", help="print raw JSON and exit")
    ap.add_argument("--no-color", action="store_true", help="disable ANSI colors")
    args = ap.parse_args()

    base, token = load_target(args.url)
    use_color = not args.no_color and sys.stdout.isatty()

    if args.json:
        try:
            print(json.dumps(fetch_monitor(base, token), indent=2))
        except urllib.error.HTTPError as exc:
            hint = " (endpoint missing: deploy updated backend or pass --url http://127.0.0.1:8420)" if exc.code == 404 else ""
            sys.exit(f"HTTP {exc.code} from {base}{hint}")
        except Exception as exc:
            sys.exit(f"Failed to reach {base}: {exc}")
        return

    if args.once:
        try:
            snap = fetch_monitor(base, token)
            print(render_snapshot(snap, target=base, color=use_color))
        except urllib.error.HTTPError as exc:
            hint = " (endpoint missing: deploy updated backend or pass --url http://127.0.0.1:8420)" if exc.code == 404 else ""
            sys.exit(f"HTTP {exc.code} from {base}{hint}")
        except Exception as exc:
            sys.exit(f"Failed to reach {base}: {exc}")
        return

    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    sys.stdout.write("\033[?25l")
    sys.stdout.flush()
    try:
        while running:
            try:
                snap = fetch_monitor(base, token)
                frame = render_snapshot(snap, target=base, color=use_color)
            except urllib.error.HTTPError as exc:
                hint = "\nHint: deploy updated backend or pass --url http://127.0.0.1:8420" if exc.code == 404 else ""
                frame = f"JOB MACHINE MONITOR  {base}\nERROR: HTTP {exc.code}{hint}"
            except Exception as exc:
                frame = f"JOB MACHINE MONITOR  {base}\nERROR: {exc}"
            sys.stdout.write("\033[2J\033[H" + frame + "\nPress Ctrl-C to exit.\n")
            sys.stdout.flush()
            deadline = time.monotonic() + max(0.5, args.every)
            while running and time.monotonic() < deadline:
                time.sleep(0.1)
    finally:
        sys.stdout.write("\033[?25h")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
