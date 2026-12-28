"""从仓库根目录运行 python -B -m research.demo，打开 http://127.0.0.1:8765/。"""
import argparse
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .flow import catalog, simulate

STATIC = Path(__file__).parent
ASSETS = {"": ("index.html", "text/html"), "style.css": ("style.css", "text/css"),
          "demo.js": ("demo.js", "text/javascript"), "model.svg": ("model.svg", "image/svg+xml")}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # 不记录检索词

    def send(self, data, mime="application/json", status=200):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        host = f"127.0.0.1:{self.server.server_port}"
        return self.headers.get("Host") == host and self.headers.get("Origin", "http://" + host) == "http://" + host

    def do_GET(self):
        if not self.local():
            return self.send({}, status=403)
        url = urlsplit(self.path)
        if url.path == "/api/catalog":
            query = parse_qs(url.query).get("q", ["星舟"])[0]
            return self.send([asdict(m) for m in catalog(query[:80])])
        asset = ASSETS.get(url.path.removeprefix("/"))
        if not asset:
            return self.send({}, status=404)
        self.send((STATIC / asset[0]).read_bytes(), asset[1])

    def do_POST(self):
        if not self.local():
            return self.send({}, status=403)
        if self.path != "/api/replay":
            return self.send({}, status=404)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 96000 or self.headers.get_content_type() != "application/json":
                return self.send({}, status=400)
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict) or set(body) != {"code", "new", "used", "actions"}:
                return self.send({}, status=400)
        except (ValueError, RecursionError):
            return self.send({}, status=400)
        try:
            result = simulate(**body)
        except ValueError as error:
            return self.send({"error": str(error)}, status=400)
        self.send(result)


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--port", type=int, default=8765)
    with ThreadingHTTPServer(("127.0.0.1", args.parse_args().port), Handler) as server:
        print(f"HobbyRadar   http://127.0.0.1:{server.server_port}/   Ctrl+C to stop", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
