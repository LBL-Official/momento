"""Text -> (category, status). Rule based and deliberately conservative; structured sources (injury report,
ESPN injuries, lineup diffs) set category/status themselves and only fall back to this for free text.

Categories, most to least urgent for a pregame trader:
    starter_out          a starter / high-minutes player will not play (OUT, or out of a posted lineup)
    lineup_change        starting lineup differs from what was expected / announced
    starter_in           a player enters the starting lineup or a starter returns
    injury_status        OUT / DOUBTFUL / QUESTIONABLE / GTD / PROBABLE / AVAILABLE for a non-starter or no lineup
    minutes_restriction  minutes limit / restriction
    rest                 rest / load management
    trade_signing        trade, signing, waiver, extension, two-way
    rotation             bench / rotation / role notes
    general              anything else
"""
from __future__ import annotations

import re

CATEGORIES = ("starter_out", "lineup_change", "starter_in", "injury_status", "minutes_restriction", "rest",
              "trade_signing", "rotation", "general")
STATUSES = ("OUT", "DOUBTFUL", "QUESTIONABLE", "PROBABLE", "AVAILABLE")

_I = re.I
_RX = {
    "OUT": re.compile(r"\b(ruled out|(?:is|are|will be|listed as|remains?|downgraded to) out\b|won'?t play|will not play|"
                      r"not play(?:ing)?\b|will miss|to miss|is out for|out (?:for|tonight|vs\.?|against|monday|tuesday|"
                      r"wednesday|thursday|friday|saturday|sunday|indefinitely|for the season)|sidelined|inactive|"
                      r"did not play|DNP|sit(?:s|ting)? out|will sit|(?<!hands )out with)", _I),
    "DOUBTFUL": re.compile(r"\bdoubtful\b", _I),
    "QUESTIONABLE": re.compile(r"\b(questionable|game[- ]time decision|GTD|uncertain to play|day[- ]to[- ]day)\b", _I),
    "PROBABLE": re.compile(r"\b(probable|expected to play|likely to play|on track to play)\b", _I),
    "AVAILABLE": re.compile(r"\b(upgraded to available|is available|will play|cleared to play|good to go|"
                            r"will return|returns? (?:to action|tonight|vs\.?|against)|set to return|"
                            r"(?:is|been) (?:cleared|upgraded)|making (?:his|her) (?:season )?debut|active (?:tonight|vs))\b", _I),
}
_START_IN = re.compile(r"\b(will start|to start|starting (?:in place of|for|at)|(?:enters|join|joins|moves? into|return(?:s|ing)? to) "
                       r"the starting lineup|gets the start|draws? the start|in the starting lineup|"
                       r"will be in the starting|starts? in place of)\b", _I)
_START_OUT = re.compile(r"\b(will come off the bench|move[sd]? to the bench|out of the starting lineup|"
                        r"(?:won'?t|will not|not) start|replac(?:es|ing) .{0,40} in the starting lineup)\b", _I)
_LINEUP = re.compile(r"\b(starting lineup|starting five|lineup change|starters?:|confirmed lineup)\b", _I)
_RESTRICT = re.compile(r"\b(minutes? (?:restriction|limit|cap)|limited minutes|on a (?:minutes )?restriction|"
                       r"restricted minutes|minutes will be (?:limited|monitored))\b", _I)
_REST = re.compile(r"\b(rest(?:ing)?\b(?! of)|load management|injury management|maintenance|back[- ]to[- ]back)", _I)
_TRADE = re.compile(r"\b(trade[ds]?|trading|acquir(?:e|es|ed|ing)|sign(?:s|ed|ing)?|agree[sd]? to|waive[sd]?|"
                    r"releas(?:e|es|ed|ing)|two[- ]way|extension|re-sign|buyout|claim(?:s|ed) .{0,20}off waivers|"
                    r"contract|deal with|exhibit 10|10-day)\b", _I)
_ROTATION = re.compile(r"\b(rotation|bench(?:ed)?|sixth man|reserve role|closing lineup|minutes (?:split|share)|"
                       r"role\b|backup|depth chart)\b", _I)
_INJ_WORD = re.compile(r"\b(injur(?:y|ed|ies)|sprain|strain|soreness|surgery|fracture|concussion|illness|knee|ankle|"
                       r"hamstring|calf|achilles|wrist|shoulder|back spasms|hip|groin|foot|toe|finger|thumb|personal reasons)\b",
                       _I)


def status_of(text: str) -> str | None:
    """Most specific availability status stated in the text. AVAILABLE beats OUT when both match ('will return
    after missing ...'), DOUBTFUL/QUESTIONABLE beat OUT ('questionable, could be out')."""
    hits = {s for s, rx in _RX.items() if rx.search(text)}
    if re.search(r"\bOUT\b", text):          # all-caps OUT is a status tag; lower-case "out" is too common
        hits.add("OUT")
    if not hits:
        return None
    if "AVAILABLE" in hits and not re.search(r"\b(not|n't|won'?t) (?:be )?(available|return)", text, _I):
        return "AVAILABLE"
    for s in ("DOUBTFUL", "QUESTIONABLE", "PROBABLE", "OUT"):
        if s in hits:
            return s
    return None


def norm_status(s: str | None) -> str | None:
    """A source's own status word -> one of STATUSES."""
    if not s:
        return None
    s = s.strip().lower()
    if s in ("out", "o", "out for season", "suspension", "inactive", "ofs", "not with team"):
        return "OUT"
    if s.startswith("doubt"):
        return "DOUBTFUL"
    if s.startswith(("quest", "ques", "gtd", "game time", "game-time", "day-to-day", "day to day")):
        return "QUESTIONABLE"
    if s.startswith("prob"):
        return "PROBABLE"
    if s.startswith(("avail", "active", "healthy")):
        return "AVAILABLE"
    if "out" in s:
        return "OUT"
    return None


def classify(text: str, *, starter: bool = False, high_minutes: bool = False) -> tuple[str, str | None]:
    """(category, status) for free text about one primary player (starter / high_minutes describe that player)."""
    st = status_of(text)
    if _RESTRICT.search(text):
        return "minutes_restriction", st
    if _START_IN.search(text):
        return ("starter_in" if not _START_OUT.search(text) else "lineup_change"), st
    if _START_OUT.search(text):
        return "lineup_change", st
    if st in ("OUT", "DOUBTFUL", "QUESTIONABLE", "PROBABLE", "AVAILABLE"):
        rest = bool(_REST.search(text)) and not _INJ_WORD.search(text)
        if rest and st in ("OUT", "QUESTIONABLE", "DOUBTFUL"):
            return "rest", st
        if st == "OUT" and (starter or high_minutes):
            return "starter_out", st
        if st == "AVAILABLE" and starter:
            return "starter_in", st
        return "injury_status", st
    if _REST.search(text) and re.search(r"\b(sit|sits|sitting|skip|skips|night off|held out)\b", text, _I):
        return "rest", "OUT"
    if _TRADE.search(text) and not _INJ_WORD.search(text):
        return "trade_signing", None
    if _LINEUP.search(text):
        return "lineup_change", None
    if _INJ_WORD.search(text):
        return "injury_status", None
    if _ROTATION.search(text):
        return "rotation", None
    return "general", None
