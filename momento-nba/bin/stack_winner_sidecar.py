#!/usr/bin/env python3
"""Force a sidecar refresh now (the builder does this itself every >10 min): python3 bin/stack_winner_sidecar.py   (needs pandas-free stdlib only)"""
import importlib.util, os, sys
h = os.path.dirname(os.path.abspath(__file__)); sp = importlib.util.spec_from_file_location("swd", os.path.join(h, "stack_winner_data.py")); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
import duckdb
d = duckdb.connect(m.STRYKE, read_only=True); last = str(d.execute("select max(date) from games where season=? and stype='regular' and final", [m.SEASON]).fetchone()[0]); d.close()
print(m.refresh_sidecar(m.SIDECAR, m.SCHEDULE, last, force=True))
