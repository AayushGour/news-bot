"""The Selenium render backend must screenshot at the full 1080x1350 viewport.

Headless-new Chromium treats the window size as the OUTER window: on the phone a
1080x1350 window gave a 1080x1207 viewport and every slide came out cropped
143px at the bottom. render_selenium now pins the viewport with a CDP
device-metrics override and refuses to render if the viewport still disagrees.
Selenium is not installed off-phone, so a fake driver stands in for it.
"""
import sys
import types

import pytest

from pipeline import render_worker
from pipeline.render_worker import VIEWPORT


class FakeDriver:
    def __init__(self, honour_override=True):
        self.cdp = []
        self.honour = honour_override

    def execute_cdp_cmd(self, cmd, params):
        self.cdp.append((cmd, params))

    def get(self, url):
        pass

    def execute_script(self, script, *args):
        if "innerWidth" in script:
            pinned = self.honour and any(c == "Emulation.setDeviceMetricsOverride" for c, _ in self.cdp)
            # headless-new default: outer 1350 → inner 1207
            return [VIEWPORT["width"], VIEWPORT["height"] if pinned else 1207]
        return False  # overflow predicate: nothing overflows

    def find_element(self, by, ident):
        return types.SimpleNamespace(screenshot=lambda path: open(path, "wb").close())

    def quit(self):
        pass


def install_fake_selenium(monkeypatch, driver):
    sel = types.ModuleType("selenium")
    wd = types.ModuleType("selenium.webdriver")
    wd.Chrome = lambda service=None, options=None: driver
    opts = types.ModuleType("selenium.webdriver.chrome.options")
    opts.Options = lambda: types.SimpleNamespace(add_argument=lambda a: None, binary_location=None)
    svc = types.ModuleType("selenium.webdriver.chrome.service")
    svc.Service = lambda executable_path=None: None
    by = types.ModuleType("selenium.webdriver.common.by")
    by.By = types.SimpleNamespace(ID="id")
    sel.webdriver = wd
    for name, mod in {
        "selenium": sel, "selenium.webdriver": wd,
        "selenium.webdriver.chrome": types.ModuleType("selenium.webdriver.chrome"),
        "selenium.webdriver.chrome.options": opts,
        "selenium.webdriver.chrome.service": svc,
        "selenium.webdriver.common": types.ModuleType("selenium.webdriver.common"),
        "selenium.webdriver.common.by": by,
    }.items():
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setattr("time.sleep", lambda s: None)


def test_viewport_is_pinned_to_the_full_slide_size(monkeypatch, tmp_path):
    drv = FakeDriver()
    install_fake_selenium(monkeypatch, drv)
    out = render_worker.render_selenium(tmp_path / "d.html", tmp_path / "out", 2, "t")
    assert ("Emulation.setDeviceMetricsOverride",
            {"width": 1080, "height": 1350, "deviceScaleFactor": 1, "mobile": False}) in drv.cdp
    assert len(out["paths"]) == 2


def test_a_viewport_that_still_disagrees_fails_instead_of_cropping(monkeypatch, tmp_path):
    install_fake_selenium(monkeypatch, FakeDriver(honour_override=False))
    with pytest.raises(RuntimeError, match="cropped"):
        render_worker.render_selenium(tmp_path / "d.html", tmp_path / "out", 1, "t")
    assert not list((tmp_path / "out").glob("*.png"))
