#!/usr/bin/env python3
"""hz-1 job: extract KXNBATOTAL trade prints for the 2026-27 NBA games from the Storage Box's cold tape (read-only), for the pace-spread fill lab.

Runs ONLY between 03:00 and 14:00 UTC (outside the slates), niced and capped by its systemd unit, and pauses while the 1-minute load is above 3.8.
Resumable: one output file per segment; a finished segment is never redone. Writes /var/lib/momento/gap-trades/nba_totals_trades.parquet when every day is done and
then stops its own timer. Reads: scp from the box (Hetzner internal traffic, no AWS). Writes only under /var/lib/momento/gap-trades and /var/tmp/gap-trades.
Input /opt/momento-gap/windows.json: {"days": ["2026-11-05", ...], "windows": [[start_ns, end_ns], ...]} (merged game windows, UTC)."""
import json, os, struct, subprocess, sys, time
from datetime import datetime, timezone
sys.path[:0] = ["/opt/momento-archive-scratch/python", "/opt/momento-repack"]
from momento_archive import tape as T
import cold

CFG = json.load(open("/opt/momento-gap/windows.json"))
WIN = CFG["windows"]; DAYS = CFG["days"]
OUT = "/var/lib/momento/gap-trades"; WORK = "/var/tmp/gap-trades"
BOX = "u705275-sub1@u705275.your-storagebox.de"; BASE = "kalshi-archive/2026-27/tape/kalshi"
SSH = ["-P", "23", "-i", "/etc/momento/box/id_ed25519", "-o", "BatchMode=yes", "-o", "UserKnownHostsFile=/etc/momento/box/known_hosts-scratch", "-o", "ConnectTimeout=20"]
TEST = os.environ.get("GAP_TEST") == "1"; MAXSEG = int(os.environ.get("GAP_MAX_SEGMENTS", "0"))
LO, HI = min(w[0] for w in WIN), max(w[1] for w in WIN)


def in_quiet_window():
    return TEST or 3 <= datetime.now(timezone.utc).hour < 14


def wait_ok():
    while True:
        if not in_quiet_window():
            print("outside 03-14Z window: stopping for tonight", flush=True); sys.exit(0)
        if float(open("/proc/loadavg").read().split()[0]) <= 3.8:
            return
        time.sleep(30)


def box_ls(day):
    p = subprocess.run(["sftp", *SSH, BOX], input=f"ls {BASE}/{day}\n", capture_output=True, text=True, timeout=120)
    return sorted(x.split("/")[-1] for x in p.stdout.split() if x.endswith(".mkc"))


def header_created_ns(data):
    hl = struct.unpack_from("<I", data, 60)[0]
    return T.parse_header(data[64:64 + hl]).created_wall_ns


def overlaps(t0, t1):
    return any(t0 < b and t1 > a for a, b in WIN)


def main():
    os.makedirs(OUT, exist_ok=True); os.makedirs(WORK, exist_ok=True)
    done_n = 0
    for day in DAYS:
        if os.path.exists(f"{OUT}/{day}.done"): continue
        segs = box_ls(day)
        for name in segs:
            out = f"{OUT}/{day}_{name}.jsonl"
            if os.path.exists(out): continue
            wait_ok()
            local = f"{WORK}/{name}"
            r = subprocess.run(["scp", "-q", *SSH, f"{BOX}:{BASE}/{day}/{name}", local], capture_output=True, text=True, timeout=600)
            if r.returncode != 0: print("scp failed", name, r.stderr[:200], flush=True); continue
            data = open(local, "rb").read()
            os.remove(local)
            created = header_created_ns(data)
            rows = []
            if created <= HI and created + 3600 * 10**9 >= LO:                 # segments are minutes long; skip the ones that cannot touch a game window
                for blk in cold.iter_blocks(data):
                    for rec in T.parse_records(blk):
                        p = rec.payload
                        if b'"type":"trade"' in p and b"KXNBATOTAL-" in p and overlaps(rec.wall_ns, rec.wall_ns + 1):
                            m = json.loads(p)["msg"]
                            rows.append([m["market_ticker"], rec.wall_ns, m.get("yes_price_dollars"), m.get("no_price_dollars"), m.get("count_fp"), m.get("taker_side"), m.get("trade_id"), bool(m.get("is_block_trade"))])
            with open(out + ".tmp", "w") as f:
                for x in rows: f.write(json.dumps(x) + "\n")
            os.rename(out + ".tmp", out); done_n += 1
            if done_n % 25 == 0: print(day, name, done_n, "segments done", flush=True)
            if MAXSEG and done_n >= MAXSEG: print("test limit reached", flush=True); return
        open(f"{OUT}/{day}.done", "w").close(); print("day done", day, flush=True)
    # all days done: merge to parquet and stop the timer
    import glob, pyarrow as pa, pyarrow.parquet as pq
    rows = []
    for f in sorted(glob.glob(f"{OUT}/*.jsonl")):
        rows += [json.loads(l) for l in open(f)]
    cols = list(zip(*rows)) if rows else [[]] * 8
    names = ["ticker", "wall_ns", "yes_price", "no_price", "count", "taker_side", "trade_id", "is_block"]
    pq.write_table(pa.table({n: list(c) for n, c in zip(names, cols)}), f"{OUT}/nba_totals_trades.parquet")
    print("merged", len(rows), "trades", flush=True)
    subprocess.run(["systemctl", "stop", "momento-gap-trades.timer"], check=False)


if __name__ == "__main__":
    main()
