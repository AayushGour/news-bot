#!/usr/bin/env python3
"""Public media proxy in front of the local SeaweedFS S3.

Instagram fetches slides through a cloudflared quick tunnel, so this is the one
endpoint reachable by anyone who learns the hostname. It therefore serves
exactly one URL shape (see media_sign.py), GET/HEAD only, rebuilds the bucket
key from the captured groups, and never forwards the caller's path. Anything
else is a bare 404.

MEDIA_URL_SECRET set   -> only signed, unexpired /m/<exp>/<sig>/<key> is served.
MEDIA_URL_SECRET unset -> legacy unsigned /[bucket/]<key> still works, so a
                          half-deployed phone keeps publishing.
Stdlib only."""

import http.server
import os
import socketserver
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import media_sign  # noqa: E402

UPSTREAM = os.environ.get("MEDIAPROXY_UPSTREAM", "http://127.0.0.1:9000")
BUCKET = os.environ.get("R2_BUCKET", "slides")
PORT = int(os.environ.get("MEDIAPROXY_PORT", "9100"))
SECRET = os.environ.get("MEDIA_URL_SECRET", "").strip()
UPSTREAM_TIMEOUT_S = 25


def bucket_key(path, secret=None):
    """The key to fetch for a request path, or None. Never returns caller text."""
    secret = SECRET if secret is None else secret
    if secret:
        return media_sign.verify_path(secret, path)
    return media_sign.legacy_key(path)


class H(http.server.BaseHTTPRequestHandler):
    def _deny(self):
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _proxy(self, body):
        key = bucket_key(self.path)
        if key is None:
            return self._deny()
        try:
            r = urllib.request.urlopen(
                f"{UPSTREAM}/{BUCKET}/{key}", timeout=UPSTREAM_TIMEOUT_S)
            data = r.read()
            self.send_response(r.status)
            self.send_header(
                "Content-Type",
                r.headers.get("Content-Type", "application/octet-stream"),
            )
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, no-store")
            self.end_headers()
            if body:
                self.wfile.write(data)
        except Exception:
            # Upstream detail (listing errors, S3 codes) never reaches the caller.
            self._deny()

    def do_GET(self):
        self._proxy(True)

    def do_HEAD(self):
        self._proxy(False)

    # Every other verb gets the same bare 404 as a bad path.
    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = _deny

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("127.0.0.1", PORT), H) as s:
        mode = "signed-only" if SECRET else "LEGACY unsigned (MEDIA_URL_SECRET unset)"
        print(f"mediaproxy :{PORT} -> {UPSTREAM}/{BUCKET} [{mode}]", flush=True)
        s.serve_forever()
