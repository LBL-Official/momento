"""Static server for web/ (127.0.0.1 only). no-cache so a rebuilt page/pack is never stale. Serves files only: no API, no orders."""
import http.server, sys, functools
from pathlib import Path
class H(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-cache"); super().end_headers()
    def log_message(self, *a): pass
if __name__ == "__main__":
    web = str(Path(__file__).resolve().parent / "web")
    http.server.ThreadingHTTPServer(("127.0.0.1", 3781), functools.partial(H, directory=web)).serve_forever()
