"""Local feature lab: serves web/ and the feature payload on http://127.0.0.1:3920 (localhost only, read-only).

  python3 research/ncaab_h2_pace/features/serve.py
"""
import http.server
import os
from pathlib import Path

WEB = Path(__file__).parent / "web"
DATA = Path.home() / "MomentoArchive/ncaab/h2pace/features/data.json"
PORT = int(os.environ.get("PORT", "3920"))


class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(WEB), **k)

    def do_GET(self):
        if self.path.split("?")[0] == "/data.json":
            b = DATA.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)
            return
        return super().do_GET()

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
