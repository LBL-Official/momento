"""Status vocabulary: OUT / DOUBTFUL / QUESTIONABLE / PROBABLE / UNKNOWN (+ CLEARED = listing removed by the source).

`classify(text)` maps free text (a RotoWire headline or a Covers status) to (status, kind). `kind`: 'injury' | 'confirm' (a positive
availability confirmation, mapped to PROBABLE) | 'other'. Items that are neither a status nor an injury mention return ('UNKNOWN','other')
and are NOT stored (box-score recaps etc.)."""
from __future__ import annotations
import re

STATUSES = ("OUT", "DOUBTFUL", "QUESTIONABLE", "PROBABLE", "UNKNOWN")
_R = lambda p: re.compile(p, re.I)
# order matters: first match wins
_RULES = [
    ("OUT", "injury", _R(r"\bruled out\b|\bout for (the )?(season|year|rest)|\bout indefinitely|\bseason-ending|\bwill (not|miss)\b|\bwon'?t play|\bnot (playing|suiting)|\bunavailable\b|\bexpected to miss\b|\bto miss\b|\bsidelined\b|\bsuspended\b|\bsuspension\b|\bout (vs|against|for|tonight|saturday|sunday|monday|tuesday|wednesday|thursday|friday|multiple|several|a few|extended|again|\d)|\bout\s*$|\bdid not (travel|dress)\b|\bwill sit\b|\bsitting out\b|\bmissing\b|\bnot available\b|\bnot expected to play\b|\bdeclared out\b")),
    ("DOUBTFUL", "injury", _R(r"\bdoubtful\b|\bunlikely to play\b|\bnot likely to play\b")),
    ("QUESTIONABLE", "injury", _R(r"\bquestionable\b|\bgame[- ]time decision\b|\bday[- ]to[- ]day\b|\buncertain\b|\bstatus (unclear|uncertain|unknown|in doubt)\b|\bunclear\b|\btbd\b|\bmonitor|\bwarmups?\b|\bin doubt\b|\bcould (play|return|miss)\b|\bmay (play|miss)\b|\bnot a lock\b|\bpending\b")),
    ("PROBABLE", "confirm", _R(r"\bprobable\b|\bexpected to (play|be available|return|suit)|\blikely to (play|return)\b|\b(officially |fully )?available\b|\bcleared\b|\bgood to go\b|\bwill play\b|\bset to (play|return)|\bsuit(s|ing)? up\b|\bto (play|return)\b|\bback in (the )?lineup\b|\bwill (return|start)\b|\bcleared to\b|\blimited minutes\b|\bwill try\b|\bplans to play\b|\bhopes? to play\b|\bhas a chance to play\b|\bremains? (probable|available)\b|\bactive\b")),
    ("UNKNOWN", "injury", _R(r"\binjur|\bsurgery\b|\bhealth\b|\billness\b|\bconcussion\b|\bprotocol\b|\bfoot\b|\bankle\b|\bknee\b|\bhamstring\b|\bshoulder\b|\bwrist\b|\bback\b spasms?|\bcalf\b|\bhip\b|\bgroin\b|\bquad\b|\bthumb\b|\bhand\b|\bfinger\b|\belbow\b|\bachilles\b|\bsick\b")),
]
# 'return' alone can also be a positive stat line ("returns Tuesday"): keep in PROBABLE, calibration decides what it is worth.


def classify(text: str) -> tuple[str, str]:
    t = text or ""
    for status, kind, rx in _RULES:
        if rx.search(t):
            return status, kind
    return "UNKNOWN", "other"


def covers_status(s: str) -> tuple[str, str]:
    """Covers 'Questionable - Lower Body' -> ('QUESTIONABLE','lower body')."""
    head, _, rest = (s or "").partition(" - ")
    h = head.strip().upper()
    st = {"OUT": "OUT", "DOUBTFUL": "DOUBTFUL", "QUESTIONABLE": "QUESTIONABLE", "PROBABLE": "PROBABLE", "DAY-TO-DAY": "QUESTIONABLE", "OUT FOR SEASON": "OUT"}.get(h)
    if st is None:
        st = "OUT" if h.startswith("OUT") else "UNKNOWN"
    return st, rest.strip()
