#!/usr/bin/env python3
"""Lighthouse on Boréale's sites as served now: performance, accessibility, best practices and SEO of each home page.

    python3 tools/check_lighthouse.py [--sites sites.json] [--only KEY]… [--skip KEY]… [--lighthouse CMD] [--report FILE]
                                      [--json FILE] [--threshold CATEGORY=SCORE]…

Reads the addresses from sites.json (a site added there is measured without a change here) and runs Lighthouse on each home
page twice, as a phone (emulated, throttled) and as a desktop. A category under its threshold is a problem; so is a page
Lighthouse could not measure. A score under its threshold is measured once more and the better of the two is kept, because
the performance of a run is noisy (the same page scores 77 then 83 on a phone).

The thresholds (`THRESHOLDS`, per form factor, `--threshold phone.performance=60` changes one) sit a little under what
the sites score today, so that a regression is reported and the noise is not. The report is Markdown (a table per form
factor, then the problems and, for each, the audits that cost the most): `--report FILE` writes it (the workflow gives it
to the run's summary), `--json FILE` keeps the scores for a later comparison. The exit code is 1 when anything is wrong.

It reaches the network and drives a browser, so it is not a build check: workflows/lighthouse.yml runs it every week.
`--lighthouse` is the command that runs Lighthouse (`npx --yes lighthouse@12.8.2` by default, which needs Node and a Chrome;
CHROME_PATH names the browser). The rest is standard library only.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIGHTHOUSE = "npx --yes lighthouse@12.8.2"
CATEGORIES = ("performance", "accessibility", "best-practices", "seo")
FORMS = ("phone", "desktop")
THRESHOLDS = {
    "phone": {"performance": 60, "accessibility": 95, "best-practices": 95, "seo": 90},
    "desktop": {"performance": 90, "accessibility": 95, "best-practices": 95, "seo": 90},
}
TIMEOUT = 240  # seconds for one run
WORST = 3  # audits named under a failing score


def command(base: str, url: str, form: str, output: Path) -> list[str]:
    """The Lighthouse command line for a page: phone is its default (emulated, throttled), desktop is a preset."""
    cmd = shlex.split(base) + [
        url, "--quiet", "--output=json", f"--output-path={output}",
        "--only-categories=" + ",".join(CATEGORIES),
        "--chrome-flags=--headless --no-sandbox --disable-gpu",
    ]
    return cmd + (["--preset=desktop"] if form == "desktop" else [])


def scores(lhr: dict) -> dict[str, int | None]:
    """The 0-100 score of each category of a Lighthouse result; None when Lighthouse could not give one."""
    out = {}
    for name in CATEGORIES:
        score = (lhr.get("categories", {}).get(name) or {}).get("score")
        out[name] = None if score is None else round(score * 100)
    return out


def worst_audits(lhr: dict, category: str) -> list[str]:
    """The audits of a category that cost the most: those that failed, the lowest score and the heaviest weight first."""
    refs = (lhr.get("categories", {}).get(category) or {}).get("auditRefs", [])
    audits = lhr.get("audits", {})
    failed = []
    for ref in refs:
        audit = audits.get(ref.get("id"), {})
        score = audit.get("score")
        if ref.get("weight", 0) > 0 and score is not None and score < 0.9:
            failed.append((score, -ref["weight"], audit.get("title", ref["id"]), ref["id"]))
    return [f"{title} (`{ident}`)" for _, _, title, ident in sorted(failed)[:WORST]]


def measure(base: str, url: str, form: str) -> tuple[dict | None, str]:
    """(Lighthouse's result for a page, or None and why not)."""
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "lhr.json"
        try:
            run = subprocess.run(command(base, url, form, output), capture_output=True, text=True, timeout=TIMEOUT)  # noqa: S603
        except (subprocess.TimeoutExpired, OSError) as error:
            return None, f"{type(error).__name__}: {str(error)[:100]}"
        if run.returncode != 0 or not output.exists():
            return None, f"exit {run.returncode}: {(run.stderr or run.stdout).strip()[-200:]}"
        lhr = json.loads(output.read_text(encoding="utf-8"))
    if lhr.get("runtimeError"):
        return None, f"{lhr['runtimeError'].get('code')}: {str(lhr['runtimeError'].get('message'))[:150]}"
    return lhr, ""


def below(found: dict[str, int | None], limits: dict[str, int]) -> list[str]:
    """The categories under their threshold (a category with no score is under it)."""
    return [c for c in CATEGORIES if found[c] is None or found[c] < limits[c]]


def best(first: dict, second: dict) -> dict:
    """Of two results, the one with the higher total of scores (a None counts for nothing)."""
    total = lambda lhr: sum(s or 0 for s in scores(lhr).values())  # noqa: E731
    return second if total(second) > total(first) else first


def run_page(base: str, url: str, form: str, limits: dict[str, int]) -> tuple[dict | None, str]:
    """Measure a page; when a score is under its threshold, once more, and keep the better run."""
    lhr, why = measure(base, url, form)
    if lhr is not None and below(scores(lhr), limits):
        again, _ = measure(base, url, form)
        if again is not None:
            lhr = best(lhr, again)
    return lhr, why


def render(results: list[dict], limits: dict[str, dict[str, int]]) -> tuple[str, list[str]]:
    """(the Markdown report, the problems) of the measures: [{key, url, form, scores, worst, error}]."""
    lines, problems = ["# Lighthouse of the sites", ""], []
    for form in FORMS:
        lines += [f"## {'Phone' if form == 'phone' else 'Desktop'}", "",
                  "| Site | Performance | Accessibility | Best practices | SEO |", "|---|---|---|---|---|"]
        for r in (r for r in results if r["form"] == form):
            if r["error"]:
                lines.append(f"| {r['key']} | not measured: {r['error'][:80]} | | | |")
                problems.append(f"{r['key']} ({form}): not measured: {r['error']}")
                continue
            cells = []
            for c in CATEGORIES:
                s, low = r["scores"][c], c in r["under"]
                cells.append(("—" if s is None else str(s)) + (" ⚠" if low else ""))
                if low:
                    problems.append(f"{r['key']} ({form}): {c} {'has no score' if s is None else s} < {limits[form][c]}"
                                    + (f", worst: {'; '.join(r['worst'][c])}" if r["worst"].get(c) else ""))
            lines.append(f"| [{r['key']}]({r['url']}) | " + " | ".join(cells) + " |")
        lines.append("")
    lines += ["Thresholds (a score under one is a problem): " + "; ".join(
        f"{f}: " + ", ".join(f"{c} {limits[f][c]}" for c in CATEGORIES) for f in FORMS), ""]
    lines += ["## Problems", ""] + ([f"- {p}" for p in problems] if problems else ["None."]) + [""]
    return "\n".join(lines), problems


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--sites", type=Path, default=ROOT / "sites.json")
    parser.add_argument("--only", action="append", default=[], help="a site's key: only those are measured")
    parser.add_argument("--skip", action="append", default=[], help="a site's key not measured")
    parser.add_argument("--lighthouse", default=LIGHTHOUSE, help="the command that runs Lighthouse")
    parser.add_argument("--report", type=Path, help="write the Markdown report here")
    parser.add_argument("--json", type=Path, help="write the scores here")
    parser.add_argument("--threshold", action="append", default=[], metavar="FORM.CATEGORY=SCORE")
    args = parser.parse_args(argv)
    limits = {f: dict(t) for f, t in THRESHOLDS.items()}
    for item in args.threshold:
        try:
            key, value = item.split("=")
            form, category = key.split(".")
            limits[form][category] = int(value)
        except (ValueError, KeyError):
            print(f"check_lighthouse: --threshold {item!r}: expected FORM.CATEGORY=SCORE (phone or desktop, then {', '.join(CATEGORIES)})")
            return 2
    data = json.loads(args.sites.read_text(encoding="utf-8"))
    if data.get("schema") != 1:
        print(f"check_lighthouse: {args.sites} has a schema this script does not know, nothing measured")
        return 1
    sites = [s for g in data["groups"] for s in g["sites"] if (not args.only or s["key"] in args.only) and s["key"] not in args.skip]
    results = []
    for site in sites:
        for form in FORMS:
            lhr, why = run_page(args.lighthouse, site["url"], form, limits[form])
            found = scores(lhr) if lhr else {}
            result = {"key": site["key"], "url": site["url"], "form": form, "error": why if lhr is None else "",
                      "scores": found, "under": below(found, limits[form]) if lhr else [],
                      "worst": {c: worst_audits(lhr, c) for c in below(found, limits[form])} if lhr else {}}
            results.append(result)
            print(f"check_lighthouse: {site['key']} {form}: " + (why if lhr is None else " ".join(f"{c}={found[c]}" for c in CATEGORIES)), flush=True)
    report, problems = render(results, limits)
    if args.report:
        args.report.write_text(report, encoding="utf-8")
    if args.json:
        args.json.write_text(json.dumps({"schema": 1, "results": [{k: r[k] for k in ("key", "url", "form", "scores", "error")} for r in results]}, indent=1) + "\n", encoding="utf-8")
    for problem in problems:
        print(f"problem: {problem}")
    print(f"check_lighthouse: {len(sites)} sites, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
