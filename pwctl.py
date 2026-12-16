#!/usr/bin/env python3
"""Playwright automation CLI for the ff-rohan browser driver.

Runs a persistent Playwright Firefox context using the copied
authenticated profile by default. Every invocation opens the context,
executes one action (or arbitrary Python via `run`), and closes it.
Persistent cookies/localStorage live in the profile directory.

Required environment (set by the host wrapper, or export manually):
  PYTHONPATH=/config/agent-driver/pylibs
  PLAYWRIGHT_BROWSERS_PATH=/config/agent-driver/browsers
  HOME=/config
Run as uid 1000 (abc) for Firefox's profile ownership checks.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

ROOT = Path("/config/agent-driver")
DEFAULT_PROFILE = ROOT / "profiles" / "firefox-auth"
CHROMIUM_PROFILE = ROOT / "profiles" / "chromium"
SCREENSHOT_DIR = ROOT / "screenshots"


def _out(value: Any) -> None:
    if isinstance(value, str):
        print(value)
    else:
        try:
            print(json.dumps(value, indent=2, default=str))
        except TypeError:
            print(value)


def _resolve_path(path: str) -> Path:
    p = Path(path)
    if not p.is_absolute():
        p = SCREENSHOT_DIR / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _profile_path(args) -> Path:
    if args.profile:
        return Path(args.profile)
    return CHROMIUM_PROFILE if args.engine == "chromium" else DEFAULT_PROFILE


def _state_file(profile: Path) -> Path:
    state_dir = ROOT / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    return state_dir / f"{profile.name}.last-url"


def _save_last_url(profile: Path, page) -> None:
    try:
        url = page.url
        if url and not url.startswith(("about:", "moz-extension:")):
            f = _state_file(profile)
            f.write_text(url)
            try:
                os.chmod(f, 0o600)
            except OSError:
                pass
    except Exception:
        pass


def _launch(pw, args):
    headless = not args.headed
    profile = _profile_path(args)
    if args.engine == "chromium":
        profile.mkdir(parents=True, exist_ok=True)
        ctx = pw.chromium.launch_persistent_context(
            str(profile),
            headless=headless,
            viewport={"width": args.width, "height": args.height},
            accept_downloads=True,
        )
    else:
        if not profile.exists():
            raise SystemExit(f"profile not found: {profile}")
        ctx = pw.firefox.launch_persistent_context(
            str(profile),
            headless=headless,
            viewport={"width": args.width, "height": args.height},
            accept_downloads=True,
        )
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    return ctx, page


def _wait(page, state: str, timeout: int) -> None:
    page.wait_for_load_state(state, timeout=timeout)


def main() -> int:
    ap = argparse.ArgumentParser(description="Playwright DOM/browser automation for ff-rohan")
    ap.add_argument("--engine", choices=["firefox", "chromium"], default="firefox")
    ap.add_argument("--profile", default=None, help="override persistent profile directory")
    ap.add_argument("--headed", action="store_true", help="run headed (use xvfb-run on host)")
    ap.add_argument("--no-restore", action="store_true", help="do not reopen the last URL before running the command")
    ap.add_argument("--restore-timeout", type=int, default=30000)
    ap.add_argument("--width", type=int, default=1366)
    ap.add_argument("--height", type=int, default=900)
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("goto", help="navigate to URL")
    g.add_argument("url")
    g.add_argument("--wait", default="domcontentloaded", choices=["commit", "domcontentloaded", "load", "networkidle"])
    g.add_argument("--timeout", type=int, default=60000)
    g.add_argument("--settle-ms", type=int, default=0)
    g.add_argument("--screenshot", default=None)
    g.add_argument("--full-page", action="store_true")
    g.add_argument("--text", action="store_true", help="print visible body text after load")

    sub.add_parser("title", help="print page title")
    sub.add_parser("url", help="print current URL")

    t = sub.add_parser("text", help="print visible text")
    t.add_argument("--selector", default="body")
    t.add_argument("--limit", type=int, default=0)

    c = sub.add_parser("content", help="print HTML (DOM)")
    c.add_argument("--selector", default=None)
    c.add_argument("--limit", type=int, default=0)

    e = sub.add_parser("eval", help="evaluate JS expression in page")
    e.add_argument("expression")

    s = sub.add_parser("screenshot", help="save screenshot")
    s.add_argument("path", nargs="?", default="pw-latest.png")
    s.add_argument("--selector", default=None)
    s.add_argument("--full-page", action="store_true")

    for name in ("click", "wait"):
        x = sub.add_parser(name, help=f"{name} a selector")
        x.add_argument("selector")
        if name == "wait":
            x.add_argument("--timeout", type=int, default=30000)

    f = sub.add_parser("fill", help="fill an input selector")
    f.add_argument("selector")
    f.add_argument("value")

    pr = sub.add_parser("press", help="press a key on a selector")
    pr.add_argument("selector")
    pr.add_argument("key")

    lk = sub.add_parser("links", help="print links on the page")
    lk.add_argument("--limit", type=int, default=100)

    ck = sub.add_parser("cookies", help="print cookie domains/counts (no values)")
    ck.add_argument("--domain", default=None)

    st = sub.add_parser("state", help="export Playwright storage state (sensitive)")
    st.add_argument("path")

    r = sub.add_parser("run", help="run arbitrary Playwright Python script (use '-' for stdin)")
    r.add_argument("script")
    r.add_argument("script_args", nargs="*")

    args = ap.parse_args()

    with sync_playwright() as pw:
        ctx, page = _launch(pw, args)
        profile = _profile_path(args)
        if args.cmd != "goto" and not args.no_restore:
            try:
                last = _state_file(profile)
                if last.exists():
                    last_url = last.read_text().strip()
                    if last_url.startswith(("http://", "https://")):
                        page.goto(last_url, wait_until="domcontentloaded", timeout=args.restore_timeout)
            except Exception as exc:
                print(f"warning: could not restore last URL: {exc}", file=sys.stderr)
        try:
            if args.cmd == "goto":
                resp = page.goto(args.url, wait_until=args.wait, timeout=args.timeout)
                if args.settle_ms:
                    page.wait_for_timeout(args.settle_ms)
                _out({"status": resp.status if resp else None, "url": page.url, "title": page.title()})
                if args.screenshot:
                    p = _resolve_path(args.screenshot)
                    page.screenshot(path=str(p), full_page=args.full_page)
                    print(f"screenshot: {p}")
                if args.text:
                    _out(page.locator("body").inner_text(timeout=10000))
            elif args.cmd == "title":
                _out(page.title())
            elif args.cmd == "url":
                _out(page.url)
            elif args.cmd == "text":
                txt = page.locator(args.selector).inner_text(timeout=15000)
                _out(txt[: args.limit] if args.limit else txt)
            elif args.cmd == "content":
                html = page.locator(args.selector).inner_html(timeout=15000) if args.selector else page.content()
                _out(html[: args.limit] if args.limit else html)
            elif args.cmd == "eval":
                _out(page.evaluate(args.expression))
            elif args.cmd == "screenshot":
                p = _resolve_path(args.path)
                if args.selector:
                    page.locator(args.selector).screenshot(path=str(p))
                else:
                    page.screenshot(path=str(p), full_page=args.full_page)
                print(f"screenshot: {p}")
            elif args.cmd == "click":
                page.locator(args.selector).first.click(timeout=30000)
                _out({"clicked": args.selector, "url": page.url})
            elif args.cmd == "wait":
                page.locator(args.selector).first.wait_for(state="visible", timeout=args.timeout)
                _out({"visible": args.selector})
            elif args.cmd == "fill":
                page.locator(args.selector).first.fill(args.value, timeout=30000)
                _out({"filled": args.selector})
            elif args.cmd == "press":
                page.locator(args.selector).first.press(args.key)
                _out({"pressed": args.key, "selector": args.selector})
            elif args.cmd == "links":
                links = page.eval_on_selector_all(
                    "a[href]",
                    "(els) => els.map(a => ({text: (a.innerText || '').trim().slice(0,120), href: a.href}))",
                )
                _out(links[: args.limit])
            elif args.cmd == "cookies":
                cookies = ctx.cookies()
                if args.domain:
                    cookies = [x for x in cookies if args.domain in x.get("domain", "")]
                counts: dict[str, int] = {}
                for ck in cookies:
                    counts[ck.get("domain", "")] = counts.get(ck.get("domain", ""), 0) + 1
                _out({"total": len(cookies), "domains": counts})
            elif args.cmd == "state":
                p = _resolve_path(args.path)
                ctx.storage_state(path=str(p))
                os.chmod(p, 0o600)
                print(f"state: {p}")
            elif args.cmd == "run":
                if args.script == "-":
                    code = sys.stdin.read()
                    filename = "<stdin>"
                else:
                    sp = Path(args.script)
                    if not sp.is_absolute():
                        sp = ROOT / "scripts" / sp
                    code = sp.read_text()
                    filename = str(sp)
                # Provide a rich, familiar namespace to the script.
                ns = {
                    "__name__": "__main__",
                    "__file__": filename,
                    "page": page,
                    "context": ctx,
                    "pw": pw,
                    "args": args.script_args,
                    "Path": Path,
                    "json": json,
                    "os": os,
                }
                old_argv = sys.argv[:]
                sys.argv = [filename, *args.script_args]
                try:
                    exec(compile(code, filename, "exec"), ns)
                finally:
                    sys.argv = old_argv
        finally:
            _save_last_url(profile, page)
            try:
                ctx.close()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
