"""Title filters shared by discovery and queue review."""

import re


SENIOR_TITLE = re.compile(
    r"\b(?:senior|sr|staff|principal|lead|manager|director|head of|architect|vp|iii|iv)\b",
    re.I,
)
