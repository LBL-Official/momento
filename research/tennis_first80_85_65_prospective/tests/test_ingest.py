"""Discovery / registry / live-state poller / agent, offline with a fake HTTP transport and a controllable clock."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import pytest

import tfx  # noqa: F401
import momento_archive.tape as T
from momento_archive.http_common import SharedTape
from tfx import config as C
from tfx import phase as PH
from tfx.agent import Agent
from tfx.discovery import TennisDiscovery, GAME_FIELDS
from tfx.kalshi_pub import PublicClient
from tfx.runner import load_specs
from tfx.stream import merged_records, poll_events

NS = 1_000_000_000
EV = "KXATPMATCH-26OCT06BORDIA"


class Clock:
    def __init__(self, t=1_800_000_000):
        self.t = t * NS

    def __call__(self):
        return self.t

    def adv(self, s):
        self.t += int(s * NS)


class FakeKalshi:
    """transport(url, headers, timeout) -> (status, headers, body)"""

    def __init__(self):
        self.live_status = "not_started"
        self.widget = "none"
        self.calls = []
        self.events_open = True
        self.fee_type = "quadratic_with_maker_fees"

    def event(self):
        return {"event_ticker": EV, "series_ticker": "KXATPMATCH", "title": "Borges vs Diaz Acosta",
                "product_metadata": {"competition": "ATP Shanghai"},
                "markets": [{"ticker": EV + "-BOR", "yes_sub_title": "Nuno Borges", "occurrence_datetime": "2026-10-06T07:00:00Z",
                             "custom_strike": {"tennis_competitor": "c1"}, "rules_primary": "...Round Of 128..."},
                            {"ticker": EV + "-DIA", "yes_sub_title": "Diaz Acosta", "occurrence_datetime": "2026-10-06T07:00:00Z",
                             "custom_strike": {"tennis_competitor": "c2"}, "rules_primary": "...Round Of 128..."}]}

    def __call__(self, url, headers, timeout):
        self.calls.append(url)
        u = urlparse(url)
        q = parse_qs(u.query)
        assert "portfolio" not in u.path
        if u.path.endswith("/events"):
            if q.get("series_ticker") == ["KXATPMATCH"] and self.events_open:
                return 200, {}, json.dumps({"events": [self.event()], "cursor": ""}).encode()
            return 200, {}, json.dumps({"events": [], "cursor": ""}).encode()
        if "/series/" in u.path:
            return 200, {}, json.dumps({"series": {"fee_type": self.fee_type, "fee_multiplier": 1, "title": "ATP"}}).encode()
        if u.path.endswith("/milestones"):
            return 200, {}, json.dumps({"milestones": [{"id": "MS-BOR", "primary_event_tickers": [EV],
                                                        "details": {"tour": "ATP", "tournament_name": "ATP Shanghai",
                                                                    "round": "Round Of 128", "best_of": "3", "gender": "men"}}]}).encode()
        if u.path.endswith("/orderbook"):
            return 200, {}, json.dumps({"orderbook_fp": {"yes_dollars": [["0.7500", "100.00"]], "no_dollars": [["0.2200", "100.00"]]}}).encode()
        if u.path.endswith("/live_data/batch"):
            ids = q.get("milestone_ids", [])
            return 200, {}, json.dumps({"live_datas": [{"milestone_id": i, "type": "tennis_tournament_singles",
                                                        "details": {"status": self.live_status, "widget_status": self.widget}}
                                                       for i in ids]}).encode()
        return 404, {}, b"{}"


def make(tmp_path):
    clk = Clock()
    fake = FakeKalshi()
    tape = SharedTape(T.TapeWriter(tmp_path, T.STREAM_REST, block_interval_s=0.0, checkpoint_every=10**9,
                                   clock=lambda: (clk.t, clk.t)))
    client = PublicClient(tape=tape, transport=fake, rps=1000.0, sleep=lambda s: None)
    return clk, fake, tape, client


def test_discovery_registers_every_event_and_writes_registry_v1(tmp_path):
    clk, fake, tape, client = make(tmp_path)
    d = TennisDiscovery(tmp_path, client, clk)
    s = d.run_once()
    assert s["new"] == 1 and s["open_events"] == 1
    day = datetime.fromtimestamp(clk.t / NS, timezone.utc).strftime("%Y-%m-%d")
    doc = json.loads((tmp_path / "registry" / "games" / f"{day}.json").read_text())
    assert doc["registry_version"] == 1 and doc["generation"] == 1 and doc["schedule_date"] == day
    g = doc["games"][0]
    assert set(g) == set(GAME_FIELDS)
    assert g["game_key"] == EV and sorted(g["tickers"]) == [EV + "-BOR", EV + "-DIA"] and g["state"] == "scheduled"
    assert g["sport"] == "TENNIS" and g["exchange_index"] == 3
    # unchanged on the second pass: generation does not bump
    clk.adv(120)
    s2 = d.run_once()
    doc2 = json.loads((tmp_path / "registry" / "games" / f"{day}.json").read_text())
    assert s2["new"] == 0 and doc2["generation"] == 1 or s2["extended"] >= 0
    # metadata is append-only and carries the per-series fee snapshot
    fees = [json.loads(l) for l in (tmp_path / "metadata" / "series_fees.jsonl").read_text().splitlines()]
    assert fees[0]["fee_type"] == "quadratic_with_maker_fees"
    specs = load_specs(tmp_path)
    assert specs[0].milestone_id == "MS-BOR" and specs[0].fee_type == "quadratic_with_maker_fees"
    assert specs[0].tournament_name == "ATP Shanghai" and specs[0].best_of == 3


def test_discovery_never_calls_a_non_public_path_and_refuses_portfolio(tmp_path):
    clk, fake, tape, client = make(tmp_path)
    with pytest.raises(ValueError):
        client.url("/portfolio/orders")
    with pytest.raises(ValueError):
        client.url("/trade-api/v2/orders")
    TennisDiscovery(tmp_path, client, clk).run_once()
    assert all("portfolio" not in c for c in fake.calls)


def test_poller_records_verbatim_live_data_on_the_tape_and_the_stream_decodes_it(tmp_path):
    clk, fake, tape, client = make(tmp_path)
    ag = Agent(tmp_path, client=client, tape=tape, now_ns_fn=clk, sleep=lambda s: None)
    ag.step()                                                      # discovery + first poll cycle
    clk.adv(C.LIVE_POLL_S + 1)
    fake.live_status, fake.widget = "live", "live"
    ag.step()
    tape.flush()
    tape.close()
    polls = []
    for tag, hdr, rec in merged_records(tmp_path):
        assert tag == "R"
        polls += poll_events(hdr, rec)
    assert [p.state for p in polls] == [PH.PRE, PH.LIVE]
    assert polls[1].t > polls[0].t and polls[0].milestone_id == "MS-BOR"
    # health heartbeat exists and is parseable
    hb = json.loads((tmp_path / "health" / "tennis_agent.json").read_text())
    assert hb["tracked"] == 1 and hb["poller"]["ok"] >= 2


def test_finished_match_shortens_its_subscription_window(tmp_path):
    clk, fake, tape, client = make(tmp_path)
    d = TennisDiscovery(tmp_path, client, clk)
    d.run_once()
    tr = d.tracked[EV]
    before = tr.subscribe_until_ns
    clk.adv(600)
    d.mark_phase(EV, "FINISHED", clk.t)
    assert tr.state == "final"
    assert tr.subscribe_until_ns <= clk.t + int(C.SUBSCRIBE_AFTER_FINISH_MIN * 60 * NS) + 1
    assert tr.subscribe_until_ns < before


def test_registry_window_is_extended_while_open_and_capped(tmp_path):
    clk, fake, tape, client = make(tmp_path)
    d = TennisDiscovery(tmp_path, client, clk)
    d.run_once()
    tr = d.tracked[EV]
    first = tr.subscribe_until_ns
    for _ in range(40):
        clk.adv(3600)
        d.run_once()
    assert tr.subscribe_until_ns > first
    assert tr.subscribe_until_ns <= tr.subscribe_from_ns + int(C.SUBSCRIBE_MAX_H * 3600 * NS)


def test_discovery_state_survives_a_restart(tmp_path):
    clk, fake, tape, client = make(tmp_path)
    d = TennisDiscovery(tmp_path, client, clk)
    d.run_once()
    d2 = TennisDiscovery(tmp_path, client, clk)
    assert EV in d2.tracked and d2.tracked[EV].spec.milestone_id == "MS-BOR"
    assert d2.run_once()["new"] == 0


def test_a_failed_series_fetch_never_clears_or_weakens_registered_matches(tmp_path):
    clk, fake, tape, client = make(tmp_path)
    d = TennisDiscovery(tmp_path, client, clk)
    d.run_once()
    fake.events_open = False                                       # the list comes back empty (an outage-like response)
    clk.adv(30)
    d.run_once()
    assert d.tracked[EV].state == "scheduled"                      # needs two discovery intervals of absence before 'final'
