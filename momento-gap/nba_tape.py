"""NBA market timeline from the ORDER BOOK (PRIVATE): the archive's tick-level top-of-book for the KXNBATOTAL ladder (S3 normalized/topbook).

  python nba_tape.py plan            # list the S3 files per slate day and the estimated bytes (footer reads only, no data pulled)
  python nba_tape.py pull [--days N] # DuckDB reads ONLY ticker, wall_ns, best bid/ask, trust of the hour files covering the games; caches KXNBATOTAL rows locally
  python nba_tape.py build           # builds ~/MomentoArchive/gap/private/nba_tl.json (same record shape as the NCAAB layer) from the local cache

Read-only on S3 (GET / LIST). The cache and the output are Kalshi-derived: never committed, never published.
Cost control: one query per UTC (date, hour) file; each file is read once, the 4-5 needed columns only (about 27% of the bytes).
"""
import json, math, os, subprocess, sys
import numpy as np, pandas as pd
import gap_lib as L

B = "s3://momento-paper-artifacts-895492487332/kalshi-archive/2026-27/normalized/topbook"
CACHE = L.ARCHIVE / "nba_tape"
MON = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
E = list(range(0, 49))


def suffix(d, away, home):
    y, m, dd = d.split("-")
    return f"{y[2:]}{MON[int(m) - 1]}{dd}{away}{home}"


def games():
    D = pd.read_parquet(L.ARCHIVE / "nba_states.parquet"); D = D[D.season == "2026-27"].reset_index(drop=True)
    tg = json.loads((L.ARCHIVE / "nba_tgrid.json").read_text())
    ev = json.loads((L.ARCHIVE / "nba_events.json").read_text())
    out = []
    for g in D.itertuples():
        et = "KXNBATOTAL-" + suffix(g.date, g.away, g.home)
        t = tg.get(g.id)
        if et in ev and t and t[0] and t[48]:
            out.append(dict(id=g.id, date=g.date, et=et, t=t, mk=ev[et], H1=g.H1, final=g.final_total))
    return out


def utc_hours(g):
    """(utc date, hour) partitions covering [t0 - 2 min, t48 + 3 min]."""
    import datetime as dt
    a, b = g["t"][0] - 120, g["t"][48] + 180
    out, x = set(), a
    while x <= b + 3600:
        d = dt.datetime.fromtimestamp(x, dt.timezone.utc); out.add((d.date().isoformat(), d.hour)); x += 3600
    return sorted(out)


def plan():
    import pyarrow.fs as pafs, pyarrow.parquet as pq
    G = games(); need = sorted({h for g in G for h in utc_hours(g)})
    print(len(G), "games;", len(need), "(date, hour) partitions")
    fs = pafs.S3FileSystem(region="us-east-1"); tot = sel = 0
    cols = {"ticker", "wall_ns", "best_bid_e4", "best_ask_e4", "trust"}
    for d, h in need:
        pre = f"{B.replace('s3://', '')}/date={d}/hour={h:02d}/"
        for fi in fs.get_file_info(pafs.FileSelector(pre, allow_not_found=True)):
            md = pq.ParquetFile(fi.path, filesystem=fs).metadata
            for i in range(md.num_row_groups):
                for j in range(md.row_group(i).num_columns):
                    c = md.row_group(i).column(j); tot += c.total_compressed_size; sel += c.total_compressed_size if c.path_in_schema in cols else 0
    print(f"files total {tot / 1e9:.1f} GB, selected columns {sel / 1e9:.1f} GB (~${sel / 1e9 * 0.09:.2f} egress at $0.09/GB)")


def pull(days=None):
    import duckdb
    G = games(); need = sorted({h for g in G for h in utc_hours(g)})
    if days: need = need[: days * 12]
    CACHE.mkdir(parents=True, exist_ok=True)
    c = duckdb.connect(); c.execute("install httpfs; load httpfs;"); c.execute("CREATE SECRET (TYPE S3, PROVIDER CREDENTIAL_CHAIN)")
    for d, h in need:
        out = CACHE / f"{d}_{h:02d}.parquet"
        if out.exists(): continue
        u = f"{B}/date={d}/hour={h:02d}/*.parquet"
        try:
          c.execute(f"copy (select ticker, wall_ns, best_bid_e4, best_ask_e4 from read_parquet('{u}') where ticker like 'KXNBATOTAL-%' and trust = 'TRUSTED' order by ticker, wall_ns) to '{out}.tmp' (format parquet)")
        except duckdb.IOException:                       # no archive data for that hour (e.g. the 2026-10-27 outage)
            pd.DataFrame({"ticker": [], "wall_ns": [], "best_bid_e4": [], "best_ask_e4": []}).to_parquet(f"{out}.tmp"); print("no data", d, h, flush=True)
        os.rename(f"{out}.tmp", out); print("pulled", d, h, out.stat().st_size // 1024, "KB", flush=True)


def median_sd(Ks, pover):
    o = np.argsort(Ks); K = np.array(Ks)[o]; p = np.minimum.accumulate(np.array(pover)[o])
    def at(q):
        for i in range(len(K) - 1):
            if p[i] >= q >= p[i + 1] and p[i] > p[i + 1]:
                return K[i] + (p[i] - q) / (p[i] - p[i + 1]) * (K[i + 1] - K[i])
        return float("nan")
    I = at(0.5); k16, k84 = at(0.16), at(0.84)
    return I, ((k16 - k84) / 2 if np.isfinite(k16) and np.isfinite(k84) else float("nan"))


def fee_c(p, n=100):
    return math.ceil(round(0.0175 * n * p * (1 - p) * 100, 6)) / n if 0 < p < 1 else 0.0


def game_ticks(c, g):
    """This game's KXNBATOTAL top-of-book ticks from the local cache (DuckDB, ticker-prefix filter): NO bid = 100 - YES ask, NO ask = 100 - YES bid (cents)."""
    files = [str(CACHE / f"{d}_{h:02d}.parquet") for d, h in utc_hours(g) if (CACHE / f"{d}_{h:02d}.parquet").exists() and (CACHE / f"{d}_{h:02d}.parquet").stat().st_size > 3000]   # skip the empty no-data markers
    if not files: return {}
    suf = g["et"].replace("KXNBATOTAL-", "")
    lst = "[" + ",".join("'" + f + "'" for f in files) + "]"
    df = c.execute(f"select ticker, wall_ns / 1e9 as t, 100 - best_ask_e4 / 100.0 as nb, 100 - best_bid_e4 / 100.0 as na from read_parquet({lst}) "
                   "where ticker like ? and wall_ns between ? and ? order by ticker, wall_ns", [f"KXNBATOTAL-{suf}-%", int((g["t"][0] - 120) * 1e9), int((g["t"][48] + 180) * 1e9)]).df()
    return {k: v for k, v in df.groupby("ticker")}


def build():
    import duckdb
    G = games(); c = duckdb.connect()
    scores = json.loads((L.ARCHIVE / "nba_scores.json").read_text())
    marks = L.LEAGUES["nba"]["marks"]; tm = 48
    out = {}
    for gi, g in enumerate(G):
        by = game_ticks(c, g)
        sc = scores[g["id"]]; tgr = g["t"]; tl_nb, tl_na, Ks, wins = [], [], [], []
        for m in sorted(g["mk"], key=lambda x: x["strike"] or 0):
            q = by.get(m["ticker"])
            if q is None or m["strike"] is None or m["result"] not in ("yes", "no"): continue
            ts = q.t.values; nb = q.nb.values; na = q.na.values; rb, ra = [], []
            valid = ~(np.isnan(nb) | np.isnan(na)) & (na > nb) & (nb >= 0) & (na <= 100)
            vidx = np.nonzero(valid)[0]
            for t in tgr:
                if t is None: rb.append(None); ra.append(None); continue
                i = int(np.searchsorted(ts, t, side="right")) - 1
                j = i if (i >= 0 and valid[i]) else (int(vidx[np.searchsorted(vidx, max(i, 0))]) if np.searchsorted(vidx, max(i, 0)) < len(vidx) else -1)
                if j >= 0 and ts[j] <= t + 60 and (j != i or t - ts[j] <= 600):
                    rb.append(round(float(nb[j]), 1)); ra.append(round(float(na[j]), 1))
                else:
                    rb.append(None); ra.append(None)
            if all(v is None for v in rb): continue             # every total strike that was ever two-sided is kept (nothing held back)
            Ks.append(float(m["strike"])); tl_nb.append(rb); tl_na.append(ra); wins.append(int(m["result"] == "no"))
        if len(Ks) < 5: continue
        if gi % 20 == 0: print(gi, g["id"], len(Ks), flush=True)
        I, sd, spr = [], [], []
        for e in E:
            ok = [(K, b[e], a[e]) for K, b, a in zip(Ks, tl_nb, tl_na) if b[e] is not None and a[e] is not None]
            if len(ok) >= 4:
                i_, s_ = median_sd([x[0] for x in ok], [1 - (x[1] + x[2]) / 200 for x in ok])
                I.append(None if not np.isfinite(i_) else round(float(i_), 2)); sd.append(None if not np.isfinite(s_) else round(float(s_), 2))
            else: I.append(None); sd.append(None)
            sp = [x[2] - x[1] for x in ok]; spr.append(round(float(np.median(sp)), 1) if sp else None)
        if I[24] is None: continue
        lad = []
        for K, b, a, w in zip(Ks, tl_nb, tl_na, wins):
            if b[24] is None: continue                         # the half ladder (fill P&L) uses the strikes two-sided at the half
            nbh, nah = b[24], a[24]; ent = nbh; fee = fee_c(ent / 100)
            lad.append([K, int(round(nbh)), int(round(nah)), w, round(100 * w - ent - fee, 2), round(fee, 2)] + [b[tm - m] for m in marks])
        gp = {}
        for m in marks:
            e = tm - m; S = sc[e]
            if I[e] is not None and S: gp[m] = [S, I[e], round(((I[e] - S) / m) / (S / e) - 1, 4)]
        out[g["id"]] = dict(ev=g["et"].replace("KXNBATOTAL-", ""), I=I[24], sd=sd[24], pre=None, g=round(I[24] / g["H1"] - 2, 4), spr=spr[24], band="", lad=lad, gp=gp or None,
                            tl=dict(K=Ks, nb=tl_nb, na=tl_na, I=I, sd=sd, spr=spr))
    (L.ARCHIVE / "private").mkdir(exist_ok=True)
    (L.ARCHIVE / "private/nba_tl.json").write_text(json.dumps(out, separators=(",", ":")))
    print(len(out), "games with an order-book ladder at the half")


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "plan": plan()
    elif cmd == "pull": pull(int(sys.argv[sys.argv.index("--days") + 1]) if "--days" in sys.argv else None)
    elif cmd == "build": build()
