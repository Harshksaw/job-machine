"""Harsh's writing rules, enforced on generated text instead of requested in prompts.

AGENTS.md bans em dashes and hyphenated compound words in anything he sends. The
model ignores the instruction often enough (the Socure kit on 2026-11-05 shipped
"human-in-the-loop" and "fault-tolerant") that it is applied here, on output.

Two steps, because they run at different points:

- `strip_dashes` is safe before validation. It only swaps punctuation, so every
  fact token the traceability check reads is unchanged.
- `unhyphenate` runs after validation. It rewrites tokens ("multi-tenant" becomes
  "multitenant"), and the validator matches bank terms like "multi-tenant" whole.

Chunks that are identifiers rather than prose are left alone: anything with a
digit (H-1B, GPT-4, claude-haiku-4-5), a slash, an @, or a domain dot.
"""
import re

# Prefixes that read as one word once the hyphen goes ("cofounder", "nontrivial").
# Everything else becomes two words ("full stack", "human in the loop").
_JOINED_PREFIXES = {"co", "re", "pre", "non", "multi", "sub", "semi", "anti"}

_EN_DASH_RANGE = re.compile(r"(\d)\s*–\s*(\d)")
_DASH = re.compile(r"\s*(?:—|–|--)\s*")
_COMPOUND = re.compile(r"\b[A-Za-z]+(?:-[A-Za-z]+)+\b")
_IDENTIFIER = re.compile(r"\d|/|@|\.[A-Za-z]")


def strip_dashes(text: str) -> str:
    text = _EN_DASH_RANGE.sub(r"\1 to \2", text)
    return _DASH.sub(", ", text)


def _unhyphenate_word(match: re.Match) -> str:
    parts = match.group(0).split("-")
    out = parts[0]
    for part in parts[1:]:
        joiner = "" if out.lower() in _JOINED_PREFIXES else " "
        out += joiner + part
    return out


def unhyphenate(text: str) -> str:
    chunks = re.split(r"(\s+)", text)
    return "".join(
        chunk if _IDENTIFIER.search(chunk) else _COMPOUND.sub(_unhyphenate_word, chunk)
        for chunk in chunks
    )


def apply_house_style(text: str) -> str:
    return unhyphenate(strip_dashes(text))


# Harsh, 2026-11-09: answers must read like an engineer wrote them himself. These are
# the phrases recruiters spot as model output; a hit sends the draft back for a retry.
AI_TELLS = (
    "i am excited", "i'm excited", "excited to", "thrilled", "passionate", "delve",
    "leverag", "showcas", "robust", "seamless", "cutting edge", "cutting-edge",
    "spearhead", "in today's", "fast paced", "fast-paced", "tapestry", "testament to",
    "aligns perfectly", "align perfectly", "unique blend", "synergy", "game changer",
    "game-changer", "world class", "world-class", "eager to contribute",
    "meaningful impact", "i would love the opportunity", "honed", "invaluable",
    "not only", "i am confident that", "i'm confident that", "look no further",
)

# Three or more capitalised or dotted names in one comma list ("React, Node.js,
# PostgreSQL, Redis and AWS") reads as a keyword dump, not an answer.
_NAME = r"[A-Z][\w.+#]*"
_STACK_LIST = re.compile(
    rf"\b{_NAME}(?:,\s+{_NAME})+,?\s+(?:and|or)\s+{_NAME}"  # A, B and C / A, B, and C
    rf"|\b(?:{_NAME},\s+){{2,}}{_NAME}"  # A, B, C
)


# High-precision STRONG patterns ported from avoiding-ai-writing-tells/scripts/check.py.
_AI_TELL_RULES: tuple[tuple[str, re.Pattern, str], ...] = (
    (
        "negative parallelism",
        re.compile(r"\bnot\s+(?:only|just|merely|simply)\b.{0,90}?\bbut\b", re.I),
        "say the second half only",
    ),
    (
        "negative parallelism",
        re.compile(r"\b(?:isn|wasn|aren)['’]t\s+(?:just|only|merely|simply)\b", re.I),
        "say the second half only",
    ),
    (
        "copula inflation",
        re.compile(r"\b(?:serves?|served|stands?|stood)\s+as\s+(?:a|an|the)\b", re.I),
        'write "is"',
    ),
    (
        "copula inflation",
        re.compile(r"\bboasts?\b|\bboasting\b", re.I),
        'write "has"',
    ),
    (
        "hype tail",
        re.compile(r",\s+(?:highlighting|underscoring|showcasing|cementing|solidifying|symbolizing|illustrating|reinforcing)\b", re.I),
        "cut the tail or state a plain fact",
    ),
    (
        "inflated significance",
        re.compile(r"\bplays?\s+an?\s+(?:vital|crucial|pivotal|key|significant|important|essential|critical)\s+role\b", re.I),
        "say what it does with a concrete example",
    ),
    (
        "inflated significance",
        re.compile(r"\bbroader\s+(?:trends?|landscape|context|ecosystem|implications)\b|\bpav(?:es|ing|ed)\s+the\s+way\b|\bshap(?:es|ing|ed)\s+the\s+future\b|\bsetting\s+the\s+stage\s+for\b", re.I),
        "tie it to one specific fact or cut",
    ),
    (
        "summary chatter",
        re.compile(r"(?:^|[.!?]\s+)(?:in\s+(?:conclusion|summary)|to\s+(?:sum\s+up|summari[sz]e|conclude)|all\s+in\s+all)\b", re.I),
        "stop when the point is made",
    ),
    (
        "chatbot disclaimer",
        re.compile(r"\bit(?:['’]s|\s+is)\s+(?:important|worth|crucial|essential|vital)\s+to\s+(?:note|remember|mention|understand|recognize|emphasize)\b|\bhere(?:['’]s|\s+is|\s+are)\s+(?:a|an|the|your|some)\s+[^.:\n]{0,50}(?:draft|version|summary|rewrite|revised)\b", re.I),
        "state the point without preamble",
    ),
    (
        "unresolved placeholder",
        re.compile(r"\[(?:your|company|hiring|recipient|insert|date|name|role|position|job)[^\]]{0,30}\]|\blorem\s+ipsum\b", re.I),
        "fill it in or delete it",
    ),
)


def ai_tell_errors(text: str, label: str) -> list[str]:
    """Check text for high-precision AI writing patterns from the avoiding-ai-writing-tells skill."""
    errors: list[str] = []
    seen: set[str] = set()
    content = text or ""
    for category, pattern, hint in _AI_TELL_RULES:
        match = pattern.search(content)
        if not match:
            continue
        snippet = " ".join(match.group(0).split())[:60]
        msg = f"{label} has AI writing pattern ({category}: {snippet!r}); {hint}"
        if msg not in seen:
            seen.add(msg)
            errors.append(msg)
    return errors


def voice_errors(text: str, label: str) -> list[str]:
    lowered = text.lower()
    errors = [
        f"{label} uses AI sounding phrase {tell!r}; say it plainly"
        for tell in AI_TELLS
        if tell in lowered
    ]
    for err in ai_tell_errors(text, label):
        if err not in errors:
            errors.append(err)
    if _STACK_LIST.search(text):
        errors.append(
            f"{label} lists a tech stack; name at most two tools and lead with what changed for users"
        )
    return errors
