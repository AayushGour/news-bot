"""phone/bin/mediaproxy.py: serve one signed URL shape, rebuild the key, nothing else (T411b)."""
import http.client
import http.server
import importlib.util
import threading
from pathlib import Path

import pytest

from pipeline.publish import media_sign

ROOT = Path(__file__).resolve().parents[1]
SECRET = "s3cret"
KEY = "items/7/item7_slide_01.png"


def _proxy(secret=""):
    spec = importlib.util.spec_from_file_location("mediaproxy", ROOT / "phone/bin/mediaproxy.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.SECRET = secret
    return mod


class _Upstream(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def do_GET(self):
        _Upstream.seen.append(self.path)
        body = b"PNGDATA"
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def serve():
    servers = []

    def start(handler):
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        servers.append(s)
        return s.server_address[1]

    _Upstream.seen = []
    yield start
    for s in servers:
        s.shutdown()


def _front(serve, secret):
    mod = _proxy(secret)
    up = serve(_Upstream)
    mod.UPSTREAM = f"http://127.0.0.1:{up}"
    return serve(mod.H)


def _req(port, method, path):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request(method, path)
    r = c.getresponse()
    return r.status, r.read()


def test_signed_get_serves_and_rebuilds_the_key(serve):
    port = _front(serve, SECRET)
    status, body = _req(port, "GET", media_sign.sign_path(SECRET, KEY))
    assert (status, body) == (200, b"PNGDATA")
    assert _Upstream.seen == [f"/slides/{KEY}"]


def test_head_is_allowed(serve):
    port = _front(serve, SECRET)
    assert _req(port, "HEAD", media_sign.sign_path(SECRET, KEY))[0] == 200


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "TRACE", "OPTIONS"])
def test_other_verbs_are_refused_without_reaching_the_store(serve, method):
    port = _front(serve, SECRET)
    assert _req(port, method, media_sign.sign_path(SECRET, KEY))[0] == 404
    assert _Upstream.seen == []


@pytest.mark.parametrize("path", [
    f"/slides/{KEY}",                               # legacy shape, secret set
    "/",
    "/slides/?list-type=2",                         # bucket listing
    f"/m/9999999999/{'0' * 32}/{KEY}",              # forged sig
])
def test_everything_else_is_a_bare_404(serve, path):
    port = _front(serve, SECRET)
    assert _req(port, "GET", path) == (404, b"")
    assert _Upstream.seen == []


def test_traversal_never_reaches_the_store(serve):
    port = _front(serve, SECRET)
    good = media_sign.sign_path(SECRET, KEY)
    for path in (good.replace("/items/", "/items/../"), good + "/../../x",
                 good.replace("/items/", "/%2e%2e/items/"), good + "?x=1"):
        assert _req(port, "GET", path)[0] == 404
    assert _Upstream.seen == []


def test_legacy_path_works_only_while_no_secret_is_set(serve):
    port = _front(serve, "")
    assert _req(port, "GET", f"/slides/{KEY}")[0] == 200
    assert _req(port, "GET", f"/{KEY}")[0] == 200
    assert _req(port, "GET", "/slides/?list-type=2")[0] == 404
    assert _req(port, "GET", "/slides/items/7/other.png")[0] == 404
    assert _Upstream.seen == [f"/slides/{KEY}"] * 2


def test_upstream_failure_leaks_nothing(serve):
    mod = _proxy(SECRET)
    mod.UPSTREAM = "http://127.0.0.1:1"
    port = serve(mod.H)
    assert _req(port, "GET", media_sign.sign_path(SECRET, KEY)) == (404, b"")


def test_secret_from_env_is_stripped(monkeypatch):
    monkeypatch.setenv("MEDIA_URL_SECRET", "abc\r\n")
    spec = importlib.util.spec_from_file_location("mp2", ROOT / "phone/bin/mediaproxy.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.SECRET == "abc"
