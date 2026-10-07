"""Kalshi event <-> ESPN game mapping. Port of ``apps/nba-001/src/v1/{mapping,discovery}.rs``.

Convention (verified live 2026-10-06 against 9 NBA events and the ESPN scoreboard, plus the
event titles ``"A at B"`` of KXNCAAMBGAME): the event-ticker team part is **AWAY then HOME**
(``KXNBAGAME-26OCT06NOPOKC`` = New Orleans at Oklahoma City). The ticker date is the **ET
schedule date** of the tip (a 10 PM ET game with a 02:00Z UTC start keeps the earlier date).
ESPN is the authority for home/away once a game is mapped; the agreement of the two
conventions is recorded in the mapping evidence, never assumed.

Confidence vocabulary (ranked, a mapping is only replaced by a strictly higher rank):

* ``EXACT``         NBA: both ESPN team ids (from the catalog) match, unique game on the ET date.
* ``ALIAS``         join by abbreviation through an explicit alias/identity table (NBA fallback,
                    NCAAB default).
* ``NAME_CROSSWALK`` NCAAB only: join by the normalised school-name crosswalk.
* ``AMBIGUOUS``     more than one candidate, or conflicting evidence. Never guessed.
* ``UNMAPPED``      no candidate. Kalshi data is archived regardless.

Never fuzzy for NBA. NCAAB name matching is an explicit crosswalk and always flagged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from .config import SERIES_BY_SPORT, SPORT_BY_SERIES, ArchiveConfig
from .espn import S_SCHEDULED, SEASON_TYPE_NAMES, StateRow, registry_state
from .teams import (ESPN_ABBR_TO_KALSHI, NAME_ALIASES, P5_CODES, is_p5, name_key, nba_catalog)
from .time_common import et_date, fmt_utc, parse_utc

EXACT, ALIAS, NAME_CROSSWALK, AMBIGUOUS, UNMAPPED = "EXACT", "ALIAS", "NAME_CROSSWALK", "AMBIGUOUS", "UNMAPPED"
CONF_RANK = {EXACT: 4, ALIAS: 3, NAME_CROSSWALK: 2, AMBIGUOUS: 1, UNMAPPED: 0}

AUTH_EXACT = "ESPN_SCOREBOARD_EXACT_TEAM_ID_DATE"
AUTH_ALIAS = "ESPN_SCOREBOARD_ABBREV_ALIAS_DATE"
AUTH_NAME = "ESPN_SCOREBOARD_NAME_CROSSWALK_DATE"
AUTH_AMBIGUOUS = "ESPN_SCOREBOARD_AMBIGUOUS"
AUTH_NONE = "NONE"

START_HINT_TOLERANCE_MIN = 180          # as in the Rust mapper
OCCURRENCE_OFFSET_H = 3.0               # Kalshi occurrence_datetime = ESPN tip + 3 h (9 of 9 NBA games)
_MONTHS = {m: i + 1 for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
_TICKER = re.compile(r"^(KXNBAGAME|KXNCAAMBGAME)-(\d{2})([A-Z]{3})(\d{2})([A-Z0-9]+)$")


class TickerError(ValueError):
    """Unparseable or inconsistent Kalshi ticker (reason code in ``args[0]``)."""


# ================================================================== tickers


@dataclass(frozen=True)
class ParsedTicker:
    event_ticker: str
    series: str
    sport: str
    date: date                       # ET schedule date encoded in the ticker
    teams_blob: str
    away_code: str | None
    home_code: str | None
    split_method: str                # FIXED_3_3 | MARKET_SUFFIXES | UNRESOLVED

    @property
    def resolved(self) -> bool:
        return self.away_code is not None and self.home_code is not None


def market_suffix(market_ticker: str) -> str:
    return market_ticker.rsplit("-", 1)[-1]


def parse_event_ticker(event_ticker: str, market_tickers: list[str] | None = None) -> ParsedTicker:
    """Parse ``KXNBAGAME-26OCT06MIATOR`` / ``KXNCAAMBGAME-26APR04MICHARIZ``.

    NBA codes are always 3+3. NCAAB codes are 2-6 letters with no separator, so the split is
    taken from the two market-ticker suffixes (``<event>-MICH`` / ``<event>-ARIZ``) and is only
    accepted when ``away + home`` reproduces the ticker text; otherwise ``UNRESOLVED``.
    """
    m = _TICKER.match(event_ticker or "")
    if not m:
        raise TickerError("TICKER_SHAPE")
    series, yy, mon, dd, blob = m.groups()
    if mon not in _MONTHS:
        raise TickerError("TICKER_MONTH")
    try:
        d = date(2000 + int(yy), _MONTHS[mon], int(dd))
    except ValueError as exc:
        raise TickerError("TICKER_DATE") from exc
    sport = SPORT_BY_SERIES[series]
    sfx = [market_suffix(t) for t in (market_tickers or [])]
    away = home = None
    method = "UNRESOLVED"
    if sport == "NBA":
        if len(blob) != 6:
            raise TickerError("TICKER_SHAPE")
        away, home, method = blob[:3], blob[3:], "FIXED_3_3"
        if away == home:
            raise TickerError("TICKER_SAME_TEAM")
        if len(sfx) == 2 and set(sfx) != {away, home}:
            raise TickerError("TICKER_SUFFIX_MISMATCH")
    elif len(sfx) == 2:
        if sfx[0] + sfx[1] == blob:
            away, home, method = sfx[0], sfx[1], "MARKET_SUFFIXES"
        elif sfx[1] + sfx[0] == blob:
            away, home, method = sfx[1], sfx[0], "MARKET_SUFFIXES"
        if away is not None and away == home:
            raise TickerError("TICKER_SAME_TEAM")
    return ParsedTicker(event_ticker, series, sport, d, blob, away, home, method)


# ================================================================== event pairing


@dataclass(frozen=True)
class DiscoveredPair:
    event_ticker: str
    tickers: tuple[str, str] | None
    exchange_index: int | None
    complement_ok: bool
    reason: str | None


def pair_from_event(event: dict) -> DiscoveredPair:
    """Exactly two markets, equal ``exchange_index``, mutually exclusive (port of discovery.rs)."""
    et = event.get("event_ticker")
    if not isinstance(et, str) or not et:
        return DiscoveredPair("", None, None, False, "EVENT_TICKER_MISSING")
    markets = event.get("markets")
    if not isinstance(markets, list):
        return DiscoveredPair(et, None, None, False, "MARKETS_MISSING")
    if len(markets) != 2:
        return DiscoveredPair(et, None, None, False, "NOT_EXACTLY_TWO_MARKETS")
    t0, t1 = (markets[0].get("ticker") or ""), (markets[1].get("ticker") or "")
    if not t0 or not t1 or t0 == t1:
        return DiscoveredPair(et, None, None, False, "TICKER_INVALID")
    i0, i1 = markets[0].get("exchange_index"), markets[1].get("exchange_index")
    if i0 != i1:
        return DiscoveredPair(et, (t0, t1), i0, False, "ROUTE_PAIR_MISMATCH")
    if event.get("mutually_exclusive") is not True:
        return DiscoveredPair(et, (t0, t1), i0, False, "NOT_MUTUALLY_EXCLUSIVE")
    return DiscoveredPair(et, (t0, t1), i0 if isinstance(i0, int) else None, True, None)


def order_tickers(parsed: ParsedTicker, tickers: tuple[str, str]) -> list[str]:
    """Deterministic ``[away_ticker, home_ticker]`` (alphabetical when the split is unresolved)."""
    if parsed.resolved:
        by = {market_suffix(t): t for t in tickers}
        if parsed.away_code in by and parsed.home_code in by:
            return [by[parsed.away_code], by[parsed.home_code]]
    return sorted(tickers)


def estimate_start(markets: list[dict]) -> datetime | None:
    """Tip estimate from Kalshi alone: min(occurrence_datetime) - 3 h (verified for NBA)."""
    occ = [parse_utc(m.get("occurrence_datetime")) or parse_utc(m.get("expected_expiration_time")) for m in markets]
    occ = [o for o in occ if o is not None]
    return (min(occ) - timedelta(hours=OCCURRENCE_OFFSET_H)) if occ else None


def event_names(event: dict, parsed: ParsedTicker) -> tuple[str | None, str | None]:
    """(away_name, home_name) from the NCAAB title ``"Michigan at Arizona"`` or market subtitles."""
    title = event.get("title") or ""
    m = re.match(r"^(.+?)\s+(?:at|vs\.?)\s+(.+)$", title)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    names = {market_suffix(mk.get("ticker", "")): mk.get("yes_sub_title") for mk in event.get("markets") or []}
    return names.get(parsed.away_code), names.get(parsed.home_code)


# ================================================================== season phase


def season_phase(sport: str, d: date, *, espn_season_type: int | None = None, competition: str | None = None,
                 calendar: dict | None = None) -> str:
    """PRESEASON | REGULAR | POSTSEASON | UNKNOWN. ESPN type > Kalshi competition > calendar."""
    cal = (calendar or {}).get(sport)
    if (sport == "NCAAB" and cal and espn_season_type == 2
            and date.fromisoformat(cal["preseason_end"]) - timedelta(days=120) <= d <= date.fromisoformat(cal["preseason_end"])):
        # ESPN's NCAAB league season already reads "Regular Season" from 2026-07-13, so October
        # exhibitions would be mislabelled; the calendar overrides it before the season opener.
        return "PRESEASON"
    if espn_season_type in SEASON_TYPE_NAMES:
        return SEASON_TYPE_NAMES[espn_season_type]
    comp = (competition or "").lower()
    if "preseason" in comp:
        return "PRESEASON"
    if sport == "NCAAB" and any(k in comp for k in ("tournament", "nit", "crown", "playoff")):
        return "POSTSEASON"
    if not cal:
        return "UNKNOWN"
    try:
        pre_end = date.fromisoformat(cal["preseason_end"])
        reg_end = date.fromisoformat(cal["regular_end"])
        end = date.fromisoformat(cal["season_end"])
    except (KeyError, ValueError):
        return "UNKNOWN"
    if d <= pre_end:
        return "PRESEASON"
    if d <= reg_end:
        return "REGULAR"
    return "POSTSEASON" if d <= end else "UNKNOWN"


# ================================================================== mapping


@dataclass
class Mapping:
    espn_game_id: str | None
    authority: str
    confidence: str
    away_code: str | None
    home_code: str | None
    scheduled_start_utc: str | None      # ESPN tip when mapped, else the Kalshi estimate
    start_estimated: bool
    espn_status: str | None
    espn_state: str | None               # registry vocabulary
    espn_season_type: int | None
    neutral_site: bool | None
    p5_vs_p5: bool | None
    evidence: dict = field(default_factory=dict)

    @property
    def rank(self) -> int:
        return CONF_RANK[self.confidence]

    @property
    def mapped(self) -> bool:
        return self.espn_game_id is not None and self.confidence in (EXACT, ALIAS, NAME_CROSSWALK)


def _unmapped(parsed: ParsedTicker, why: str, confidence: str = UNMAPPED, **evidence) -> Mapping:
    return Mapping(None, AUTH_AMBIGUOUS if confidence == AMBIGUOUS else AUTH_NONE, confidence,
                   parsed.away_code, parsed.home_code, None, True, None, None, None, None,
                   p5_vs_p5=_p5(parsed), evidence={"reason": why, "ticker_date": parsed.date.isoformat(), **evidence})


def _p5(parsed: ParsedTicker) -> bool | None:
    if parsed.sport != "NCAAB":
        return None
    return bool(parsed.resolved and is_p5(parsed.away_code) and is_p5(parsed.home_code))


def _hint_delta_min(g: StateRow, hint: datetime | None) -> float | None:
    start = parse_utc(g.start_time_utc)
    if hint is None or start is None:
        return None
    return (start - hint).total_seconds() / 60.0


def _pick_by_date(cands: list[tuple[StateRow, dict]], ticker_date: date, hint: datetime | None,
                  follow_id: str | None = None):
    """Choose the unique candidate by ET date (exact first, then +/-1 day).

    ``follow_id``: the ESPN game id the registry already holds for this event. When that exact
    game is among the team-pair candidates (a postponed game that ESPN moved to a new date keeps
    its id) it is followed regardless of date, and recorded as ``followed_prior_id``.

    Returns ``(game, info, delta_days, why)``; ``game`` is None with ``why`` set when the
    choice is empty (``NO_ESPN_CANDIDATE``) or not unique (``MULTIPLE_ESPN_CANDIDATES``).
    """
    def d_of(g: StateRow) -> date | None:
        s = parse_utc(g.start_time_utc)
        return et_date(s) if s else None

    if follow_id is not None:
        same = [(g, i) for g, i in cands if g.espn_game_id == follow_id]
        if len(same) == 1:
            g, i = same[0]
            dg = d_of(g)
            return g, {**i, "followed_prior_id": True}, ((dg - ticker_date).days if dg else 0), None

    def narrow(items):
        if hint is None or len(items) <= 1:
            return items
        near = [(g, i) for g, i in items if (dm := _hint_delta_min(g, hint)) is not None
                and abs(dm) <= START_HINT_TOLERANCE_MIN]
        return near

    exact = [(g, i) for g, i in cands if d_of(g) == ticker_date]
    pool = narrow(exact)
    if len(pool) == 1:
        return pool[0][0], pool[0][1], 0, None
    if len(pool) > 1:
        return None, None, None, "MULTIPLE_ESPN_CANDIDATES"
    if exact:                              # several same-day games, none consistent with the hint
        return None, None, None, "MULTIPLE_ESPN_CANDIDATES"
    near = [(g, i) for g, i in cands if d_of(g) is not None and abs((d_of(g) - ticker_date).days) == 1]
    pool = narrow(near)
    if len(pool) == 1:
        g, i = pool[0]
        return g, i, (d_of(g) - ticker_date).days, None
    if len(pool) > 1 or near:
        return None, None, None, "MULTIPLE_ESPN_CANDIDATES"
    return None, None, None, "NO_ESPN_CANDIDATE"


def _mapped(parsed: ParsedTicker, g: StateRow, confidence: str, authority: str, away_code: str, home_code: str,
            hint: datetime | None, delta_days: int, extra: dict) -> Mapping:
    ticker_order_matches = (g.away_code == parsed.away_code) if parsed.resolved else None
    return Mapping(
        espn_game_id=g.espn_game_id, authority=authority, confidence=confidence,
        away_code=away_code, home_code=home_code, scheduled_start_utc=g.start_time_utc, start_estimated=False,
        espn_status=g.status_name, espn_state=registry_state(g.status_name, g.status_state, g.completed),
        espn_season_type=g.season_type, neutral_site=g.neutral_site, p5_vs_p5=_p5(parsed),
        evidence={"ticker_date": parsed.date.isoformat(), "date_delta_days": delta_days,
                  "espn_home_team_id": g.home_team_id, "espn_away_team_id": g.away_team_id,
                  "espn_home_abbr": g.home_abbr, "espn_away_abbr": g.away_abbr,
                  "ticker_order_matches_espn": ticker_order_matches,
                  "start_hint_delta_min": _hint_delta_min(g, hint), "neutral_site": g.neutral_site, **extra})


def propose_nba(parsed: ParsedTicker, board: list[StateRow], start_hint: datetime | None = None,
                follow_id: str | None = None) -> Mapping:
    cat = nba_catalog()
    t_away, t_home = cat.from_kalshi(parsed.away_code), cat.from_kalshi(parsed.home_code)
    if t_away is None or t_home is None:
        return _unmapped(parsed, "UNKNOWN_KALSHI_ABBREV", away=parsed.away_code, home=parsed.home_code)
    ids = {t_away.espn_id, t_home.espn_id}
    exact = [(g, {"via": "TEAM_ID"}) for g in board if {g.home_team_id, g.away_team_id} == ids]
    conf, auth, cands = EXACT, AUTH_EXACT, exact
    if not exact:   # explicit abbreviation alias fallback (ESPN id not in catalog)
        want = {t_away.kalshi_abbrev, t_home.kalshi_abbrev}
        alias = []
        for g in board:
            h, a = cat.from_espn_abbrev(g.home_abbr), cat.from_espn_abbrev(g.away_abbr)
            if h and a and {h.kalshi_abbrev, a.kalshi_abbrev} == want:
                alias.append((g, {"via": "ABBREV_ALIAS"}))
        conf, auth, cands = ALIAS, AUTH_ALIAS, alias
    if not cands:
        return _unmapped(parsed, "NO_ESPN_CANDIDATE", n_board=len(board))
    g, info, delta, why = _pick_by_date(cands, parsed.date, start_hint, follow_id)
    if g is None:
        return _unmapped(parsed, why, AMBIGUOUS if why == "MULTIPLE_ESPN_CANDIDATES" else UNMAPPED,
                         candidates=sorted(c[0].espn_game_id for c in cands))
    home = cat.from_espn_id(g.home_team_id) or cat.from_espn_abbrev(g.home_abbr)
    away = cat.from_espn_id(g.away_team_id) or cat.from_espn_abbrev(g.away_abbr)
    return _mapped(parsed, g, conf, auth, away.kalshi_abbrev, home.kalshi_abbrev, start_hint, delta, info)


def _ncaab_side_match(abbr: str | None, name_keys: set[str], code: str | None, kalshi_name: str | None) -> str | None:
    """'ALIAS' (abbreviation identity/alias), 'NAME' (school-name crosswalk) or None."""
    a = (abbr or "").upper()
    if code and a and (a == code.upper() or ESPN_ABBR_TO_KALSHI.get(a) == code.upper()):
        return "ALIAS"
    if kalshi_name and name_key(kalshi_name) in name_keys:
        return "NAME"
    return None


def propose_ncaab(parsed: ParsedTicker, board: list[StateRow], start_hint: datetime | None = None,
                  names: tuple[str | None, str | None] = (None, None), follow_id: str | None = None) -> Mapping:
    if not parsed.resolved:
        return _unmapped(parsed, "TICKER_SPLIT_UNRESOLVED", teams_blob=parsed.teams_blob)
    k_away, k_home = names

    def keys(g: StateRow, side: str) -> set[str]:
        vals = [getattr(g, f"{side}_location"), getattr(g, f"{side}_name")]
        out = {name_key(v) for v in vals if v}
        return out | {NAME_ALIASES.get(k, k) for k in out}

    cands: list[tuple[StateRow, dict]] = []
    for g in board:
        straight = (_ncaab_side_match(g.away_abbr, keys(g, "away"), parsed.away_code, k_away),
                    _ncaab_side_match(g.home_abbr, keys(g, "home"), parsed.home_code, k_home))
        swapped = (_ncaab_side_match(g.home_abbr, keys(g, "home"), parsed.away_code, k_away),
                   _ncaab_side_match(g.away_abbr, keys(g, "away"), parsed.home_code, k_home))
        for sides, orient in ((straight, "STRAIGHT"), (swapped, "SWAPPED")):
            if all(sides):
                via = "NAME_CROSSWALK" if "NAME" in sides else "ABBREV"
                cands.append((g, {"via": via, "orientation": orient, "sides": list(sides)}))
                break
    if not cands:
        return _unmapped(parsed, "NO_ESPN_CANDIDATE", n_board=len(board))
    g, info, delta, why = _pick_by_date(cands, parsed.date, start_hint, follow_id)
    if g is None:
        return _unmapped(parsed, why, AMBIGUOUS if why == "MULTIPLE_ESPN_CANDIDATES" else UNMAPPED,
                         candidates=sorted({c[0].espn_game_id for c in cands}))
    conf, auth = (NAME_CROSSWALK, AUTH_NAME) if info["via"] == "NAME_CROSSWALK" else (ALIAS, AUTH_ALIAS)
    # home/away codes follow ESPN's orientation, expressed in Kalshi codes
    if info["orientation"] == "STRAIGHT":
        away_code, home_code = parsed.away_code, parsed.home_code
    else:
        away_code, home_code = parsed.home_code, parsed.away_code
    return _mapped(parsed, g, conf, auth, away_code, home_code, start_hint, delta,
                   {**info, "kalshi_names": [k_away, k_home]})


def propose_mapping(parsed: ParsedTicker, board: list[StateRow], *, start_hint: datetime | None = None,
                    names: tuple[str | None, str | None] = (None, None), follow_id: str | None = None) -> Mapping:
    if parsed.sport == "NBA":
        return propose_nba(parsed, board, start_hint, follow_id)
    return propose_ncaab(parsed, board, start_hint, names, follow_id)


# ================================================================== window


def compute_window(start: datetime, cfg: ArchiveConfig) -> tuple[datetime, datetime]:
    """subscribe_from = start - pregame_minutes (already in the past = subscribe immediately),
    subscribe_until = start + subscribe_until_after_start_hours."""
    return (start - timedelta(minutes=cfg.pregame_minutes),
            start + timedelta(hours=cfg.subscribe_until_after_start_hours))


__all__ = [
    "AMBIGUOUS", "ALIAS", "AUTH_ALIAS", "AUTH_AMBIGUOUS", "AUTH_EXACT", "AUTH_NAME", "AUTH_NONE", "CONF_RANK",
    "DiscoveredPair", "EXACT", "Mapping", "NAME_CROSSWALK", "ParsedTicker", "TickerError", "UNMAPPED",
    "compute_window", "estimate_start", "event_names", "market_suffix", "order_tickers", "pair_from_event",
    "parse_event_ticker", "propose_mapping", "propose_nba", "propose_ncaab", "season_phase", "fmt_utc",
    "S_SCHEDULED", "P5_CODES",
]
