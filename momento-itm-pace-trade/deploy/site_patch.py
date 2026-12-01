#!/usr/bin/env python3
"""Add the "ITM Pace Trade" button (immediately LEFT of the existing "Pace spread" button) and its /itm-pace-trade proxy rewrites to the strykemachine.com site folder.
usage: python3 deploy/site_patch.py <path to site/strykemachine>      Idempotent; changes nothing else (the button copies the style of the "Pace spread" button)."""
import json, re, sys
from pathlib import Path
site = Path(sys.argv[1]); ORIGIN = "http://116.203.95.242:8082"
for rel in ("public/nba.html", "public/ncaab.html", "public/app/nucleus.html"):
    p = site / rel; s = p.read_text()
    if 'href="/itm-pace-trade/"' in s: continue
    m = re.search(r'<a href="/pace-spread/"( style="[^"]*")>Pace spread</a>', s)
    assert m, f"Pace spread button not found in {rel}"
    p.write_text(s[:m.start()] + f'<a href="/itm-pace-trade/"{m.group(1)}>ITM Pace Trade</a>' + s[m.start():]); print("button added:", rel)
vp = site / "vercel.json"; v = json.loads(vp.read_text())
if not any(r["source"].startswith("/itm-pace-trade") for r in v["rewrites"]):
    new = [{"source": "/itm-pace-trade/", "destination": f"{ORIGIN}/itm/"},
           {"source": "/itm-pace-trade/:path*/", "destination": f"{ORIGIN}/itm/:path*/"},
           {"source": "/itm-pace-trade/:path*", "destination": f"{ORIGIN}/itm/:path*"}]
    i = min(k for k, r in enumerate(v["rewrites"]) if r["source"].startswith("/pace-spread") or r["source"].startswith("/pace-live"))
    v["rewrites"][i:i] = new
    v["redirects"].append({"source": "/itm-pace-trade", "destination": "/itm-pace-trade/", "permanent": False})
    vp.write_text(json.dumps(v, indent=2) + "\n"); print("vercel.json: rewrites + redirect added")
