#!/usr/bin/env python3
"""Lint text for the signs of AI writing catalogued in Wikipedia:Signs_of_AI_writing.

Usage:
  python3 check.py FILE [FILE ...]      scan files
  python3 check.py -                    read stdin
  python3 check.py --format markdown F  README or doc: Markdown allowed, plain-text tells skipped
  python3 check.py --json F             machine readable output
  python3 check.py --selftest           run the built-in samples

Exit status 1 when any "strong" finding exists (change with --fail-on weak|none), else 0.
A finding is a sign to look at, not proof: fix the generic or inflated claim behind it
(see SKILL.md), do not just swap the flagged word.
Docs that quote tells on purpose can wrap them in <!-- ai-tells: ignore-start --> and
<!-- ai-tells: ignore-end --> comments; lines between the markers are skipped.
"""
import argparse
import json
import re
import statistics
import sys

STRONG, WEAK = "strong", "weak"
RULES = []  # (category, severity, compiled regex, hint)


def rule(cat, sev, pattern, hint):
    RULES.append((cat, sev, re.compile(pattern, re.I), hint))


# --- content: inflated significance, vague claims ---
rule("significance", STRONG, r"\btestament\b|\btapestry\b", "state the plain fact instead")
rule("significance", STRONG, r"\bplays?\s+an?\s+(?:vital|crucial|pivotal|key|significant|important|essential|critical)\s+role\b", "say what it does, with a number or example")
rule("significance", STRONG, r"\b(?:underscor|highlight|emphasiz|reinforc)(?:e|es|ed|ing)\s+(?:the\s+)?(?:importance|significance|need|value)\b", "cut it; the fact already shows the importance")
rule("significance", STRONG, r"\b(?:lasting|enduring|indelible)\s+(?:impact|legacy|influence|mark)\b", "name the actual effect or cut")
rule("significance", STRONG, r"\bbroader\s+(?:trends?|landscape|context|conversation|movement|implications|ecosystem)\b", "tie it to one specific thing or cut")
rule("significance", STRONG, r"\bever[- ](?:evolving|changing)\b|\brapidly\s+evolving\b|\bfast[- ]paced\b|\bin\s+today['’]s\s+(?:digital|modern|competitive|fast)", "cut the scene-setting opener")
rule("significance", STRONG, r"\b(?:marks?|marking|marked)\s+an?\s+(?:significant|key|pivotal|major|new\s+chapter|turning\s+point|milestone)\b", "say what changed")
rule("significance", STRONG, r"\bsetting\s+the\s+stage\s+for\b|\bpav(?:es|ing|ed)\s+the\s+way\b|\bshap(?:es|ing|ed)\s+the\s+future\b|\bleaves?\s+a\s+lasting\b", "say what happened next")
rule("ing-tail", STRONG, r",\s+(?:highlighting|underscoring|showcasing|reflecting|contributing\s+to|fostering|emphasizing|cementing|solidifying|symbolizing|illustrating|demonstrating|signaling|reinforcing)\b", "cut the tail or turn it into a plain fact")
rule("ing-tail", WEAK, r",\s+(?:ensuring|enabling|allowing|positioning)\b", "check the tail adds a fact")
rule("copula", STRONG, r"\b(?:serves?|served|stands?|stood)\s+as\s+(?:a|an|the)\b", 'write "is"')
rule("copula", STRONG, r"\bboasts?\b|\bboasting\b", 'write "has"')
rule("copula", WEAK, r"\b(?:acts?|functions?)\s+as\s+(?:a|an|the)\b|\brepresents\s+an?\b", 'write "is"')
rule("vague-attribution", STRONG, r"\b(?:experts|critics|observers|analysts|scholars|commentators)\s+(?:say|argue|believe|note|suggest|consider|have\s+(?:noted|argued|suggested))\b", "name the source or cut")
rule("vague-attribution", STRONG, r"\bis\s+(?:widely|often|generally|commonly)\s+(?:believed|regarded|considered|seen|described|recognized|acknowledged)\b|\bindustry\s+(?:reports|observers|experts|insiders|leaders)\b", "name the source or cut")
rule("vague-connection", WEAK, r"\b(?:is|are|was|were)\s+(?:closely\s+|widely\s+|often\s+)?(?:associated|connected|linked)\s+(?:with|to)\b", "state the actual relationship")

# --- language: parallelisms, conclusions, chatter ---
rule("negative-parallelism", STRONG, r"\bnot\s+(?:only|just|merely|simply)\b.{0,90}?\bbut\b", "say the second half only")
rule("negative-parallelism", STRONG, r"\b(?:it|this|that)(?:['’]s|\s+is|\s+was)\s+not\s+(?:just\s+|only\s+)?[^.;:!?\n]{2,70}[.;,]\s+(?:it|this|that)(?:['’]s|\s+is|\s+was)\b", "say the second half only")
rule("negative-parallelism", STRONG, r"\b(?:isn|wasn|aren)['’]t\s+(?:just|only|merely|simply)\b", "say the second half only")
rule("negative-parallelism", STRONG, r"\bno\s+[\w-]+(?:\s+[\w-]+)?,\s+no\s+[\w-]+(?:\s+[\w-]+)?,?\s+(?:just|only)\b", "say the plain thing once")
rule("corrective-framing", WEAK, r"\bshould\s+(?:be\s+)?(?:treated|viewed|read|understood|seen)\s+as\b.{0,80}\brather\s+than\b|\bshould\s+not\s+be\s+confused\s+with\b|\bdoes\s+not\s+establish\b", "state the claim directly")
rule("summary-opener", STRONG, r"(?:^|[.!?]\s+)(?:in\s+(?:conclusion|summary)|to\s+(?:sum\s+up|summari[sz]e|conclude)|all\s+in\s+all)\b", "stop when the point is made")
rule("summary-opener", WEAK, r"(?:^|[.!?]\s+)(?:overall|ultimately|looking\s+(?:ahead|forward))\s*,", "stop when the point is made")
rule("challenges-formula", STRONG, r"\bdespite\s+(?:its|these|the|their)\s+[^.]{0,80}?,\s*(?:\w+\s+){0,4}(?:faces?|continues?\s+to\s+face)\s+(?:several\s+|some\s+|a\s+number\s+of\s+)?(?:challenges|obstacles|hurdles)\b", "drop the formula; name the one real problem")
rule("chatbot", STRONG, r"(?:^|[.!?]\s+)(?:certainly|sure|of\s+course|absolutely|great\s+question)[!,.]", "delete the chatter")
rule("chatbot", STRONG, r"\bI\s+hope\s+this\s+helps\b|\bas\s+an\s+AI\s+(?:language\s+model|assistant|model|chatbot)\b|\bknowledge\s+cutoff\b|\bas\s+of\s+my\s+(?:last\s+)?(?:knowledge|training)\b", "delete the chatter")
rule("chatbot", WEAK, r"\bI\s+hope\s+this\s+finds\s+you\s+well\b|\bI['’]d\s+be\s+happy\s+to\b|\blet\s+me\s+know\s+if\b|\bfeel\s+free\s+to\b", "ordinary in an email, filler in prose")
rule("chatbot", STRONG, r"\bhere(?:['’]s|\s+is|\s+are)\s+(?:a|an|the|your|some)\s+[^.:\n]{0,50}(?:draft|version|summary|breakdown|overview|rewrite|revised)\b", "deliver the text without the preamble")
rule("disclaimer", STRONG, r"\bit(?:['’]s|\s+is)\s+(?:important|worth|crucial|essential|vital)\s+to\s+(?:note|remember|mention|understand|recognize|emphasize)\b|\bit\s+should\s+be\s+noted\b|\bkeep\s+in\s+mind\s+that\b", "say the thing itself")
rule("source-hedge", STRONG, r"\bnot\s+publicly\s+(?:available|documented|known)\b|\blimited\s+(?:public\s+)?information\s+(?:is\s+)?available\b|\blittle\s+is\s+(?:publicly\s+)?known\b|\bmaintains?\s+a\s+(?:low|private)\s+profile\b|\bkeeps?\s+(?:his|her|their)\s+(?:personal\s+)?(?:life|details)\s+private\b", "say what you checked, or cut")
rule("promotional", STRONG, r"\b(?:nestled|bustling|breathtaking|stunning|must-see|renowned|esteemed|world-class|cutting-edge|state-of-the-art|game-chang(?:er|ing)|revolutionary|groundbreaking|unparalleled|second\s+to\s+none|hidden\s+gem|treasure\s+trove|top-notch|seamless(?:ly)?|unwavering|multifaceted)\b", "use a plain, checkable description")
rule("promotional", WEAK, r"\b(?:robust|dynamic|innovative|comprehensive|holistic|empower(?:s|ed|ing)?|elevat(?:e|es|ed|ing)|unlock(?:s|ed|ing)?|harness(?:es|ed|ing)?|realm|beacon|paradigm|synergy)\b", "use a plain, checkable description")
rule("application-cliche", STRONG, r"\bpassionate\s+about\b|\bI\s+am\s+(?:excited|thrilled|eager)\s+to\b|\bI(?:['’]d|\s+would)\s+love\s+to\b|\bjust\s+wanted\s+to\s+reach\s+out\b|\bI\s+am\s+writing\s+to\s+express\b|\bproven\s+track\s+record\b|\bwealth\s+of\s+experience\b|\bhit\s+the\s+ground\s+running\b|\bmake\s+a\s+(?:meaningful\s+)?(?:impact|difference)\b|\bresults-driven\b|\bdetail-oriented\b|\bteam\s+player\b|\bself-starter\b|\bideal\s+candidate\b", "replace with one concrete thing you did (not on the Wikipedia page; a standard application tell)")
rule("ai-vocabulary", STRONG, r"\b(?:delv(?:e|es|ed|ing)|pivotal|vibrant|intricate|intricacies|interplay|meticulous(?:ly)?|garner(?:s|ed|ing)?|bolster(?:s|ed|ing)?|underscor(?:e|es|ed|ing)|showcas(?:e|es|ed|ing))\b", "use the ordinary word")

# --- artifacts and placeholders ---
rule("artifact", STRONG, r"utm_source=(?:chatgpt\.com|openai|copilot\.com)|referrer=grok\.com|contentReference|oaicite", "strip the tool artifact")
rule("placeholder", STRONG, r"\[(?:your|company|hiring|recipient|insert|date|name|role|position|job)[^\]]{0,30}\]|INSERT_\w+|\b(?:19|20)\d\d-xx-xx\b|\blorem\s+ipsum\b", "fill it in or delete it")

# --- style ---
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿⭐✅❌]")
CURLY = re.compile("[“”‘’]")
SPACED_ENDASH = re.compile(r"\s–\s")
MD_BOLD = re.compile(r"\*\*[^*\n]+\*\*")
MD_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+\S")
MD_RULE = re.compile(r"^\s*[-*_]{3,}\s*$")
MD_FENCE = re.compile(r"```")
INLINE_HEADER_LIST = re.compile(r"^\s*[-*•]\s+\*\*[^*\n]+\*\*\s*[:：]")
TRANSITION = re.compile(r"(?:^|[.!?]\s+)(?:additionally|moreover|furthermore|consequently|notably|importantly|interestingly)\s*,", re.I)
TRIPLE = re.compile(r"\b[\w'’-]+,\s+[\w'’-]+,\s+(?:and|or)\s+[\w'’-]+\b", re.I)
WEAK_WORDS = re.compile(r"\b(?:enduring|fostering|foster|highlighting|emphasizing|enhance|crucial|key|landscape|valuable|leverage|dependable|prioritize|quietly|steady|universally|echoed|clearer|matters|practical|challenge|causal|empirical|correlate|align\s+with)\b", re.I)
SMALL = {"a", "an", "the", "of", "and", "or", "to", "in", "on", "for", "with", "at", "by", "from", "vs"}


def words(text):
    return re.findall(r"[\w'’-]+", text)


def sentences(text):
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\"'(])", re.sub(r"\s+", " ", text.strip()))
    return [p for p in parts if words(p)]


def scan(text, fmt="plain"):
    """Return (findings, word_count). A finding is a dict(line, severity, category, match, hint)."""
    out = []
    lines = text.splitlines()
    in_fence = False
    ignoring = False  # between "ai-tells: ignore-start" and "ai-tells: ignore-end" comments
    kept = []

    def add(n, sev, cat, match, hint):
        out.append({"line": n, "severity": sev, "category": cat, "match": match.strip()[:80], "hint": hint})

    for n, line in enumerate(lines, 1):
        if "ai-tells: ignore-start" in line:
            ignoring = True
            continue
        if "ai-tells: ignore-end" in line:
            ignoring = False
            continue
        if ignoring:
            continue
        if fmt == "markdown" and MD_FENCE.search(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        kept.append(line)
        for cat, sev, rx, hint in RULES:
            for m in rx.finditer(line):
                add(n, sev, cat, m.group(0), hint)
        if "—" in line:
            add(n, STRONG, "em-dash", "—", "use a period, comma, colon or parentheses")
        if SPACED_ENDASH.search(line):
            add(n, WEAK, "em-dash", " – ", "use a period, comma, colon or parentheses")
        if EMOJI.search(line):
            add(n, STRONG, "emoji", EMOJI.search(line).group(0), "remove the emoji")
        if CURLY.search(line):
            add(n, WEAK, "curly-quotes", CURLY.search(line).group(0), 'use straight quotes (" and \')')
        if fmt == "plain":
            for rx, cat, sev, hint in ((MD_BOLD, "markdown", STRONG, "plain text has no bold"),
                                       (MD_HEADING, "markdown", STRONG, "plain text has no headings"),
                                       (MD_FENCE, "markdown", STRONG, "plain text has no code fences"),
                                       (MD_RULE, "markdown", WEAK, "plain text has no dividers")):
                m = rx.search(line)
                if m:
                    add(n, sev, cat, m.group(0), hint)
        elif INLINE_HEADER_LIST.search(line):
            add(n, WEAK, "inline-header-list", line.strip()[:40], "write a sentence instead of a bolded label list")
        if fmt == "markdown" and MD_HEADING.search(line):
            heading = re.sub(r"^\s*#+\s*", "", line)
            ws = [w for w in heading.split() if w.lower().strip(",:") not in SMALL]
            if len(ws) >= 3 and sum(w[:1].isupper() for w in ws) / len(ws) >= 0.8:
                add(n, WEAK, "title-case-heading", heading[:50], "use sentence case")

    flat = "\n".join(kept)
    total_words = len(words(flat))
    transitions = TRANSITION.findall(flat)
    if len(transitions) >= 2:
        add(0, WEAK, "transitions", f"{len(transitions)} sentence-initial transitions", "most sentences need no connective")
    triples = TRIPLE.findall(flat)
    if len(triples) >= 3 or (len(triples) >= 2 and total_words and len(triples) / total_words >= 1 / 80):
        add(0, WEAK, "rule-of-three", f"{len(triples)} lists of three", "list the true number of things, not three")
    weak = WEAK_WORDS.findall(flat)
    if len(weak) >= max(3, total_words // 60):
        add(0, WEAK, "ai-vocabulary-cluster", ", ".join(sorted({w.lower() for w in weak}))[:80], "swap for the plain word where it was chosen to sound weighty")
    if fmt == "markdown" and total_words and len(MD_BOLD.findall(flat)) / total_words >= 4 / 150:
        add(0, WEAK, "bold-overuse", f"{len(MD_BOLD.findall(flat))} bold spans", "bold almost nothing")
    sents = sentences(flat)
    if len(sents) >= 6:
        lengths = [len(words(s)) for s in sents]
        inside = sum(8 <= n <= 20 for n in lengths) / len(lengths)
        if inside >= 0.85 and statistics.pstdev(lengths) < 4.5:
            add(0, WEAK, "uniform-rhythm", f"{len(lengths)} sentences, {min(lengths)}-{max(lengths)} words", "mix a very short sentence with a longer one that carries detail")
    return sorted(out, key=lambda f: (f["line"], f["severity"] != STRONG)), total_words


def report(name, findings, wc, as_json=False):
    strong = sum(f["severity"] == STRONG for f in findings)
    weak = len(findings) - strong
    if as_json:
        return {"file": name, "words": wc, "strong": strong, "weak": weak, "findings": findings}
    lines = [f"{name}: {wc} words"]
    for f in findings:
        where = f"L{f['line']}" if f["line"] else "all "
        lines.append(f"  {where:<5} {f['severity']:<6} {f['category']:<22} \"{f['match']}\"  -> {f['hint']}")
    verdict = "clean" if not findings else ("FAIL: strong tells" if strong else "weak tells only")
    lines.append(f"  {strong} strong, {weak} weak: {verdict}")
    return "\n".join(lines)


AI_SAMPLE = ("In today's fast-paced digital landscape, Maya stands as a testament to dedication, serving as a bridge between code and impact. "
             "She isn't just a developer; she's a catalyst for change, highlighting the importance of resilience. "
             "Her work on the API showcases a meticulous approach, underscoring her commitment to excellence. "
             "Additionally, her vibrant passion for logistics fosters innovation, ensuring seamless delivery. "
             "In conclusion, Maya's journey — marked by growth, curiosity, and perseverance — is a pivotal chapter in the ever-evolving world of software.")
HUMAN_SAMPLE = ("I built a shipment-tracking API in Go during my internship at a freight company. It handled about 40,000 requests a day. "
                "The slowest query dominated latency, so I put a Redis cache in front of it and p95 dropped from 900 ms to 210 ms. "
                "I read your post on late GPS pings. How do you order two pings that arrive out of sequence?")


def selftest():
    ai, _ = scan(AI_SAMPLE)
    human, _ = scan(HUMAN_SAMPLE)
    strong_ai = sum(f["severity"] == STRONG for f in ai)
    strong_human = sum(f["severity"] == STRONG for f in human)
    print(f"AI sample: {strong_ai} strong (need >= 8); human sample: {strong_human} strong (need 0)")
    ok = strong_ai >= 8 and strong_human == 0
    print("selftest", "passed" if ok else "FAILED")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="*", help="files to scan, or - for stdin")
    ap.add_argument("--format", choices=["plain", "markdown"], default="plain")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--fail-on", choices=["strong", "weak", "none"], default="strong")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.files:
        ap.error("give a file, - for stdin, or --selftest")
    results, code = [], 0
    for name in args.files:
        text = sys.stdin.read() if name == "-" else open(name, encoding="utf-8").read()
        findings, wc = scan(text, args.format)
        results.append(report("stdin" if name == "-" else name, findings, wc, args.json))
        strong = any(f["severity"] == STRONG for f in findings)
        if (args.fail_on == "strong" and strong) or (args.fail_on == "weak" and findings):
            code = 1
    print(json.dumps(results, indent=1) if args.json else "\n".join(results))
    return code


if __name__ == "__main__":
    sys.exit(main())
