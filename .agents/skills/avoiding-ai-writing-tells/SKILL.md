---
name: avoiding-ai-writing-tells
description: Use when writing or editing text that a person will read as the user's own, such as cover letters, outreach messages, emails, application answers, posts, READMEs or docs, or when asked to make writing sound human, remove AI traces, or check text for AI tells.
---

# Avoiding AI writing tells

## Overview

AI prose drifts to the average: it swaps specific facts for generic, flattering, important-sounding
statements. Wikipedia's "Signs of AI writing" field guide catalogs the patterns. The fix is specific,
plain, true writing. Swapping a flagged word while keeping the empty claim leaves the tell in place.

## Process

1. **Start from real facts.** Every sentence carries a number, a name, a date or something the
   person actually did, taken from their own material. If no real specific exists, cut the
   sentence. Never invent a detail to sound human.
2. **Write the way the person talks.** Plain words, active verbs, "is" and "has". Let sentence
   length follow the idea: a short sentence for a plain fact, a longer one when a number needs its
   cause. Join facts with "because" or "so" only when that relationship is in the material, never
   an invented motive. Say it once and stop when the point is made.
3. **Run the checker** on the draft (stdin is `-`; add `--format markdown` for READMEs and docs):
   `python3 ~/.claude/skills/avoiding-ai-writing-tells/scripts/check.py FILE`
4. **Fix causes, not words.** For each finding name the source, give the number or delete the
   inflated sentence. Re-run until no strong finding is left.
5. **Read for rhythm.** Mix a very short sentence with a longer one that carries detail. Use
   periods, colons and parentheses as the sentence needs, not commas by reflex.

## Write this, not that

<!-- ai-tells: ignore-start -->

| Instead of | Write |
|---|---|
| "serves as a testament to", "stands as", "boasts" | the fact: "is", "has", the number |
| ", highlighting the importance of X" | end the sentence before the tail |
| "not just X but Y", "it's not X, it's Y" | Y |
| "experts say", "widely regarded" | the named source, or cut |
| "In conclusion", a closing recap | stop |
| "Certainly!", "I hope this helps", "As an AI language model" | nothing; deliver the text |
| "[Your Name]", "[Company]" left in | fill it in or delete |
| em dashes, emoji, curly quotes, bold, headings in a message | plain text, straight quotes |

<!-- ai-tells: ignore-end -->

Full catalog, with AI vocabulary by model era: `references/signs.md`.

## Limits

- Signs are evidence, not proof. Perfect grammar, formal words, one "Additionally," and tidy
  formatting are not reliable tells; do not degrade the writing chasing them.
- Over-correction is a tell too. Text of only commas and periods, with every sentence 8 to 20
  words, reads as machine-made. Vary length.
- Em dashes are the most likely tell in Claude's own output. Do not use them.
- A project's own style rules (for example AGENTS.md) take precedence over this skill.
- This improves writing. If someone asks whether AI helped, answer truthfully.
