# Signs of AI writing: catalog

Source: Wikipedia, "Signs of AI writing" (https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing),
read 2026-12-08, snapshot written as of October 2026. Text is available under CC BY-SA 4.0. This
file paraphrases and reorganizes it for writers; the Wikipedia-only parts (citations, edit
summaries, drafts and templates) are left out.

## How to read this

- The page calls its list descriptive, not prescriptive. A sign points at a deeper problem, so
  fixing the surface can leave the problem and hide the evidence.
- Humans and detector tools both judge AI text poorly. Use this as a review checklist for your own
  drafts, not as proof about anyone else's.
- Word lists change by model generation. One or two hits can be coincidence. Many hits, repeated,
  is the strong signal.

<!-- ai-tells: ignore-start -->

## Root cause

Language models drift toward the statistically average sentence. Specific, odd, checkable facts
are rare in training data, so they get replaced by generic and flattering statements that fit any
subject: "inventor of the first train-coupling device" becomes "a revolutionary titan of industry".
The subject gets simultaneously vaguer and more inflated. Every tell below is a version of this.
The cure is the specific fact: a number, a name, a date, a thing that happened.

## Content tells

- **Inflated significance, legacy and broader trends.** Statements that an ordinary fact
  "represents", "reflects" or "contributes to" a bigger topic: "a testament to", "plays a pivotal
  role", "underscores the importance of", "lasting impact", "broader landscape", "marks a turning
  point". Appears even for mundane subjects, sometimes after a preamble admitting the subject is minor.
- **Influence on discussions.** "Has sparked discussions about X, Y, and Z." Name the discussion or cut.
- **Notability and media-coverage emphasis.** Proving importance by listing outlets or kinds of
  sources ("featured in trade publications", "maintains an active social media presence"), often
  attributing the writer's own shallow analysis to a source that never said it.
- **Superficial analysis tails.** A present-participle phrase hung on the end of a sentence:
  ", highlighting the importance of...", ", reflecting broader trends", ", showcasing their
  commitment". Often paired with a vague attribution.
- **Vague connection.** "Was associated with leadership of" or "connected to science education"
  instead of "was CEO of" or "taught science at".
- **Vague attribution and overgeneralization.** "Experts argue", "critics note", "widely regarded",
  "industry reports"; one source presented as many; lists implied to be longer than the evidence.
- **Outline-like conclusions.** "Despite its X, Y faces challenges...", then a hopeful line about
  future prospects. Also "In conclusion", "Overall", or a closing paragraph that restates the idea.
- **"X and Y" headings,** such as "Awards and recognition", and title-case headings.

## Language tells

- **AI vocabulary, by era** (not hard cutoffs; they co-occur):
  - 2023 to mid-2024: additionally, boasts, bolstered, crucial, delve, emphasizing, enduring, garner,
    intricate/intricacies, interplay, key, landscape (figurative), meticulously, pivotal, underscore,
    tapestry, testament, valuable, vibrant.
  - Mid-2024 to mid-2025: align with, bolstered, crucial, emphasizing, enhance, enduring, fostering,
    highlighting, pivotal, showcasing, underscore, vibrant.
  - Mid-2025 to mid-2026: emphasizing, enhance, highlighting, showcasing.
  - Mid-2026 on: challenge, clearer, dependable, echoed, foster, leverage, matters, multifaceted,
    practical, prioritize, quietly, steady, universally. Sentences get short and even (about 8 to
    20 words) with many periods and commas.
  - Grok in particular: causal, empirical, correlate, underscore.
  - A synonym of an overused word is not necessarily overused. Context matters: "underscore" can
    be a literal character.
- **Copula avoidance.** "Serves as", "stands as", "marks the", "represents a", "boasts", "features",
  "offers" in place of "is" and "has"; "ventured into politics as a candidate" for "was a candidate";
  "refers to" in a definition.
- **Negative parallelism.** "Not only X but also Y", "It's not X, it's Y", "no X, no Y, just Z", and
  the reversed "Y rather than X". Mid-2026 variants: "should be treated as X rather than Y",
  "does not establish...", "should not be confused with...".
- **Rule of three.** Three adjectives, three short phrases, "A, B, and C", used to make a thin point
  look thorough.
- **Elegant variation.** Cycling synonyms to avoid repeating a word ("the artist... the creator...
  the visionary"). Humans repeat the plain noun.
- **Em dashes.** Used heavily, often spaced, where a human would use a comma, colon or parentheses,
  and in a punchy sales-like rhythm. Claude is the one major model said to still use them more than
  professional writers do. Newer models suppress them entirely, which creates the opposite tell:
  every sentence joined with commas and periods and no other punctuation.
- **Uniform rhythm.** Even sentence length and a steady cadence. Human text mixes a three-word
  sentence with a long one that carries detail.
- **Transition openers.** "Additionally," "Moreover," "Furthermore," "Notably," at sentence starts.
  A weak sign alone; only a few such words are really overused.

## Style and formatting tells

- Title case in headings; bold sprinkled through prose; bulleted lists with a bolded label and colon
  ("**Speed:** ..."); wrong heading levels; emoji at the start of headings or bullets.
- Curly quotes and apostrophes instead of straight ones.
- Markdown in places that do not render it: asterisks for bold, `#` headings, `---` dividers,
  triple backticks, `[text](url)` links.
- Tool leftovers: `contentReference[oaicite:1]`, `utm_source=chatgpt.com`, `utm_source=openai`,
  `utm_source=copilot.com`, `referrer=grok.com` appended to links.

## Chatbot communication tells

- **Collaborative chatter:** "Certainly!", "Here is a draft", "I hope this helps", "Let me know if
  you'd like", "Would you like me to". Delete; deliver the text.
- **Didactic disclaimers:** "It is important to note", "It's worth noting", "keep in mind".
- **Hedging about sources:** "not publicly available", "little is known", "maintains a low
  profile", "keeps personal details private". Usually speculation, not a finding.
- **Knowledge-cutoff statements** ("as of my last update") and refusals ("As an AI language model").
- **Placeholders left in:** `[Your Name]`, `[Company]`, `INSERT_URL`, `2026-xx-xx`, `example.com` subpages.
- **Section summaries and conclusion sections** that restate what was just said; text that stops
  mid-sentence.
- **Older promotional tone** (2023 to 2025): press-release or travel-guide language such as
  "nestled in", "vibrant", "breathtaking", "rich cultural heritage".

## What human writing tends to contain

The page found these more common in human text than in AI text:

- Plain "is" and "has": "there is a", "it has a".
- Plain words over stiff ones: wrote (not authored), moved (not relocated), used (not utilized),
  tried (not attempted), died (not passed away).
- Definitive or superlative claims when they are true: "the first", "the only", "one of the best".
- Qualifiers and intensifiers: very, perhaps, tends to.
- Ordinary wordy phrases: "in order to", "as a result of", "the fact that".
- Style that stays consistent across years, and the ability to explain why a choice was made.

## Not reliable tells (do not chase these)

Perfect grammar; a mix of casual and formal register; "bland" or "robotic" tone on its own; fancy
or academic vocabulary in general; a single transition word; correct formatting; having citations.
Chasing these makes writing worse without making it more honest.

## Tools and models

- Detector tools (such as GPTZero and Pangram) beat chance but have real error rates and are easy
  to fool; a 2025 study found people unaided do no better than chance.
- Models differ: ChatGPT and Grok lean toward broader context; Gemini and Claude are more concise.
- Human writing is also drifting toward LLM wording, so overlap with this list is never proof.

<!-- ai-tells: ignore-end -->
