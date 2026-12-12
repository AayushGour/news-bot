#!/usr/bin/env python3
"""Path-prefix proxy: prepend /<bucket> and forward to the local SeaweedFS S3.
cloudflared quick tunnels ignore the path in --url, so the public URL shape
{origin}/items/<id>/file must be rewritten to the bucket path the store serves.
Stdlib only. GET/HEAD (Instagram fetches media by GET)."""

import http.server
import socketserver
import urllib.request
import urllib.error
import os

UPSTREAM = os.environ.get("MEDIAPROXY_UPSTREAM", "http://127.0.0.1:9000")
BUCKET = os.environ.get("R2_BUCKET", "slides")
PORT = int(os.environ.get("MEDIAPROXY_PORT", "9100"))


def upstream_path(path):
    """/<bucket>/key either way: R2_PUBLIC_BASE already ends in /<bucket>, so the
    publisher's URLs carry it; prepending it again 404'd every slide (2026-12-13)."""
    prefix = f"/{BUCKET}/"
    return path if path.startswith(prefix) else f"/{BUCKET}{path}"


class H(http.server.BaseHTTPRequestHandler):
    def _proxy(self, body):
        url = f"{UPSTREAM}{upstream_path(self.path)}"
        try:
            r = urllib.request.urlopen(url, timeout=25)
            data = r.read()
            self.send_response(r.status)
            self.send_header(
                "Content-Type",
                r.headers.get("Content-Type", "application/octet-stream"),
            )
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if body:
                self.wfile.write(data)
        except urllib.error.HTTPError as e:
            self.send_response(e.code)
            self.end_headers()
        except Exception:
            self.send_response(502)
            self.end_headers()

    def do_GET(self):
        self._proxy(True)

    def do_HEAD(self):
        self._proxy(False)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("127.0.0.1", PORT), H) as s:
        print(f"mediaproxy :{PORT} -> {UPSTREAM}/{BUCKET}", flush=True)
        s.serve_forever()
