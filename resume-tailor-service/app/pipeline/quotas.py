"""Zero-spend provider quota ledger for free-tier LLM and web/search APIs.

Tracks rolling 60-second (RPM), UTC daily (RPD), and UTC monthly credit windows plus
429/503 cooldowns in a local JSON file (`data/provider_quotas.json`). Defaults halt at
90% of free-tier limits so pipelines cascade to the next free or self-hosted fallback
before ever spending money or hitting hard provider blocks.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
STOP_RATIO = 0.90
WINDOW_SECONDS = 60.0

# Conservative free-tier ceilings (applied at STOP_RATIO unless overridden).
# None means unlimited (e.g. self-hosted Crawl4AI, SearXNG, local Ollama, free OpenCode).
# Per-model Gemini entries keep separate Google AI Studio quota pools independent.
DEFAULT_LIMITS: dict[str, dict[str, int | None]] = {
    "gemini": {"rpm": 10, "rpd": 800, "monthly": None},
    "gemini:gemini-3.5-flash-lite": {"rpm": 15, "rpd": 1000, "monthly": None},
    "gemini:gemini-3.5-flash": {"rpm": 10, "rpd": 250, "monthly": None},
    "gemini:gemma-3-27b-it": {"rpm": 30, "rpd": 14400, "monthly": None},
    "jina": {"rpm": 18, "rpd": None, "monthly": None},
    "crawl4ai": {"rpm": None, "rpd": None, "monthly": None},
    "searxng": {"rpm": None, "rpd": None, "monthly": None},
    "ollama": {"rpm": None, "rpd": None, "monthly": None},
    "opencode": {"rpm": None, "rpd": None, "monthly": None},
}

_SAFE_ENV = re.compile(r"[^A-Za-z0-9]+")


def bucket_for(family: str, model: str = "") -> str:
    """Return the quota bucket key for an adapter family and optional model name.

    Google AI Studio allocates separate RPM/RPD buckets per Gemini/Gemma model, so
    Gemini adapters are tracked under `gemini:<model>` while other families keep
    their family name.
    """
    fam = (family or "").strip().lower()
    if fam == "gemini" and (model or "").strip():
        clean = model.strip()
        for prefix in ("google:", "google-gla:"):
            if clean.startswith(prefix):
                clean = clean[len(prefix):]
                break
        if clean:
            return f"gemini:{clean}"
    return fam

_LOCK = threading.RLock()


def _path() -> Path:
    return DATA_DIR / "provider_quotas.json"


def _load() -> dict:
    path = _path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


def _limit_for(provider: str) -> dict[str, int | None] | None:
    is_gemini = provider == "gemini" or provider.startswith("gemini:")
    base = DEFAULT_LIMITS.get(provider)
    if base is None and provider.startswith("gemini:"):
        base = DEFAULT_LIMITS.get("gemini")
    if base is None:
        return None
    out = dict(base)
    if is_gemini:
        from app.pipeline import config
        mult = max(1, len(config.env_keys("GEMINI_API_KEY")))
        if mult > 1:
            for k in ("rpm", "rpd"):
                if out.get(k) is not None:
                    out[k] = int(out[k]) * mult
    safe = _SAFE_ENV.sub("_", provider).strip("_").upper()
    for key in ("rpm", "rpd", "monthly"):
        env_key = f"JM_QUOTA_{safe}_{key.upper()}"
        raw = os.environ.get(env_key, "").strip()
        if not raw and provider.startswith("gemini:"):
            raw = os.environ.get(f"JM_QUOTA_GEMINI_{key.upper()}", "").strip()
        if raw:
            try:
                val = int(raw)
                out[key] = val if val > 0 else None
            except ValueError:
                pass
    return out


def _cap(limit: int | None) -> int | None:
    if limit is None:
        return None
    return max(1, int(limit * STOP_RATIO))


def _periods(now: float) -> tuple[str, str]:
    dt = datetime.fromtimestamp(now, tz=timezone.utc)
    return dt.strftime("%Y-%m-%d"), dt.strftime("%Y-%m")


def _entry(data: dict, provider: str, now: float) -> dict:
    day, month = _periods(now)
    rec = data.setdefault(provider, {})
    stamps = [float(ts) for ts in rec.get("minute", []) if now - float(ts) < WINDOW_SECONDS]
    rec["minute"] = stamps
    if rec.get("day") != day:
        rec["day"] = day
        rec["day_count"] = 0
        rec["day_tokens_in"] = 0
        rec["day_tokens_out"] = 0
    if rec.get("month") != month:
        rec["month"] = month
        rec["month_count"] = 0
    rec.setdefault("day_tokens_in", 0)
    rec.setdefault("day_tokens_out", 0)
    rec.setdefault("cooldown_until", 0.0)
    rec.setdefault("cooldown_reason", "")
    return rec


def _evaluate(provider: str, rec: dict, ts: float, cost: int = 1) -> tuple[bool, str]:
    until = float(rec.get("cooldown_until") or 0.0)
    if until > ts:
        left = int(until - ts)
        return False, f"{provider} cooling down ({left}s left: {rec.get('cooldown_reason') or 'rate limit'})"
    limits = _limit_for(provider)
    if not limits:
        return True, ""
    rpm_cap = _cap(limits.get("rpm"))
    if rpm_cap is not None and len(rec["minute"]) + 1 > rpm_cap:
        return False, f"{provider} RPM cap reached ({len(rec['minute'])}/{limits['rpm']})"
    rpd_cap = _cap(limits.get("rpd"))
    if rpd_cap is not None and int(rec["day_count"]) + cost > rpd_cap:
        return False, f"{provider} daily cap reached ({rec['day_count']}/{limits['rpd']})"
    month_cap = _cap(limits.get("monthly"))
    if month_cap is not None and int(rec["month_count"]) + cost > month_cap:
        return False, f"{provider} monthly cap reached ({rec['month_count']}/{limits['monthly']})"
    return True, ""


def can_use(provider: str, cost: int = 1, now: float | None = None) -> tuple[bool, str]:
    """(allowed, reason). Checks cooldown first, then 90% of RPM / RPD / monthly caps."""
    if not provider:
        return True, ""
    ts = time.time() if now is None else now
    with _LOCK:
        rec = _entry(_load(), provider, ts)
        return _evaluate(provider, rec, ts, cost=cost)


def _headroom_for(provider: str, rec: dict, ts: float) -> float:
    """Remaining fraction (0.0..1.0) against active stop-ratio caps; 1.0 if unlimited."""
    allowed, _ = _evaluate(provider, rec, ts)
    if not allowed:
        return 0.0
    limits = _limit_for(provider)
    if not limits:
        return 1.0
    fractions: list[float] = []
    rpm_cap = _cap(limits.get("rpm"))
    if rpm_cap is not None:
        fractions.append(max(0.0, (rpm_cap - len(rec["minute"])) / rpm_cap))
    rpd_cap = _cap(limits.get("rpd"))
    if rpd_cap is not None:
        fractions.append(max(0.0, (rpd_cap - int(rec["day_count"])) / rpd_cap))
    month_cap = _cap(limits.get("monthly"))
    if month_cap is not None:
        fractions.append(max(0.0, (month_cap - int(rec["month_count"])) / month_cap))
    return min(fractions) if fractions else 1.0


def headroom(provider: str, now: float | None = None) -> float:
    """Remaining usable quota fraction (0.0..1.0) before STOP_RATIO or cooldown."""
    if not provider:
        return 1.0
    ts = time.time() if now is None else now
    with _LOCK:
        rec = _entry(_load(), provider, ts)
        return _headroom_for(provider, rec, ts)


def record(
    provider: str,
    cost: int = 1,
    now: float | None = None,
    *,
    tokens_in: int = 0,
    tokens_out: int = 0,
) -> None:
    if not provider:
        return
    ts = time.time() if now is None else now
    with _LOCK:
        data = _load()
        rec = _entry(data, provider, ts)
        rec["minute"].append(ts)
        rec["day_count"] = int(rec["day_count"]) + cost
        rec["month_count"] = int(rec["month_count"]) + cost
        if tokens_in:
            rec["day_tokens_in"] = int(rec.get("day_tokens_in") or 0) + max(0, int(tokens_in))
        if tokens_out:
            rec["day_tokens_out"] = int(rec.get("day_tokens_out") or 0) + max(0, int(tokens_out))
        _save(data)


def mark_rate_limited(provider: str, seconds: int = 900, reason: str = "429", now: float | None = None) -> None:
    if not provider:
        return
    ts = time.time() if now is None else now
    with _LOCK:
        data = _load()
        rec = _entry(data, provider, ts)
        rec["cooldown_until"] = ts + max(1, seconds)
        rec["cooldown_reason"] = str(reason or "429")[:120]
        _save(data)


def snapshot(now: float | None = None) -> dict[str, dict]:
    """Current usage and caps per known provider, safe to expose on the dashboard API."""
    ts = time.time() if now is None else now
    with _LOCK:
        data = _load()
        out: dict[str, dict] = {}
        names = list(dict.fromkeys([*DEFAULT_LIMITS.keys(), *data.keys()]))
        for name in names:
            rec = _entry(data, name, ts)
            limits = _limit_for(name) or {"rpm": None, "rpd": None, "monthly": None}
            until = float(rec.get("cooldown_until") or 0.0)
            allowed, reason = _evaluate(name, rec, ts)
            hr = _headroom_for(name, rec, ts)
            out[name] = {
                "provider": name,
                "allowed": allowed,
                "reason": reason,
                "rpm_used": len(rec["minute"]),
                "rpm_limit": limits.get("rpm"),
                "day_used": int(rec["day_count"]),
                "day_limit": limits.get("rpd"),
                "day_tokens_in": int(rec.get("day_tokens_in") or 0),
                "day_tokens_out": int(rec.get("day_tokens_out") or 0),
                "month_used": int(rec["month_count"]),
                "month_limit": limits.get("monthly"),
                "headroom_pct": round(hr * 100.0, 1),
                "cooldown_seconds": max(0, int(until - ts)),
                "cooldown_reason": rec.get("cooldown_reason") if until > ts else "",
                "unlimited": all(limits.get(k) is None for k in ("rpm", "rpd", "monthly")),
            }
        return out
