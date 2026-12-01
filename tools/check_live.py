#!/usr/bin/env python3
"""Boréale's sites as served now: their certificate, their pages' policy and their links out.

    python3 tools/check_live.py [--sites sites.json] [--only KEY]… [--skip KEY]… [--cert-days N] [--timeout SECONDS]

Reads the addresses from sites.json (a site added there is watched without a change here) and, for each of them:

- the certificate: the handshake holds (chain and name), and the certificate stays valid for `--cert-days` days more
  (14 by default), so that a renewal that stopped is reported before the site breaks;
- the pages: the home page and the pages of the same site it links to (at most 80, the simulators, built apart, left out) answer 200, each carries the
  Content-Security-Policy whose connect-src is 'self' and Umami's gateway alone (boreale_site.check.policy_problem) and
  `<meta name="referrer" content="no-referrer">`; a page that only redirects is not asked for either;
- the links out: every link to another site on those pages, as tools/check_links.py follows them (once each across all
  the sites, 404 and 410, an error that stays, an address that does not resolve, a certificate that does not hold).

It reaches the network, so it is not a build check: workflows/watch.yml runs it every day, and a failed run is the
report. The exit code is 1 when anything is wrong. Standard library only.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import importlib.util
import json
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from boreale_site.check import policy_problem  # noqa: E402

_spec = importlib.util.spec_from_file_location("check_links", Path(__file__).resolve().parent / "check_links.py")
check_links = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_links)

MAX_PAGES = 80  # the pages of one site that are read
APART = ("/simulator/",)  # built apart (see check.pages(apart=)): not walked, as the build check does not
MAX_BYTES = 2_000_000  # of one page
RETRY_PAUSE = 5.0  # seconds before a link that answered 5xx is asked again


class Page(HTMLParser):
    """What the checks read of a page: its policy, its referrer rule, whether it only redirects, its links."""

    def __init__(self) -> None:
        super().__init__()
        self.policy: str | None = None
        self.no_referrer = False
        self.redirect = False
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        a = {k: (v or "") for k, v in attrs}
        if tag == "meta":
            http_equiv, name = a.get("http-equiv", "").lower(), a.get("name", "").lower()
            if http_equiv == "content-security-policy":
                self.policy = a.get("content", "")
            elif http_equiv == "refresh":
                self.redirect = True
            elif name == "referrer" and a.get("content", "").lower() == "no-referrer":
                self.no_referrer = True
        elif tag == "a" and a.get("href"):
            self.links.append(urldefrag(a["href"])[0])


def page_problems(page: Page) -> list[str]:
    """What is wrong with a page of a site, from what it says of itself."""
    if page.redirect:
        return []
    problems = []
    if page.policy is None:
        problems.append("no Content-Security-Policy")
    elif policy_problem(page.policy):
        problems.append(policy_problem(page.policy))
    if not page.no_referrer:
        problems.append('no <meta name="referrer" content="no-referrer">')
    return problems


def days_left(not_after: str, now: float | None = None) -> float:
    """The days a certificate's `notAfter` ("Mar  1 12:00:00 2027 GMT") is still ahead; negative once past."""
    return (ssl.cert_time_to_seconds(not_after) - (time.time() if now is None else now)) / 86400


def certificate(host: str, minimum: float, timeout: float) -> list[str]:
    """What is wrong with a host's certificate: it does not hold, or it ends within `minimum` days."""
    try:
        with socket.create_connection((host, 443), timeout=timeout) as raw:
            with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as tls:
                left = days_left(tls.getpeercert()["notAfter"])
    except (ssl.SSLError, OSError) as error:
        return [f"certificate: {type(error).__name__}: {str(error)[:100]}"]
    if left < minimum:
        return [f"certificate: ends in {left:.0f} days (the limit is {minimum:g})"]
    return []


def fetch(url: str, timeout: float) -> tuple[int, str]:
    """(status, text) of a GET; a status of 0 says the address was not reached, and the text says why."""
    request = urllib.request.Request(url, headers={"User-Agent": check_links.AGENT, "Accept": "text/html"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (https only, from sites.json)
            return response.status, response.read(MAX_BYTES).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, ""
    except (urllib.error.URLError, OSError) as error:
        return 0, f"{type(getattr(error, 'reason', error)).__name__}: {str(getattr(error, 'reason', error))[:100]}"


def same_site_pages(base: str, links: list[str]) -> list[str]:
    """The pages of the site that a page links to: same host, a page (not a file), each once."""
    host, found = urlparse(base).hostname, []
    for link in links:
        url = urljoin(base, link)
        parts = urlparse(url)
        last = parts.path.rsplit("/", 1)[-1]
        if parts.scheme == "https" and parts.hostname == host and (not last or last.endswith(".html")) \
                and not any(parts.path.startswith(a) or "/simulator/" in parts.path for a in APART):
            if url not in found:
                found.append(url)
    return found


def watch(site: dict, minimum: float, timeout: float) -> tuple[list[str], dict]:
    """(the problems of one site, the links out of its pages with the pages that hold each)."""
    url = site["url"]
    host = urlparse(url).hostname
    problems = certificate(host, minimum, timeout)
    out: dict[str, list[str]] = {}
    queue, seen = [url], set()
    while queue and len(seen) < MAX_PAGES:
        current = queue.pop(0)
        if current in seen:
            continue
        seen.add(current)
        status, text = fetch(current, timeout)
        if status != 200:
            problems.append(f"{current}: {'answers ' + str(status) if status else 'not reached (' + text + ')'}")
            continue
        page = Page()
        page.feed(text)
        problems += [f"{current}: {p}" for p in page_problems(page)]
        queue += [u for u in same_site_pages(current, page.links) if u not in seen]
        for link in page.links:
            if link.startswith(("http://", "https://")) and not check_links.skipped(link, ()) and urlparse(link).hostname != host:
                holders = out.setdefault(link, [])
                if current not in holders:
                    holders.append(current)
    return problems, out


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--sites", type=Path, default=ROOT / "sites.json")
    parser.add_argument("--only", action="append", default=[], help="a site's key: only those are watched")
    parser.add_argument("--skip", action="append", default=[], help="a site's key not watched")
    parser.add_argument("--cert-days", type=float, default=14.0)
    parser.add_argument("--timeout", type=float, default=15.0)
    args = parser.parse_args(argv)
    data = json.loads(args.sites.read_text(encoding="utf-8"))
    if data.get("schema") != 1:
        print(f"check_live: {args.sites} has a schema this script does not know, nothing watched")
        return 1
    sites = [s for g in data["groups"] for s in g["sites"] if (not args.only or s["key"] in args.only) and s["key"] not in args.skip]
    failed = 0
    links: dict[str, list[str]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for site, (problems, out) in zip(sites, pool.map(lambda s: watch(s, args.cert_days, args.timeout), sites)):
            for problem in problems:
                print(f"{site['key']}: {problem}")
            print(f"check_live: {site['url']}: {len(problems)} problems")
            failed += len(problems)
            for link, holders in out.items():
                links.setdefault(link, []).extend(holders)
        results = dict(zip(links, pool.map(lambda u: check_links.verdict(u, args.timeout), links)))
    # A busy server (GitHub's 503 when four thousand addresses are asked) is not a dead link: the 5xx are asked again, one at
    # a time, after a pause, and only those that stay are broken.
    for url in [u for u, r in results.items() if r[0] == "broken" and r[1][:1] == "5"]:
        time.sleep(RETRY_PAUSE)
        results[url] = check_links.verdict(url, args.timeout)
    broken = {u: r for u, r in results.items() if r[0] == "broken"}
    for url, (_, seen) in broken.items():
        print(f"broken: {url} ({seen}), on {', '.join(links[url][:3])}" + (" …" if len(links[url]) > 3 else ""))
    print(f"check_live: {len(sites)} sites, {failed} problems, {len(links)} links out, {len(broken)} broken")
    return 1 if failed or broken else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
