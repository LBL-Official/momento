import tempfile
import unittest
from pathlib import Path

from ncaab.injuries import store, vocab
from ncaab.injuries.names import Resolver
from ncaab.injuries.sources import covers, rotowire_bsky
from ncaab.injuries import hook

PAGE = """<a id="Alabama"></a><section><table><tbody><tr><td class="covers-CoversSeasonInjuries-teamLogoColumn"></td><td class="covers-CoversSeasonInjuries-teamNameColumn">
<div class="covers-CoversMatchups-teamName"><a class="covers-CoversMatchups-imgLink" href="/x/alabama">Alabama<br><span>Crimson Tide</span></a></div></td></tr></tbody></table>
<table><tbody>{rows}</tbody></table></section>"""
ROW = ("<tr><td><a href='/p/{pid}/k-bristow' class='player-link' rel='nofollow'> K.   Bristow </a></td><td>F</td><td><b>{st}</b><br>( Tue, Dec 1)</td><td></td></tr>"
       "<tr class=\"collapse\"><td colspan=\"4\"><div class=\"col-xs-12 covers-CoversMatchups-injuryCopy\"> Bristow is hurt. </div></td></tr>")
T0 = 1_000 * 3_600 * 10**9


def res():
    return Resolver({"333": "Alabama Crimson Tide"}, [("333", "9", "Keitenn Bristow"), ("333", "10", "London Jemison")])


def page(*sts):
    return (PAGE.format(rows="".join(ROW.format(pid=100 + i, st=s) for i, s in enumerate(sts))) * 1).encode()


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.con = store.connect(Path(self.d.name) / "i.sqlite")

    def test_vocab(self):
        self.assertEqual(vocab.classify("Ruled out Wednesday")[0], "OUT")
        self.assertEqual(vocab.classify("Questionable vs. MSU")[0], "QUESTIONABLE")
        self.assertEqual(vocab.classify("Officially available vs. Virginia")[0], "PROBABLE")
        self.assertEqual(vocab.classify("Scores 27 Wednesday"), ("UNKNOWN", "other"))
        self.assertEqual(vocab.covers_status("Questionable - Lower Body"), ("QUESTIONABLE", "Lower Body"))

    def test_covers_parse_map_dedupe_clear(self):
        r = res()
        covers.ingest(self.con, r, page("Questionable - Foot"), T0, None)
        self.assertEqual(self.con.execute("SELECT athlete_id,status FROM revisions").fetchall()[0][:], ("9", "QUESTIONABLE"))
        out = covers.ingest(self.con, r, page("Questionable - Foot"), T0 + 5 * 10**9, None)       # identical page: nothing new
        self.assertEqual(out["new_revisions"], 0)
        covers.ingest(self.con, r, page("Out - Foot"), T0 + 10 * 10**9, None)                    # changed revision kept
        self.assertEqual([x[0] for x in self.con.execute("SELECT status FROM revisions ORDER BY id")], ["QUESTIONABLE", "OUT"])
        covers.ingest(self.con, r, b"<a id=x></a>", T0 + 20 * 10**9, None)                      # player removed -> CLEARED
        self.assertEqual(self.con.execute("SELECT status FROM revisions ORDER BY id DESC LIMIT 1").fetchone()[0], "CLEARED")

    def test_pit_reader(self):
        r = res()
        covers.ingest(self.con, r, page("Out - Foot"), T0, None)
        covers.ingest(self.con, r, b"<a id=x></a>", T0 + 100, None)
        # strictly before: a tip at exactly receive time must NOT see the revision
        self.assertIsNone(store.status_asof(self.con, "9", T0))
        self.assertEqual(store.status_asof(self.con, "9", T0 + 50)["status"], "OUT")
        self.assertIsNone(store.status_asof(self.con, "9", T0 + 101))                          # cleared before this tip
        # an event row received after the tip is invisible
        store.add_revision(self.con, source="rotowire_bsky", skey="a", athlete_id="10", status="OUT", receive_ts_ns=T0 + 500)
        self.assertIsNone(store.status_asof(self.con, "10", T0 + 400))
        self.assertEqual(store.status_asof(self.con, "10", T0 + 501)["status"], "OUT")
        # event expires after max_age_h
        self.assertIsNone(store.status_asof(self.con, "10", T0 + 500 + int(73 * 3.6e12)))

    def test_bsky_ingest_and_skip(self):
        d = {"feed": [{"post": {"uri": "u1", "record": {"createdAt": "2026-12-02T14:58:00-08:00", "text": "Keitenn Bristow: Questionable vs. MSU   More Details 👉 https://x/y"}}},
                      {"post": {"uri": "u2", "record": {"createdAt": "2026-12-02T14:59:00-08:00", "text": "London Jemison: Scores 27 Wednesday   More Details 👉 https://x/z"}}}]}
        out = rotowire_bsky.ingest(self.con, res(), d, T0, None, backfill=1)
        self.assertEqual((out["new_revisions"], out["skipped_non_status"]), (1, 1))
        row = self.con.execute("SELECT * FROM revisions").fetchone()
        self.assertEqual((row["athlete_id"], row["status"], row["receive_ts_ns"] == row["publish_ts_ns"]), ("9", "QUESTIONABLE", True))
        self.assertEqual(rotowire_bsky.ingest(self.con, res(), d, T0, None, backfill=1)["new_revisions"], 0)

    def test_hook_table(self):
        self.assertIn("out", hook.STATUS_TABLE)
        self.assertLess(hook.STATUS_TABLE["out"], 0.1)
        self.assertIsNone(hook.status_to_p_plays("doubtful"))        # n too small to calibrate
        store.add_revision(self.con, source="rotowire_bsky", skey="a", athlete_id="9", status="OUT", receive_ts_ns=T0)
        self.assertEqual(hook.p_plays_from_listing("9", T0 + 10, con=self.con), hook.STATUS_TABLE["out"])
        self.assertIsNone(hook.p_plays_from_listing("9", T0, con=self.con))


if __name__ == "__main__":
    unittest.main()
