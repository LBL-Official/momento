"""Pinnacle (pinnodds) totals as a pricing input for the Kalshi O/U ladders, NCAAB and NBA. READ-ONLY on the divergence ingestor's board file
(~/MomentoArchive/divergence/run/board.json, rewritten every 0.5-30 s, mirrored to the Mac); no network, no orders.
For each Pinnacle game and period (num_0 game, num_1 first half): de-vig every half-point total line (power method), fit a normal to the over probabilities
(probit regression on the line), and give P(under K) for ANY Kalshi strike K, plus the implied total (50% crossing) and its sigma. Live and prematch events use the same math
(a live Pinnacle total is a line on the FINAL total). P(under K) means P(final total < K), the NO side of the Kalshi 'K or more' contract with half-point K."""
from __future__ import annotations
import difflib, json, math, os, re, time, datetime as dt
from pathlib import Path

BOARD = Path(os.environ.get("MOMENTO_PIN_BOARD") or Path.home() / "MomentoArchive" / "divergence" / "run" / "board.json")
STALE_S = 120.0                          # a board older than this (or a game line older than this) is not used

def _ncdf(x): return 0.5 * (1 + math.erf(x / math.sqrt(2)))
def _nppf(p):
    p = min(max(p, 1e-6), 1 - 1e-6); lo, hi = -8.0, 8.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if _ncdf(mid) < p: lo = mid
        else: hi = mid
    return (lo + hi) / 2

def devig_power(o_over, o_under):
    """Power-method de-vig of a two-way decimal-odds market. Returns fair P(over)."""
    a, b = 1 / o_over, 1 / o_under
    if a + b <= 1: return a / (a + b)
    lo, hi = 0.0, 1.0                                          # solve a^k + b^k = 1 for k >= 1
    k_lo, k_hi = 1.0, 40.0
    for _ in range(80):
        k = (k_lo + k_hi) / 2
        if a ** k + b ** k > 1: k_lo = k
        else: k_hi = k
    k = (k_lo + k_hi) / 2; return a ** k

def fit_totals(totals: dict) -> dict | None:
    """totals: {'158.5': {'points': 158.5, 'over': 1.93, 'under': 1.88}, ...} -> {mu, sigma, lines, resid_pp, line, n}. Half-point lines only (integer lines carry push mass)."""
    pts = []
    for v in totals.values():
        L = v.get("points"); o, u = v.get("over"), v.get("under")
        if L is None or not o or not u or abs(L * 2 - round(L * 2)) > 1e-9 or abs(L - round(L)) < 1e-9: continue
        pts.append((float(L), devig_power(float(o), float(u))))
    if len(pts) < 2: return None
    pts.sort()
    z = [_nppf(1 - p) for _, p in pts]; x = [L for L, _ in pts]                   # P(T > L) = 1 - Phi((L - mu)/sigma)  =>  Phi^-1(P(T <= L)) = (L - mu)/sigma
    n = len(x); mx = sum(x) / n; mz = sum(z) / n; sxx = sum((a - mx) ** 2 for a in x); sxz = sum((a - mx) * (b - mz) for a, b in zip(x, z))
    if sxx <= 0 or sxz <= 0: return None
    slope = sxz / sxx; sigma = 1 / slope; mu = mx - mz * sigma
    resid = max(abs(_ncdf((L - mu) / sigma) - (1 - p)) for L, p in pts) * 100
    return {"mu": mu, "sigma": sigma, "lines": [{"line": L, "p_over": p} for L, p in pts], "resid_pp": resid, "n": n}

def p_under(fit: dict, K: float) -> float:
    """P(final total < K) for a half-point K: the NO price that is fair. Exact de-vigged value when K is a quoted line, normal fit otherwise."""
    for r in fit["lines"]:
        if abs(r["line"] - K) < 1e-9: return 1 - r["p_over"]
    return _ncdf((K - fit["mu"]) / fit["sigma"])

def _norm(s):
    s = (s or "").lower().replace("&", " and ").replace("'", "").replace(".", "")
    s = re.sub(r"\bst\b", "state", s); s = re.sub(r"\buconn\b", "connecticut", s); s = re.sub(r"\bu\b$", "", s.strip()); s = re.sub(r"\buniversity\b", "", s)
    s = re.sub(r"\b(wisc|wisconsin) green bay\b", "green bay", s); s = re.sub(r"\bul monroe\b|\bul - monroe\b", "louisiana monroe", s)
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", s).split())

def name_score(a, b):
    a, b = _norm(a), _norm(b)
    if not a or not b: return 0.0
    if a == b: return 1.0
    if a.startswith(b + " ") or b.startswith(a + " "): return 0.93
    return difflib.SequenceMatcher(None, a, b).ratio()

class Board:
    """Cached reader of the ingestor's board.json (re-parsed only when the file changes)."""
    def __init__(self, path=None): self.path = Path(path) if path else BOARD; self._m = None; self._d = None; self._fits = {}
    def load(self):
        try: m = self.path.stat().st_mtime
        except OSError: return None
        if m != self._m:
            try: self._d = json.loads(self.path.read_text()); self._m = m; self._fits = {}
            except Exception: return self._d
        return self._d
    def age(self):
        try: return time.time() - self.path.stat().st_mtime
        except OSError: return None
    def games(self, league=None):
        d = self.load()
        if not d: return []
        ev = d["events"]; ev = list(ev.values()) if isinstance(ev, dict) else ev
        return [e for e in ev if league is None or e.get("league_name") == league]
    def match(self, team_a, team_b, start_iso, league="NCAA", max_hours=14.0):
        """Pinnacle game for two Kalshi team names + start time. Both teams must match (>= 0.8) and the best must beat the runner-up by 0.05. None otherwise."""
        try: st = dt.datetime.fromisoformat((start_iso or "").replace("Z", "+00:00"))
        except Exception: st = None
        cands = []
        for e in self.games(league):
            if st is not None:
                try:
                    if abs((dt.datetime.fromisoformat(e["starts"].replace("Z", "+00:00")) - st).total_seconds()) > max_hours * 3600: continue
                except Exception: continue
            s = max(name_score(team_a, e["away"]) + name_score(team_b, e["home"]), name_score(team_a, e["home"]) + name_score(team_b, e["away"])) / 2
            if min(max(name_score(team_a, e["away"]), name_score(team_a, e["home"])), max(name_score(team_b, e["away"]), name_score(team_b, e["home"]))) >= 0.8: cands.append((s, e))
        cands.sort(key=lambda x: -x[0])
        if not cands or (len(cands) > 1 and cands[0][0] - cands[1][0] < 0.05): return None
        return cands[0][1]
    def fit(self, event, period="num_0"):
        if event is None: return None
        key = (event["event_id"], period)
        if key not in self._fits:
            p = (event.get("periods") or {}).get(period) or {}
            f = fit_totals(p.get("totals") or {}) if p.get("status", "open") == "open" else None
            self._fits[key] = f
        f = self._fits[key]
        if f is None: return None
        age = time.time() - float(event.get("last") or 0); brd = self.age()
        if (brd is not None and brd > STALE_S) or age > STALE_S * 5: return None
        return {**f, "age_s": age, "board_age_s": brd, "live": event.get("event_type") != "prematch", "pin_game": f"{event.get('away')} @ {event.get('home')}", "starts": event.get("starts"),
                "implied_total": f["mu"], "main_line": None}
    def for_kalshi(self, team_a, team_b, start_iso, league="NCAA", period="num_0"):
        return self.fit(self.match(team_a, team_b, start_iso, league), period)

def fair_ladder(fit: dict, strikes) -> dict:
    """{strike: P(under)} for every Kalshi half-point strike."""
    return {K: p_under(fit, K) for K in strikes}

def max_maker_bid_c(p_under_fair: float, qty: int = 100, margin_c: float = 1.0):
    """Highest whole-cent maker NO bid whose all-in cost (price + maker fee per contract) still leaves `margin_c` of edge against the Pinnacle fair P(under). None if no price clears."""
    import calc
    if p_under_fair is None: return None
    for b in range(98, 0, -1):
        if b + 100 * calc.fee(qty, b / 100, True) / qty <= 100 * p_under_fair - margin_c: return b
    return None
