"""Archive configuration: defaults, optional TOML (``archive.toml``), env/CLI root override.

Pure stdlib. Unknown TOML keys are ignored (reported in ``ArchiveConfig.unknown_keys``) so a
newer example file never stops an older agent from starting. Nothing here reads a secret.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import MISSING, dataclass, field, fields, replace
from pathlib import Path

USER_AGENT = "MomentoArchive/0.1 (research data retention)"
DEFAULT_ROOT = "~/MomentoArchive/2026-27"
ENV_ROOT = "MOMENTO_ARCHIVE_ROOT"
ENV_CONFIG = "MOMENTO_ARCHIVE_CONFIG"

SERIES_BY_SPORT = {"NBA": "KXNBAGAME", "NCAAB": "KXNCAAMBGAME"}
SPORT_BY_SERIES = {v: k for k, v in SERIES_BY_SPORT.items()}

# Calendar fallback for season phase (ESPN's own season type and the Kalshi competition
# string are preferred; see mapping.season_phase). Dates are ET schedule dates, inclusive.
DEFAULT_PHASE_CALENDAR = {
    "NBA": {"preseason_end": "2026-10-19", "regular_end": "2027-04-13", "season_end": "2027-06-30"},
    "NCAAB": {"preseason_end": "2026-11-01", "regular_end": "2027-03-14", "season_end": "2027-04-10"},
}


@dataclass(frozen=True)
class ArchiveConfig:
    archive_root: Path = field(default_factory=lambda: Path(DEFAULT_ROOT).expanduser())
    season: str = "2026-27"
    sports: tuple[str, ...] = ("NBA", "NCAAB")
    ncaab_scope: str = "all"                       # all | p5_only

    # registry windows
    pregame_minutes: int = 90
    subscribe_until_after_start_hours: float = 8.0

    # discovery
    discovery_interval_s: float = 600.0
    discovery_days_back: int = 1
    discovery_days_ahead: int = 2
    kalshi_settled_max_pages: int = 3
    kalshi_open_max_pages: int = 10

    # Kalshi public REST (unsigned only)
    kalshi_rest_rps: float = 2.0
    kalshi_base_url: str = "https://external-api.kalshi.com/trade-api/v2"
    http_timeout_s: float = 20.0
    http_max_attempts: int = 4
    http_backoff_base_s: float = 1.0
    http_backoff_cap_s: float = 60.0

    # REST capture of registered games (public, unsigned, recorded on the rest tape)
    rest_capture_enabled: bool = True
    rest_capture_rps: float = 1.5                  # below the shared 2 req/s cap
    rest_book_pre_s: float = 30.0                  # orderbook sample per market, pre-game window
    rest_book_live_s: float = 15.0                 # ... while the game is live
    rest_book_post_s: float = 120.0                # ... after the game, until the window closes
    rest_market_s: float = 60.0                    # market status poll while pre/live

    # ESPN public site API
    espn_base_url: str = "https://site.api.espn.com/apis/site/v2/sports"
    espn_max_rps: float = 2.0
    espn_live_scoreboard_s: float = 5.0            # NBA, any registered game in its live window
    espn_ncaab_live_scoreboard_s: float = 15.0     # the all-D1 scoreboard is ~2.6 MB; see report
    espn_pregame_scoreboard_s: float = 60.0
    espn_idle_scoreboard_s: float = 600.0
    espn_summary_plays_s: float = 30.0             # per live NBA game
    espn_ncaab_summary_plays_s: float = 60.0
    espn_raw_summary_snapshot_s: float = 300.0     # full raw summary body at least this often
    espn_final_resnapshot_s: float = 600.0         # one more full summary after the first final
    espn_live_window_before_min: float = 15.0
    espn_live_window_after_hours: float = 4.0
    espn_backoff_cap_s: float = 300.0
    espn_state_history_hours: float = 12.0

    # disk (mirrors storage.DiskThresholds)
    warn_free_gb: float = 40.0
    critical_free_gb: float = 15.0
    halt_optional_free_gb: float = 25.0

    # agent
    jobs_interval_s: float = 600.0
    heartbeat_s: float = 5.0
    user_agent: str = USER_AGENT

    phase_calendar: dict = field(default_factory=lambda: {k: dict(v) for k, v in DEFAULT_PHASE_CALENDAR.items()})
    config_path: Path | None = None
    unknown_keys: tuple[str, ...] = ()

    # ------------------------------------------------------------------ derived
    @property
    def root(self) -> Path:
        return Path(self.archive_root)

    @property
    def registry_dir(self) -> Path:
        return self.root / "registry" / "games"

    @property
    def mappings_path(self) -> Path:
        return self.root / "registry" / "mappings.jsonl"

    @property
    def health_dir(self) -> Path:
        return self.root / "health"

    def series_for(self, sport: str) -> str:
        return SERIES_BY_SPORT[sport]

    def to_dict(self) -> dict:
        out = {}
        for f in fields(self):
            v = getattr(self, f.name)
            out[f.name] = str(v) if isinstance(v, Path) else (list(v) if isinstance(v, tuple) else v)
        return out

    def validate(self) -> None:
        if self.ncaab_scope not in ("all", "p5_only"):
            raise ValueError(f"ncaab_scope must be 'all' or 'p5_only', got {self.ncaab_scope!r}")
        bad = [s for s in self.sports if s not in SERIES_BY_SPORT]
        if bad:
            raise ValueError(f"unsupported sports {bad}; supported {sorted(SERIES_BY_SPORT)}")
        if self.kalshi_rest_rps <= 0 or self.kalshi_rest_rps > 5:
            raise ValueError("kalshi_rest_rps must be in (0, 5]; the shared account limit is ~20/s")
        if not self.user_agent or "mozilla" in self.user_agent.lower() or "chrome" in self.user_agent.lower():
            raise ValueError("user_agent must be an honest identifying string, not a browser UA")
        if self.rest_capture_rps <= 0 or self.rest_capture_rps > 3:
            raise ValueError("rest_capture_rps must be in (0, 3]; the shared account limit is ~20/s")
        if self.discovery_days_back < 0 or self.discovery_days_ahead < 0:
            raise ValueError("discovery windows must be >= 0")


_TABLES = ("archive", "discovery", "espn", "kalshi", "rest", "disk", "agent", "http")


def _flatten(raw: dict) -> dict:
    flat: dict = {}
    for k, v in raw.items():
        if k in _TABLES and isinstance(v, dict):
            flat.update(v)
        else:
            flat[k] = v
    return flat


def load_config(path: str | os.PathLike | None = None, *, root: str | os.PathLike | None = None,
                env: dict | None = None) -> ArchiveConfig:
    """Resolve config. Precedence for the root: ``root`` arg > env > TOML ``archive_root`` > default.

    The TOML is ``path`` or ``$MOMENTO_ARCHIVE_CONFIG``; a missing explicit file raises, a
    missing implicit one falls back to defaults.
    """
    env = os.environ if env is None else env
    explicit = path is not None
    cfg_path = Path(path) if path is not None else (Path(env[ENV_CONFIG]) if env.get(ENV_CONFIG) else None)
    raw: dict = {}
    if cfg_path is not None:
        if cfg_path.exists():
            with open(cfg_path, "rb") as fh:
                raw = tomllib.load(fh)
        elif explicit:
            raise FileNotFoundError(f"config file not found: {cfg_path}")
        else:
            cfg_path = None
    flat = _flatten(raw)

    names = {f.name for f in fields(ArchiveConfig)} - {"config_path", "unknown_keys"}
    kwargs: dict = {}
    unknown: list[str] = []
    for k, v in flat.items():
        if k == "archive_root":
            continue
        if k not in names:
            unknown.append(k)
            continue
        if k == "sports":
            v = tuple(str(s).upper() for s in v)
        elif k == "phase_calendar":
            merged = {s: dict(c) for s, c in DEFAULT_PHASE_CALENDAR.items()}
            for sport, cal in dict(v).items():
                merged.setdefault(sport.upper(), {}).update(dict(cal))
            v = merged
        elif k in _NUMERIC:
            v = type(_DEFAULTS[k])(v)
        kwargs[k] = v

    root_val = root or env.get(ENV_ROOT) or flat.get("archive_root") or DEFAULT_ROOT
    kwargs["archive_root"] = Path(str(root_val)).expanduser()
    cfg = ArchiveConfig(**kwargs)
    cfg = replace(cfg, config_path=cfg_path, unknown_keys=tuple(sorted(unknown)))
    cfg.validate()
    return cfg


_DEFAULTS = {f.name: f.default for f in fields(ArchiveConfig) if f.default is not MISSING}
_NUMERIC = {k for k, v in _DEFAULTS.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
