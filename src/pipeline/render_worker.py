"""Headless-Chromium screenshot worker. Runs as its own process.

Chromium OOMs are routine at this image size. Isolating it here means a browser
crash kills only this subprocess, never the Telethon connection holding the
operator's session.

Invoked as::

    python -m pipeline.render_worker <html_path> <out_dir> <slide_count> <prefix>

Writes a single JSON object to stdout: ``{"paths": [...], "overflows": [...]}``.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

VIEWPORT = {"width": 1080, "height": 1350}

# A couple of pixels of slack: sub-pixel line-height rounding otherwise reports
# overflow on slides that look perfectly fine.
OVERFLOW_SLACK_PX = 2

#: The overflow predicate itself — public so other tools (the capacity
#: measurement script) test the exact same thing this worker enforces at
#: publish time, instead of re-typing it and risking the two drifting apart.
OVERFLOWS_JS = f"""
el => {{
  const clipped = n => n.scrollWidth > n.clientWidth + {OVERFLOW_SLACK_PX}
                    || n.scrollHeight > n.clientHeight + {OVERFLOW_SLACK_PX};
  const body = el.querySelector('.body');
  if (clipped(body)) return true;
  // A descendant that clips its own content (overflow != visible) hides text
  // from body's scroll metrics: width or height lost there is silent loss.
  for (const n of body.querySelectorAll('*')) {{
    if (getComputedStyle(n).overflow !== 'visible' && clipped(n)) return true;
  }}
  return false;
}}
"""


async def render(html_path: Path, out_dir: Path, count: int, prefix: str) -> dict:
    from playwright.async_api import async_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    overflows: list[int] = []

    # Default: Playwright's own bundled Chromium (Mac/Docker). On a host with no
    # Playwright browser download — e.g. the phone, which uses the Termux system
    # chromium — CHROMIUM_EXECUTABLE_PATH points at it, and Android/rootless
    # Chromium needs --no-sandbox plus the low-resource flags.
    launch: dict = {}
    if exe := os.environ.get("CHROMIUM_EXECUTABLE_PATH"):
        launch["executable_path"] = exe
        launch["args"] = ["--no-sandbox", "--disable-dev-shm-usage",
                          "--disable-gpu", "--single-process"]

    async with async_playwright() as p:
        browser = await p.chromium.launch(**launch)
        try:
            page = await browser.new_page(viewport=VIEWPORT, device_scale_factor=1)
            await page.goto(html_path.as_uri())
            await page.wait_for_timeout(250)  # let webfonts and layout settle

            for index in range(count):
                slide = page.locator(f"#slide-{index}")

                if await slide.evaluate(OVERFLOWS_JS):
                    # Step one: shrink and re-measure.
                    await slide.evaluate("el => el.setAttribute('data-shrink', '1')")
                    await page.wait_for_timeout(60)
                    if await slide.evaluate(OVERFLOWS_JS):
                        overflows.append(index)

                target = out_dir / f"{prefix}_slide_{index + 1:02d}.png"
                await slide.screenshot(path=str(target))
                paths.append(str(target))
        finally:
            await browser.close()

    return {"paths": paths, "overflows": overflows}


def render_selenium(html_path: Path, out_dir: Path, count: int, prefix: str) -> dict:
    """Selenium + chromedriver backend for hosts where Playwright's own driver
    will not run — notably Android/Termux (Playwright raises "Unsupported
    platform: android"). Uses the Termux system chromium via chromedriver and
    mirrors the Playwright path's behaviour exactly: same viewport, same
    overflow predicate, same shrink-and-remeasure, same per-slide element shot.
    Enabled with RENDER_BACKEND=selenium."""
    import time

    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.chrome.service import Service
    from selenium.webdriver.common.by import By

    out_dir.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    overflows: list[int] = []

    opts = Options()
    if exe := os.environ.get("CHROMIUM_EXECUTABLE_PATH"):
        opts.binary_location = exe
    for arg in ("--headless=new", "--no-sandbox", "--disable-dev-shm-usage",
                "--disable-gpu", "--single-process", "--hide-scrollbars",
                "--force-device-scale-factor=1",
                f"--window-size={VIEWPORT['width']},{VIEWPORT['height']}"):
        opts.add_argument(arg)
    service = Service(executable_path=os.environ.get("CHROMEDRIVER_PATH", "chromedriver"))
    driver = webdriver.Chrome(service=service, options=opts)
    check = f"return ({OVERFLOWS_JS})(arguments[0]);"
    try:
        # Pin the VIEWPORT, not the window. Headless-new Chromium treats
        # --window-size / set_window_size as the OUTER window and reserves
        # browser-chrome height inside it: on the phone a 1080x1350 window gave
        # a 1080x1207 viewport, and every element screenshot was cropped 143px
        # at the bottom. The device-metrics override sets the layout viewport
        # exactly, like Playwright's `viewport=` does.
        driver.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", {
            "width": VIEWPORT["width"], "height": VIEWPORT["height"],
            "deviceScaleFactor": 1, "mobile": False,
        })
        driver.get(html_path.as_uri())
        inner = driver.execute_script("return [window.innerWidth, window.innerHeight]")
        if inner != [VIEWPORT["width"], VIEWPORT["height"]]:
            # Fail the render rather than ship cropped slides silently.
            raise RuntimeError(f"viewport is {inner}, expected {VIEWPORT}: slides would be cropped")
        time.sleep(0.25)  # let webfonts and layout settle

        for index in range(count):
            slide = driver.find_element(By.ID, f"slide-{index}")
            if driver.execute_script(check, slide):
                driver.execute_script("arguments[0].setAttribute('data-shrink', '1')", slide)
                time.sleep(0.06)
                if driver.execute_script(check, slide):
                    overflows.append(index)
            target = out_dir / f"{prefix}_slide_{index + 1:02d}.png"
            slide.screenshot(str(target))
            paths.append(str(target))
    finally:
        driver.quit()

    return {"paths": paths, "overflows": overflows}


def main() -> int:
    if len(sys.argv) != 5:
        print(json.dumps({"error": "usage: html_path out_dir count prefix"}))
        return 2
    html_path, out_dir, count, prefix = sys.argv[1:]
    try:
        if os.environ.get("RENDER_BACKEND") == "selenium":
            result = render_selenium(Path(html_path), Path(out_dir), int(count), prefix)
        else:
            result = asyncio.run(render(Path(html_path), Path(out_dir), int(count), prefix))
    except Exception as exc:
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
