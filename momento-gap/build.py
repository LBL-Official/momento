"""Build the static app.   python build.py public|private [--out DIR]

full    -> dist/full/     the deployable site: like private (order-book layer + both packs) but without the red "do not publish" banner. Deployed to hz-1 by deploy/hz1/deploy.sh.
public  -> dist/public/   core.js + export/pack_public_<league>.json for each league. No market code, no market fields, no market text.
private -> dist/private/  adds market.js and the private packs (read from ~/MomentoArchive/gap/private, never from the repo).
Neither is deployed by this script. dist/ is git-ignored.
"""
import json, re, shutil, sys
from pathlib import Path
import gap_lib as L

HERE = L.HERE
LEAGUES = ["ncaab", "nba"]
FORBIDDEN = ["kalshi", "ladder", "no_bid", "no_ask", "strike", "implied", "pre_total", "mkt_", "spread_med", "entry_c", "pnl_settle", "ticker", "kxncaamb",
             "market median", "market gap", "market_", "order book", "order-book", "orderbook", "fill basis", "maker fee", "taker fee"]
PUBLIC_KEYS = {"meta", "games", "results", "version", "data_through", "games_total", "games_with_box", "machine", "inputs", "split", "layer", "package", "kernel", "contract", "rules", "maturity",
               "config", "grid", "n_configs", "selected_on", "best", "DEV", "EVAL", "ratio", "w", "K", "crps", "bias", "rmse", "mean_var", "resid_var", "n", "sigma"}


def strip_private(html: str) -> str:
    return re.sub(r"<!--PRIVATE_START-->.*?<!--PRIVATE_END-->", "", html, flags=re.S)


def build(layer: str, out: Path | None = None) -> Path:
    full = layer == "full"
    layer_name = layer
    layer = "private" if full else layer
    out = Path(out) if out else HERE / "dist" / layer_name
    if out.exists():
        shutil.rmtree(out)
    for lg in LEAGUES:
        (out / "data" / lg).mkdir(parents=True)
    html = (HERE / "web/index.html").read_text()
    html = html.replace("<script src=\"core.js\"></script>", f"<script>window.GAP_LAYER='{layer}';{"window.GAP_FULL=true;window.GAP_TAG='ORDER BOOK + MODEL';" if full else ''}</script>\n<script src=\"core.js\"></script>")
    if layer == "public":
        html = strip_private(html)
    else:
        if full:
            html = re.sub(r'<!--PRIVATE_START--><div id="privbanner">.*?</div><!--PRIVATE_END-->', "", html, flags=re.S)
        html = html.replace("<!--PRIVATE_START-->", "").replace("<!--PRIVATE_END-->", "")
        shutil.copy(HERE / "web/market.js", out / "market.js")
        for lg in LEAGUES:
            pp = L.ARCHIVE / f"private/pack_private_{lg}.json"
            if not pp.exists():
                raise SystemExit(f"private pack missing: {pp} (run build_packs.py {lg})")
            shutil.copy(pp, out / "data" / lg / "pack_private.json")
    (out / "index.html").write_text(html)
    for f in ("core.js", "style.css", "logo.png"):
        shutil.copy(HERE / "web" / f, out / f)
    for lg in LEAGUES:
        shutil.copy(HERE / f"export/pack_public_{lg}.json", out / "data" / lg / "pack_public.json")
    (out / "BUILD.json").write_text(json.dumps({"layer": layer_name, "leagues": LEAGUES, "version": json.loads((HERE / "export/pack_public_ncaab.json").read_text())["meta"]["version"]}))
    return out


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a or a[0] not in ("public", "private", "full"):
        raise SystemExit(__doc__)
    o = build(a[0], a[a.index("--out") + 1] if "--out" in a else None)
    print("built", o)
