#!/usr/bin/env python3
"""Add the "Live pace spread" button and the /pace-live proxy rewrites to the strykemachine.com site folder (site/strykemachine). Idempotent; changes nothing else.
usage: python3 deploy/site_patch.py <path to site/strykemachine>
The button copies the style of the existing "Pace spread" button and sits to its left (the layout is otherwise untouched)."""
import json, re, sys
from pathlib import Path
site = Path(sys.argv[1])
ORIGIN = "http://116.203.95.242:8082"
for rel in ("public/nba.html", "public/ncaab.html", "public/app/nucleus.html"):
    p = site / rel; s = p.read_text()
    if 'href="/pace-live/"' in s: continue
    m = re.search(r'<a href="/pace-spread/"( style="[^"]*")>Pace spread</a>', s)
    assert m, f"Pace spread button not found in {rel}"
    btn = f'<a href="/pace-live/"{m.group(1)}>Live pace spread</a>'
    p.write_text(s[:m.start()] + btn + s[m.start():]); print("button added:", rel)
vp = site / "vercel.json"; v = json.loads(vp.read_text())
if not any(r["source"].startswith("/pace-live") for r in v["rewrites"]):
    new = [{"source": "/pace-live/", "destination": f"{ORIGIN}/live/"},
           {"source": "/pace-live/:path*/", "destination": f"{ORIGIN}/live/:path*/"},
           {"source": "/pace-live/:path*", "destination": f"{ORIGIN}/live/:path*"}]
    i = max(k for k, r in enumerate(v["rewrites"]) if r["source"].startswith("/pace-spread")) + 1
    v["rewrites"][i:i] = new
    v["redirects"].append({"source": "/pace-live", "destination": "/pace-live/", "permanent": False})
    vp.write_text(json.dumps(v, indent=2) + "\n"); print("vercel.json: rewrites + redirect added")
