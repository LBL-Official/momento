"""The 30 franchises: NBA team id, tricode, conference, division, colors.

Colors are the clubs' published primary / secondary; `accent` is the one that reads on charcoal (#121212) and is
what the UI uses for the team tint. Ids match the liveData feed (teamId) and cdn.nba.com logo paths."""
from __future__ import annotations

TEAMS: list[dict] = [
    # East / Atlantic
    dict(id=1610612738, tri="BOS", city="Boston", name="Celtics", conf="East", div="Atlantic", primary="#007A33", secondary="#BA9653", accent="#1FB26A"),
    dict(id=1610612751, tri="BKN", city="Brooklyn", name="Nets", conf="East", div="Atlantic", primary="#000000", secondary="#FFFFFF", accent="#B8B8B8"),
    dict(id=1610612752, tri="NYK", city="New York", name="Knicks", conf="East", div="Atlantic", primary="#006BB6", secondary="#F58426", accent="#F58426"),
    dict(id=1610612755, tri="PHI", city="Philadelphia", name="76ers", conf="East", div="Atlantic", primary="#006BB6", secondary="#ED174C", accent="#3B8FD6"),
    dict(id=1610612761, tri="TOR", city="Toronto", name="Raptors", conf="East", div="Atlantic", primary="#CE1141", secondary="#000000", accent="#E8365E"),
    # East / Central
    dict(id=1610612741, tri="CHI", city="Chicago", name="Bulls", conf="East", div="Central", primary="#CE1141", secondary="#000000", accent="#E8365E"),
    dict(id=1610612739, tri="CLE", city="Cleveland", name="Cavaliers", conf="East", div="Central", primary="#860038", secondary="#FDBB30", accent="#FDBB30"),
    dict(id=1610612765, tri="DET", city="Detroit", name="Pistons", conf="East", div="Central", primary="#C8102E", secondary="#1D42BA", accent="#E8365E"),
    dict(id=1610612754, tri="IND", city="Indiana", name="Pacers", conf="East", div="Central", primary="#002D62", secondary="#FDBB30", accent="#FDBB30"),
    dict(id=1610612749, tri="MIL", city="Milwaukee", name="Bucks", conf="East", div="Central", primary="#00471B", secondary="#EEE1C6", accent="#2E9E52"),
    # East / Southeast
    dict(id=1610612737, tri="ATL", city="Atlanta", name="Hawks", conf="East", div="Southeast", primary="#C8102E", secondary="#FDB927", accent="#E8365E"),
    dict(id=1610612766, tri="CHA", city="Charlotte", name="Hornets", conf="East", div="Southeast", primary="#1D1160", secondary="#00788C", accent="#1FB0C8"),
    dict(id=1610612748, tri="MIA", city="Miami", name="Heat", conf="East", div="Southeast", primary="#98002E", secondary="#F9A01B", accent="#F9A01B"),
    dict(id=1610612753, tri="ORL", city="Orlando", name="Magic", conf="East", div="Southeast", primary="#0077C0", secondary="#C4CED4", accent="#2D9BE0"),
    dict(id=1610612764, tri="WAS", city="Washington", name="Wizards", conf="East", div="Southeast", primary="#002B5C", secondary="#E31837", accent="#E8365E"),
    # West / Northwest
    dict(id=1610612743, tri="DEN", city="Denver", name="Nuggets", conf="West", div="Northwest", primary="#0E2240", secondary="#FEC524", accent="#FEC524"),
    dict(id=1610612750, tri="MIN", city="Minnesota", name="Timberwolves", conf="West", div="Northwest", primary="#0C2340", secondary="#236192", accent="#78BE20"),
    dict(id=1610612760, tri="OKC", city="Oklahoma City", name="Thunder", conf="West", div="Northwest", primary="#007AC1", secondary="#EF3B24", accent="#1E98E0"),
    dict(id=1610612757, tri="POR", city="Portland", name="Trail Blazers", conf="West", div="Northwest", primary="#E03A3E", secondary="#000000", accent="#E8484C"),
    dict(id=1610612762, tri="UTA", city="Utah", name="Jazz", conf="West", div="Northwest", primary="#002B5C", secondary="#F9A01B", accent="#F9A01B"),
    # West / Pacific
    dict(id=1610612744, tri="GSW", city="Golden State", name="Warriors", conf="West", div="Pacific", primary="#1D428A", secondary="#FFC72C", accent="#FFC72C"),
    dict(id=1610612746, tri="LAC", city="LA", name="Clippers", conf="West", div="Pacific", primary="#C8102E", secondary="#1D428A", accent="#E8365E"),
    dict(id=1610612747, tri="LAL", city="Los Angeles", name="Lakers", conf="West", div="Pacific", primary="#552583", secondary="#FDB927", accent="#FDB927"),
    dict(id=1610612756, tri="PHX", city="Phoenix", name="Suns", conf="West", div="Pacific", primary="#1D1160", secondary="#E56020", accent="#E56020"),
    dict(id=1610612758, tri="SAC", city="Sacramento", name="Kings", conf="West", div="Pacific", primary="#5A2D81", secondary="#63727A", accent="#9A6BC7"),
    # West / Southwest
    dict(id=1610612742, tri="DAL", city="Dallas", name="Mavericks", conf="West", div="Southwest", primary="#00538C", secondary="#B8C4CA", accent="#2E8AD6"),
    dict(id=1610612745, tri="HOU", city="Houston", name="Rockets", conf="West", div="Southwest", primary="#CE1141", secondary="#C4CED4", accent="#E8365E"),
    dict(id=1610612763, tri="MEM", city="Memphis", name="Grizzlies", conf="West", div="Southwest", primary="#5D76A9", secondary="#12173F", accent="#7D93C7"),
    dict(id=1610612740, tri="NOP", city="New Orleans", name="Pelicans", conf="West", div="Southwest", primary="#0C2340", secondary="#C8102E", accent="#C9A35A"),
    dict(id=1610612759, tri="SAS", city="San Antonio", name="Spurs", conf="West", div="Southwest", primary="#C4CED4", secondary="#000000", accent="#C4CED4"),
]
BY_TRI = {t["tri"]: t for t in TEAMS}
BY_ID = {t["id"]: t for t in TEAMS}
DIVISIONS = [("East", "Atlantic"), ("East", "Central"), ("East", "Southeast"),
             ("West", "Northwest"), ("West", "Pacific"), ("West", "Southwest")]
ALIASES = {"NY": "NYK", "GS": "GSW", "SA": "SAS", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX"}


def tri(x: str | int | None) -> str | None:
    if x is None:
        return None
    if isinstance(x, int) or str(x).isdigit():
        t = BY_ID.get(int(x))
        return t["tri"] if t else None
    s = str(x).upper()
    return ALIASES.get(s, s) if ALIASES.get(s, s) in BY_TRI else None


def league_nav() -> list[dict]:
    out = []
    for conf, div in DIVISIONS:
        out.append({"conference": conf, "division": div,
                    "teams": [t for t in TEAMS if t["conf"] == conf and t["div"] == div]})
    return out
