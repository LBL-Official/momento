"""Static server for a built folder (127.0.0.1 only, no-cache). Files only: no API, no orders.
   python serve.py [public|private] [--port 3791]"""
import functools, http.server, sys
from pathlib import Path
class H(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-cache"); super().end_headers()
    def log_message(self, *a): pass
if __name__ == "__main__":
    layer = next((a for a in sys.argv[1:] if a in ("public", "private")), "private")
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 3791
    d = str(Path(__file__).resolve().parent / "dist" / layer)
    print(f"serving {d} on http://127.0.0.1:{port}")
    http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(H, directory=d)).serve_forever()
