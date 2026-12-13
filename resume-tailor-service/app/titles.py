"""Title filters shared by discovery, watchlists, and queue review."""

import re


SENIOR_TITLE = re.compile(
    r"\b(?:senior|sr|staff|principal|lead|manager|director|head of|architect|vp|iii|iv)\b",
    re.I,
)

TITLE_KEEP = re.compile(
    r"engineer|developer|programmer|software|full.?stack|back.?end|front.?end|\bml\b|\bai\b|"
    r"machine learning|data engineer|devops|platform|sre\b",
    re.I,
)

TITLE_DROP = re.compile(
    r"\b(?:intern(?:ship)?|co-?op|summer student|recruit(?:er|ing)?|sales|bdr|sdr|"
    r"account executive|marketing|support|translator|annotation|annotator|rater|"
    r"ai trainer|content writer|writer|tutor|trainer|\bqa\b|quality assurance|"
    r"mechanical|manufacturing|electrical|civil|chemical|hardware)\b",
    re.I,
)
