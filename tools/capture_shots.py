#!/usr/bin/env python3
"""The sites' screenshots, taken from the web simulators (README.md, "The screenshots").

Opens the simulator of PlayGuard (guard.boreale.dev/simulator/) and of PlayShelf
(shelf.boreale.dev/simulator/) in headless Chromium (Playwright), waits for the
app's first screen, and saves its canvas as a 960x540 WebP: the `playguard.webp`
and `playshelf.webp` of boreale.dev's home page and of the sites' own pages.

Everything that moves is held still, so that two runs of the same build give
the same picture: the dark theme, English, the focus without its glow
(`still_focus`), no seasonal decoration (`no_festive`), a frozen console time
and the badge's version (`version=<release>:`, a release's without a commit).
The canvas is taken once it has not changed for a moment (the demo games'
pictures come in after the first screen).

Usage:

    tools/capture_shots.py <out-dir> [--only playguard|playshelf]...
        [--version playguard=1.4.0]... [--base playguard=<simulator-url>]...
        [--tab playguard=console]...

--only: the shots taken (all by default);
--version: the version the badge shows, per shot (the release the shot is for;
    without it the badge shows the build's own, with its commit);
--base: another simulator than the published one (`.../pr-<n>/simulator/` of a
    pull request, or a local build) for a shot;
--tab: another first tab than the shot's own, per shot.
Needs Playwright for Python with Chromium and Pillow, PLAYWRIGHT_CHROMIUM=<path>
for a browser of its own.
"""
import argparse
import calendar
import io
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

WIDTH, HEIGHT = 960, 540
# The console's frozen time, "Thursday, October 8" at 16:00 UTC (the browser's time zone is UTC too).
NOW = calendar.timegm((2026, 10, 8, 16, 0, 0))
# How long the canvas must stay as it is, and how long it is waited for, in seconds.
STILL_FOR = 1.5
GIVE_UP = 45
START_UP = 180

SHOTS = {
    "playguard": {
        "base": "https://guard.boreale.dev/simulator/",
        "tab": "",
        "params": {"still_focus": "1", "no_festive": "1"},
    },
    "playshelf": {
        "base": "https://shelf.boreale.dev/simulator/",
        "tab": "catalogue",
        "params": {"still_focus": "1", "no_festive": "1"},
    },
}


def per_shot(values: list[str], what: str) -> dict[str, str]:
    """`shot=value` arguments as a dict; an unknown shot or a malformed one is an error."""
    out = {}
    for item in values:
        shot, sep, value = item.partition("=")
        if not sep or shot not in SHOTS or not value:
            raise SystemExit(f"{what}: '{item}' is not <{'|'.join(SHOTS)}>=<value>")
        out[shot] = value
    return out


def simulator_url(name: str, version: str | None = None, base: str | None = None, tab: str | None = None) -> str:
    """The simulator's address for a shot: its settings are in the URL (the app's web/README.md)."""
    shot = SHOTS[name]
    params = {"lang": "en-US", "theme": "dark", "now": str(NOW)}
    params.update({k: v for k, v in shot["params"].items() if v})
    chosen = tab if tab is not None else shot["tab"]
    if chosen:
        params["tab"] = chosen
    if version:
        params["version"] = f"{version}:"
    return f"{base or shot['base']}?{urlencode(params)}"


def to_webp(png: bytes) -> bytes:
    """The canvas' picture, 960x540, as a WebP (the size the pages give their <img>)."""
    from PIL import Image

    with Image.open(io.BytesIO(png)) as image:
        image = image.convert("RGB").resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        image.save(out, "WEBP", quality=88, method=6)
        return out.getvalue()


def capture(page, name: str, url: str) -> bytes:
    """The canvas of one simulator once its first screen is up and it has stopped changing."""
    page.goto(url, wait_until="load")
    # The page marks itself when the app's first screen is ready (data-playguard, data-playshelf);
    # 'error' is its failure. A selector, not a script: the page's policy forbids eval.
    page.locator(f"body[data-{name}=ready], body[data-{name}=running], body[data-{name}=error]").wait_for(
        state="attached", timeout=START_UP * 1000
    )
    if page.locator(f"body[data-{name}=error]").count():
        raise SystemExit(f"{name}: the simulator did not start ({url})")
    canvas = page.locator("#canvas")
    last, since, start = b"", time.monotonic(), time.monotonic()
    while True:
        page.wait_for_timeout(300)
        now = canvas.screenshot(type="png")
        if now != last:
            last, since = now, time.monotonic()
        elif time.monotonic() - since >= STILL_FOR:
            return last
        if time.monotonic() - start > GIVE_UP:
            raise SystemExit(f"{name}: the screen never stood still ({url})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path, help="the folder the WebP files go to")
    parser.add_argument("--only", action="append", choices=list(SHOTS), default=[])
    parser.add_argument("--version", action="append", default=[])
    parser.add_argument("--base", action="append", default=[])
    parser.add_argument("--tab", action="append", default=[])
    args = parser.parse_args(argv)
    versions, bases, tabs = per_shot(args.version, "--version"), per_shot(args.base, "--base"), per_shot(args.tab, "--tab")

    from playwright.sync_api import sync_playwright

    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM") or None,
            args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
        )
        context = browser.new_context(
            viewport={"width": 1600, "height": 1000}, locale="en-US", timezone_id="UTC", reduced_motion="reduce"
        )
        # The footer's clock is the browser's: it shows the frozen time too.
        context.clock.set_fixed_time(datetime.fromtimestamp(NOW, timezone.utc))
        for name in args.only or list(SHOTS):
            page = context.new_page()
            url = simulator_url(name, versions.get(name), bases.get(name), tabs.get(name))
            data = to_webp(capture(page, name, url))
            page.close()
            target = args.out / f"{name}.webp"
            target.write_bytes(data)
            print(f"{target}: {len(data)} bytes from {url}")
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
