#!/usr/bin/env python3
"""
Ninja Automation Revamped — Unified CLI for MS Teams + InterviewNinja (Parts 1, 2, 3).

Single-session architecture eliminates per-candidate Firefox cold boots (~20s saved
per candidate), auto-expands collapsed Teams 'Chats', queries InterviewNinja bookings
across +/-60 days using dynamic account lookup, enforces strict pre-flight validation
(including zero-timings check), and uses event-driven DOM waits (~3x faster rubric fill).
"""
from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, "/config/agent-driver/pylibs")
from playwright.sync_api import Page, sync_playwright

FF_PROFILE = "/config/agent-driver/profiles/firefox-auth"
CR_PROFILE = "/config/agent-driver/profiles/chromium-teams-inject"
DOWNLOADS_DIR = "/config/Downloads"
SHOT_DIR = "/config/agent-driver/screenshots"
SP_USERSCRIPT = "/config/agent-driver/scripts/sharepoint_transcript_downloader.user.js"

RATING_VALUES = {"Excellent", "Satisfactory", "Unsatisfactory", "Poor"}
RATING_RADIO = {
    "Excellent": "radioExcellent",
    "Satisfactory": "radioSatisfactory",
    "Unsatisfactory": "radioUnsatisfactory",
    "Poor": "radioPoor",
}
VERDICT_LABELS = {
    "MUST_HIRE": "Must Hire",
    "HIRE": "Hire",
    "KNOWLEDGE_GAP": "Knowledge gap",
    "REJECT": "Reject",
}


# ---------------------------------------------------------------------------
# Helpers & Transcript Metadata
# ---------------------------------------------------------------------------

def parse_interview_title(raw: str) -> dict:
    base = os.path.basename(raw).removesuffix(".txt")
    m = re.match(
        r"^(?:Interview\s+(?:for|with)\s+)(.+?)(?:\s{2,}|\s+(?=(?:R\d|L\d|Python|Java|Gen|Agentic)))([^\[]+?)(?:\s*\[([0-9a-fA-F-]+)\])?$",
        base,
        re.I,
    )
    if m:
        cand = " ".join(m.group(1).split())
        qhint = " ".join(m.group(2).split())
        guid = m.group(3) or ""
    else:
        cand, qhint, guid = base, "", ""
    return {"title": base, "candidate_name": cand, "question_set_hint": qhint, "guid": guid}


def list_local_transcripts(only_today: bool = False, candidate_filter: str = "") -> list:
    today = datetime.date.today()
    out = []
    files = sorted(glob.glob(os.path.join(DOWNLOADS_DIR, "Interview*.txt")), key=os.path.getmtime, reverse=True)
    for p in files:
        if only_today and datetime.date.fromtimestamp(os.path.getmtime(p)) != today:
            continue
        meta = parse_interview_title(p)
        if candidate_filter and candidate_filter.lower() not in meta["candidate_name"].lower():
            continue
        meta["path"] = p
        meta["bytes"] = os.path.getsize(p)
        out.append(meta)
    return out


# ---------------------------------------------------------------------------
# Part 1A & 1B: MS Teams Single-Session Chat Discovery & Transcript Download
# ---------------------------------------------------------------------------

def _wait_for_teams_ready(page: Page) -> None:
    page.goto("https://teams.cloud.microsoft/", wait_until="domcontentloaded", timeout=60000)
    for _ in range(30):
        page.wait_for_timeout(1500)
        try:
            info = page.evaluate(
                """() => ({
                  n: (document.body.innerText || '').length,
                  items: document.querySelectorAll('[role="treeitem"]').length
                })"""
            )
            if info.get("n", 0) > 1000 and info.get("items", 0) > 10:
                break
        except Exception:
            pass
    # Always expand 'Chats' if collapsed
    page.evaluate(
        r"""() => {
          const c = [...document.querySelectorAll('[role="treeitem"]')].find(x =>
            (x.innerText || '').trim().split(/\r?\n/)[0].trim() === 'Chats' &&
            x.getAttribute('aria-expanded') === 'false'
          );
          if (c) c.click();
        }"""
    )
    page.wait_for_timeout(1200)


def cmd_discover_chats(limit: int = 40) -> list:
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            CR_PROFILE, headless=True, viewport={"width": 1440, "height": 900}
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            _wait_for_teams_ready(page)
            titles = page.evaluate(
                r"""(lim) => [...document.querySelectorAll('[role="treeitem"]')]
                  .filter(e => !e.querySelector('[role="treeitem"]'))
                  .map(e => (e.innerText || '').trim().split(/\r?\n/)[0].trim())
                  .filter(t => /^interview\b/i.test(t))
                  .slice(0, lim)""",
                limit,
            )
            dl_files = set(os.listdir(DOWNLOADS_DIR)) if os.path.isdir(DOWNLOADS_DIR) else set()
            results = []
            for t in titles:
                info = parse_interview_title(t)
                prefix = t.split("[")[0].strip().lower()
                info["already_downloaded"] = any(prefix in fn.lower() for fn in dl_files)
                results.append(info)
            return results
        finally:
            ctx.close()


def cmd_download_transcripts(targets: List[str]) -> List[dict]:
    raw_js = open(SP_USERSCRIPT, "r", encoding="utf-8").read()
    wrapped = """(() => {
      if (!/^https:\\/\\/[^/]+\\.sharepoint\\.com\\/.*\\/stream\\.aspx/i.test(location.href)) return;
      function run() {
        try {
    %s
        } catch(e) { window.__tm_err = String(e && e.stack || e); }
      }
      if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', run, {once:true});
      else run();
    })();""" % raw_js

    results = []
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            CR_PROFILE,
            headless=True,
            viewport={"width": 1440, "height": 900},
            accept_downloads=True,
            downloads_path=DOWNLOADS_DIR,
        )
        ctx.add_init_script(wrapped)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            _wait_for_teams_ready(page)

            for target in targets:
                sel = {"found": False}
                for _ in range(12):
                    sel = page.evaluate(
                        r"""(tgt) => {
                          const c = [...document.querySelectorAll('[role="treeitem"]')].find(x =>
                            (x.innerText || '').trim().split(/\r?\n/)[0].trim() === 'Chats' &&
                            x.getAttribute('aria-expanded') === 'false'
                          );
                          if (c) c.click();
                          const items = [...document.querySelectorAll('[role="treeitem"]')].filter(x => {
                            const txt = (x.innerText || '').trim();
                            if (!txt || txt.startsWith('Chats\n')) return false;
                            return txt.split(/\r?\n/)[0].trim().toLowerCase().includes(tgt.toLowerCase());
                          });
                          items.sort((a, b) => (a.innerText||'').length - (b.innerText||'').length);
                          const el = items[0];
                          if (!el) {
                            const seeMore = [...document.querySelectorAll('button,[role="treeitem"]')].find(b => /^see more$/i.test((b.innerText||'').trim()));
                            if (seeMore) seeMore.click();
                            document.querySelectorAll('[role="tree"]').forEach(t => { if (t.scrollHeight > t.clientHeight + 20) t.scrollTop += 400; });
                            return {found: false};
                          }
                          el.scrollIntoView();
                          el.click();
                          return {found: true, text: (el.innerText||'').split(/\r?\n/)[0].trim()};
                        }""",
                        target,
                    )
                    if sel.get("found"):
                        break
                    page.wait_for_timeout(800)

                if not sel.get("found"):
                    raise RuntimeError(f"Teams chat not found: {target!r}")

                key = target.split()[2] if len(target.split()) > 2 else target[:12]
                for _ in range(15):
                    page.wait_for_timeout(400)
                    hdr = page.evaluate("() => document.querySelector('h1,h2,[data-tid*=title]')?.innerText || ''")
                    if key.lower() in (page.title() + " " + hdr).lower():
                        break

                watch = None
                for attempt in range(16):
                    watch = page.evaluate(
                        """() => {
                          const e = [...document.querySelectorAll('button,[role="button"],a')].find(x => /Watch in browser/i.test((x.innerText||'').trim()));
                          if (!e) return null;
                          const r = e.getBoundingClientRect();
                          return {cx: r.x + r.width/2, cy: r.y + r.height/2};
                        }"""
                    )
                    if watch:
                        break
                    if attempt == 0:
                        page.evaluate(
                            """() => {
                              const e = [...document.querySelectorAll('button,[role="button"],a')].find(x => /View recap/i.test((x.innerText||'').trim()));
                              if (e) e.click();
                            }"""
                        )
                    page.wait_for_timeout(1000)
                if not watch:
                    raise RuntimeError(f"No 'Watch in browser' button for {target!r}")

                with ctx.expect_page(timeout=15000) as pinfo:
                    page.mouse.click(watch["cx"], watch["cy"])
                stream = pinfo.value
                try:
                    ready = False
                    for _ in range(50):
                        stream.wait_for_timeout(700)
                        has_btn = stream.evaluate(
                            "() => [...document.querySelectorAll('button')].some(b => (b.innerText||'').trim() === 'Download Text')"
                        )
                        if has_btn:
                            ready = True
                            break
                    if not ready:
                        raise RuntimeError(f"Timed out waiting for SharePoint Download Text on {target!r}")

                    with stream.expect_download(timeout=90000) as dinfo:
                        stream.evaluate(
                            "() => [...document.querySelectorAll('button')].find(b => (b.innerText||'').trim() === 'Download Text').click()"
                        )
                    dl = dinfo.value
                    dest = os.path.join(DOWNLOADS_DIR, dl.suggested_filename)
                    dl.save_as(dest)
                    results.append({"target": target, "path": dest, "bytes": os.path.getsize(dest)})
                    print(f"[download] Saved {dest} ({os.path.getsize(dest)} bytes)", flush=True)
                finally:
                    try:
                        stream.close()
                    except Exception:
                        pass
            return results
        finally:
            ctx.close()


# ---------------------------------------------------------------------------
# Shared InterviewNinja Auth & Helpers (Single Session)
# ---------------------------------------------------------------------------

def _ensure_ff_profile_unlocked() -> None:
    """Remove stale .parentlock copied by sync-profile when no firefox-auth headless PID is alive."""
    import subprocess
    res = subprocess.run(["pgrep", "-f", "firefox.*firefox-auth"], capture_output=True)
    if res.returncode != 0:
        for lf in (".parentlock", "lock"):
            p = os.path.join(FF_PROFILE, lf)
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass


def ninja_login(page: Page) -> dict:
    import time as _t
    page.goto("https://wissen.interviewninja.app/", wait_until="domcontentloaded", timeout=30000)
    logged = False
    last_signin = 0.0
    last_ms = 0.0
    last_tile = 0.0
    for _ in range(50):
        page.wait_for_timeout(900)
        now = _t.monotonic()
        try:
            u = page.url
            txt = page.evaluate("() => document.body?.innerText || ''") or ""
        except Exception:
            continue
        if "wissen.interviewninja.app" in u and ("Start Interview" in txt or "Ongoing Interviews" in txt):
            logged = True
            break
        if "wissen.interviewninja.app" in u and "Sign in" in txt and (now - last_signin) > 12.0:
            try:
                res = page.evaluate(
                    """() => {
                      const btns = Array.from(document.querySelectorAll('button')).filter(b => /Sign in/i.test(b.innerText||''));
                      const vis = btns.find(b => b.offsetWidth > 0 && b.offsetHeight > 0);
                      if (vis) { vis.click(); return true; }
                      return false;
                    }"""
                )
                if res:
                    last_signin = now
            except Exception:
                pass
        elif "auth.interviewninja.app" in u and "Microsoft" in txt and (now - last_ms) > 8.0:
            try:
                page.locator("a,button").filter(has_text="Microsoft").first.evaluate("el => el.click()")
                last_ms = now
            except Exception:
                pass
        elif "login.microsoftonline.com" in u and "rohan" in txt.lower() and (now - last_tile) > 4.0:
            try:
                page.evaluate(
                    """() => {
                      const el = Array.from(document.querySelectorAll('[data-test-id], .tile, div[role="button"]')).find(e => /rohan/i.test(e.innerText||''));
                      if (el) el.click();
                    }"""
                )
                last_tile = now
            except Exception:
                pass
    if not logged:
        raise RuntimeError(
            "InterviewNinja SSO login failed. Refresh desktop Firefox login and run sync-profile first."
        )
    return {"logged_in": True, "url": page.url}


def fetch_bookings_window(page: Page, days_back: int = 45, days_ahead: int = 45) -> list:
    now = datetime.datetime.now().astimezone()
    start_iso = (now - datetime.timedelta(days=days_back)).strftime("%Y-%m-%dT00:00:00+05:30")
    end_iso = (now + datetime.timedelta(days=days_ahead)).strftime("%Y-%m-%dT23:59:59+05:30")
    return page.evaluate(
        """async ({s, e}) => {
          const acct = await (await fetch('/api/account')).json();
          const uid = String(acct.id || acct.userId || '');
          const r = await fetch('/api/bookings/search?page=0&size=100&sort=startDateTime,desc', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
              status: ['BOOKED', 'NOTIFIED', 'DRAFT', 'INTERVIEW_CONDUCTED', 'COMPLETED', 'PROCESSED'],
              users: uid ? [uid] : [],
              startDateTime: s,
              endDateTime: e
            })
          });
          return r.ok ? await r.json() : [];
        }""",
        {"s": start_iso, "e": end_iso},
    )


def _find_eval(qtext: str, evals: list) -> dict:
    qlow = qtext.lower()
    hits = [item for item in evals if item["match"].lower() in qlow]
    if len(hits) != 1:
        raise RuntimeError(f"Expected 1 rubric match, got {len(hits)} for text: {qtext[:160]!r}")
    return hits[0]


def _visible_context_text(page: Page) -> str:
    return page.evaluate(
        "() => { const el = document.querySelector('.context-panel'); return el ? el.innerText.trim() : ''; }"
    )


def _select_pselect_option(page: Page, select_idx: int, option_label: str) -> None:
    ok = page.evaluate(
        """(idx) => {
          const vis = Array.from(document.querySelectorAll('p-select')).filter(el => {
            let p = el; while (p) { if (getComputedStyle(p).display === 'none') return false; p = p.parentElement; }
            return true;
          });
          const el = vis[idx];
          if (!el) return false;
          (el.querySelector('.p-select-dropdown') || el).click();
          return true;
        }""",
        select_idx,
    )
    if not ok:
        raise RuntimeError(f"Visible p-select[{select_idx}] not found")
    page.wait_for_function(
        """(lbl) => Array.from(document.querySelectorAll('.p-select-option,[role="option"]'))
          .some(o => (o.innerText||'').trim().toLowerCase() === lbl.toLowerCase())""",
        arg=option_label,
        polling=60,
        timeout=5000,
    )
    page.evaluate(
        """(lbl) => {
          const opt = Array.from(document.querySelectorAll('.p-select-option,[role="option"]'))
            .find(o => (o.innerText||'').trim().toLowerCase() === lbl.toLowerCase());
          if (opt) opt.click();
        }""",
        option_label,
    )


def _fill_visible_textarea(page: Page, text: str, ph_substr: str = "Feedback") -> None:
    idx = page.evaluate(
        """(phSub) => {
          const tas = Array.from(document.querySelectorAll('textarea')).filter(t => !phSub || (t.placeholder||'').includes(phSub));
          return tas.findIndex(el => {
            let p = el;
            while (p) {
              const cs = getComputedStyle(p);
              if (cs.display === 'none' || cs.visibility === 'hidden') return false;
              p = p.parentElement;
            }
            const r = el.getBoundingClientRect();
            return r.width > 50 && r.height > 20;
          });
        }""",
        ph_substr,
    )
    if idx < 0:
        raise RuntimeError(f"No visible textarea matching {ph_substr!r}")
    sel = f'textarea[placeholder*="{ph_substr}"]' if ph_substr else "textarea"
    loc = page.locator(sel).nth(idx)
    loc.fill(text)
    loc.dispatch_event("input")
    loc.dispatch_event("change")


def _click_visible_button(page: Page, exact_text: str) -> None:
    page.wait_for_function(
        """(txt) => Array.from(document.querySelectorAll('button')).some(b => {
          if ((b.innerText||'').trim() !== txt || b.disabled) return false;
          let p = b; while (p) { const cs = getComputedStyle(p); if (cs.display==='none'||cs.visibility==='hidden') return false; p=p.parentElement; }
          const r = b.getBoundingClientRect(); return r.width > 10 && r.height > 10;
        })""",
        arg=exact_text,
        polling=80,
        timeout=10000,
    )
    page.evaluate(
        """(txt) => {
          const b = Array.from(document.querySelectorAll('button')).find(btn => {
            if ((btn.innerText||'').trim() !== txt || btn.disabled) return false;
            let p = btn; while (p) { const cs = getComputedStyle(p); if (cs.display==='none'||cs.visibility==='hidden') return false; p=p.parentElement; }
            const r = btn.getBoundingClientRect(); return r.width > 10 && r.height > 10;
          });
          if (b) b.click();
        }""",
        exact_text,
    )


# ---------------------------------------------------------------------------
# Part 1C/D: Start Interviews (Single Session + Dynamic Bookings)
# ---------------------------------------------------------------------------

def cmd_start(queries: List[str], question_set: str, level: str, confirm: bool, out_dir: str) -> dict:
    _ensure_ff_profile_unlocked()
    with sync_playwright() as p:
        ctx = p.firefox.launch_persistent_context(FF_PROFILE, headless=True, viewport={"width": 1600, "height": 1000})
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            ninja_login(page)
            bookings = fetch_bookings_window(page)
            pend = page.evaluate("async () => await (await fetch('/api/pending-interviews')).json()") or {}

            matched = []
            for q in queries:
                ql = q.lower()
                b = next(
                    (
                        x for x in bookings
                        if x.get("status") == "BOOKED"
                        and (ql in (x.get("candidateName") or "").lower() or ql in (x.get("candidateEmail") or "").lower())
                    ),
                    None,
                )
                matched.append({"query": q, "booking": b})

            if not confirm:
                return {
                    "mode": "DRY_RUN",
                    "matches": [
                        {
                            "query": m["query"],
                            "name": m["booking"].get("candidateName") if m["booking"] else None,
                            "email": m["booking"].get("candidateEmail") if m["booking"] else None,
                            "interviewSet": (question_set if question_set != "auto" else m["booking"].get("interviewSetName")) if m["booking"] else None,
                            "level": m["booking"].get("levelName") if m["booking"] else level,
                            "slotDate": m["booking"].get("slotDate") if m["booking"] else None,
                        }
                        for m in matched
                    ],
                }

            os.makedirs(out_dir, exist_ok=True)
            started_out = []
            for m in matched:
                b = m["booking"]
                if not b:
                    raise RuntimeError(f"No BOOKED InterviewNinja slot found for {m['query']!r}")
                email = b["candidateEmail"]
                qset = b["interviewSetName"] if question_set == "auto" else question_set
                lvl = (b.get("levelName") or level).title()

                if email.lower() not in {k.lower() for k in pend}:
                    page.goto("https://wissen.interviewninja.app/#/", wait_until="domcontentloaded", timeout=30000)
                    page.wait_for_selector("button:has-text('Start Interview')", timeout=15000)
                    page.locator("button:has-text('Start Interview')").first.evaluate("e => e.click()")
                    page.wait_for_selector("input[name='Email ID']", timeout=10000)
                    page.locator("input[name='Email ID']").first.fill(email)
                    page.wait_for_timeout(900)
                    ac = page.locator(".p-autocomplete-option,[role='option']").first
                    if ac.count():
                        ac.evaluate("e => e.click()")
                    page.wait_for_timeout(400)
                    nm = page.locator("input[placeholder='Enter Name']").first
                    if nm.count() and not (nm.input_value() or "").strip():
                        nm.fill(b["candidateName"])
                    lvl_el = page.locator("[aria-label='Select Level'], .p-select:has-text('Select Level')").first
                    if lvl_el.count():
                        lvl_el.evaluate("e => e.click()")
                        page.wait_for_timeout(500)
                        lo = page.locator(f".p-select-option:has-text('{lvl.split()[0]}'), [role='option']:has-text('{lvl.split()[0]}')").first
                        if lo.count():
                            lo.evaluate("e => e.click()")
                        page.wait_for_timeout(400)
                    si = page.locator("input[name='Interview Set']").first
                    if si.count() and not (si.input_value() or "").strip():
                        si.evaluate("e => e.focus()")
                        si.fill("")
                        si.type(qset.split()[0], delay=25)
                        page.wait_for_timeout(1200)
                        qo = page.locator(f".p-autocomplete-option:has-text('{qset}'), [role='option']:has-text('{qset}')").first
                        if qo.count():
                            qo.evaluate("e => e.click()")
                        page.wait_for_timeout(400)
                    page.evaluate(
                        """() => {
                          const btns = [...document.querySelectorAll('button')].filter(b => (b.innerText||'').trim() === 'Start' && !b.disabled);
                          const fb = btns.find(b => b.closest('form, .p-drawer, .mat-drawer, [class*="drawer"], [class*="modal"]')) || btns[0];
                          if (fb) fb.click();
                        }"""
                    )
                    page.wait_for_timeout(3500)

                pend = page.evaluate("async () => await (await fetch('/api/pending-interviews')).json()") or {}
                info = pend.get(email) or pend.get(email.lower())
                if not info:
                    raise RuntimeError(f"Failed starting {email}")
                iid = info["id"]
                qs = page.evaluate(f"async () => await (await fetch('/api/interviewquestions1/{iid}/1')).json()")
                qpath = os.path.join(out_dir, f"ninja_questions_{iid}.json")
                with open(qpath, "w") as f:
                    json.dump({"interview": info, "questions": qs}, f, indent=2)
                started_out.append({
                    "name": b["candidateName"],
                    "email": email,
                    "interview_id": iid,
                    "interviewSet": (info.get("interviewSet") or {}).get("name"),
                    "question_count": len(qs.get("interviewQuestions") or []),
                    "questions_file": qpath,
                })
            return {"mode": "STARTED", "interviews": started_out}
        finally:
            ctx.close()


# ---------------------------------------------------------------------------
# Part 2A: Programmatic Fetch & Pre-flight Validator
# ---------------------------------------------------------------------------

def cmd_fetch_questions(interview_ids: List[str], all_pending: bool, out_dir: str) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    _ensure_ff_profile_unlocked()
    with sync_playwright() as p:
        ctx = p.firefox.launch_persistent_context(FF_PROFILE, headless=True, viewport={"width": 1600, "height": 1000})
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            ninja_login(page)
            pend = page.evaluate("async () => await (await fetch('/api/pending-interviews')).json()") or {}
            if all_pending:
                targets = [(str(v["id"]), v) for v in pend.values()]
            else:
                by_id = {str(v["id"]): v for v in pend.values()}
                targets = [(str(iid), by_id.get(str(iid))) for iid in interview_ids]
            out = {}
            for iid, info in targets:
                qs = page.evaluate(f"async () => await (await fetch('/api/interviewquestions1/{iid}/1')).json()")
                fb = page.evaluate(f"async () => await (await fetch('/api/question-full-feedback/{iid}')).json()")
                qpath = os.path.join(out_dir, f"ninja_questions_{iid}.json")
                payload = {"interview": info, "questions": qs, "existing_feedback": fb}
                with open(qpath, "w") as f:
                    json.dump(payload, f, indent=2)
                out[iid] = {
                    "email": info.get("candidateEmail") if info else None,
                    "set": (info.get("interviewSet") or {}).get("name") if info else None,
                    "minQuestFeedbackChar": (info.get("interviewSet") or {}).get("minQuestFeedbackChar") if info else None,
                    "minFinalFeedbackChar": (info.get("interviewSet") or {}).get("minFinalFeedbackChar") if info else None,
                    "count": len(qs.get("interviewQuestions") or []),
                    "file": qpath,
                }
            return out
        finally:
            ctx.close()


def validate_eval_spec(spec: List[dict], qdir: str, allow_timings: bool = False) -> dict:
    report = []
    for cand in spec:
        verdict = cand["verdict"].upper()
        if verdict not in VERDICT_LABELS:
            raise ValueError(f"{cand['label']}: invalid verdict {verdict!r}")
        ffb = cand.get("final_feedback", "").strip()
        if not allow_timings and re.search(r"\b\d{1,2}:\d{2}\b", ffb):
            raise ValueError(f"{cand['label']}: final_feedback contains forbidden timing/timestamp")
        iid = str(cand.get("interview_id", ""))
        qfile = cand.get("questions_file") or (os.path.join(qdir, f"ninja_questions_{iid}.json") if iid else "")
        min_q, min_f = 50, 200
        qs = None
        if qfile and os.path.exists(qfile):
            jd = json.load(open(qfile))
            iset = (jd.get("interview") or {}).get("interviewSet") or {}
            min_q = iset.get("minQuestFeedbackChar") or 50
            min_f = iset.get("minFinalFeedbackChar") or 200
            qs = (jd.get("questions") or {}).get("interviewQuestions") or []
        if len(ffb) < min_f:
            raise ValueError(f"{cand['label']}: final_feedback len={len(ffb)} < {min_f}")
        for ev in cand.get("evals", []):
            if ev["rating"] not in RATING_VALUES:
                raise ValueError(f"{cand['label']} {ev['key']}: invalid rating {ev['rating']!r}")
            for ck in ev["checks"]:
                if ck not in RATING_VALUES:
                    raise ValueError(f"{cand['label']} {ev['key']}: invalid check {ck!r}")
            if len(ev["feedback"].strip()) < min_q:
                raise ValueError(f"{cand['label']} {ev['key']}: feedback len={len(ev['feedback'])} < {min_q}")
            if not allow_timings and re.search(r"\b\d{1,2}:\d{2}\b", ev["feedback"]):
                raise ValueError(f"{cand['label']} {ev['key']}: feedback contains forbidden timing/timestamp")
        if qs is not None:
            assert len(cand["evals"]) == len(qs), f"{cand['label']}: eval count {len(cand['evals'])} != {len(qs)}"
            for q in qs:
                hits = [e for e in cand["evals"] if e["match"].lower() in q["description"].lower()]
                if len(hits) != 1:
                    raise ValueError(f"{cand['label']} qid={q['questionId']} matched {len(hits)} evals")
                if len(hits[0]["checks"]) != len(q.get("answerChecks") or []):
                    raise ValueError(f"{cand['label']} {hits[0]['key']}: AC count mismatch")
        report.append({"label": cand["label"], "email": cand["email"], "evals": len(cand.get("evals", [])), "valid": True})
    return {"validated": report}


# ---------------------------------------------------------------------------
# Part 2 & Part 3: Single-Session Browser Fill, Save, Preview & Submit
# ---------------------------------------------------------------------------

def cmd_submit_feedback(
    spec: List[dict],
    preview_ratings: bool = False,
    submit_final: bool = False,
    submit_only: bool = False,
) -> dict:
    os.makedirs(SHOT_DIR, exist_ok=True)
    _ensure_ff_profile_unlocked()
    with sync_playwright() as p:
        ctx = p.firefox.launch_persistent_context(FF_PROFILE, headless=True, viewport={"width": 1600, "height": 1000})
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            posts: List[tuple] = []
            puts: List[tuple] = []

            def on_resp(r):
                if "/api/question-full-feedback" in r.url and r.request.method == "POST":
                    posts.append((r.status, r.url))
                elif "/api/interviews" in r.url and r.request.method == "PUT":
                    puts.append((r.status, r.url))

            page.on("response", on_resp)
            ninja_login(page)
            out = {}

            for cand in spec:
                email = cand["email"]
                label = cand["label"]
                evals = cand.get("evals", [])
                verdict = cand["verdict"].upper()
                ffb = cand["final_feedback"].strip()

                page.goto("https://wissen.interviewninja.app/#/", wait_until="domcontentloaded", timeout=30000)
                page.wait_for_selector("button:has-text('Resume')", timeout=15000)
                clicked = page.evaluate(
                    """(em) => {
                      const rows = Array.from(document.querySelectorAll('tr'));
                      const row = rows.find(r => (r.innerText||'').toLowerCase().includes(em.toLowerCase()));
                      if (!row) return false;
                      const b = Array.from(row.querySelectorAll('button')).find(x => (x.innerText||'').trim() === 'Resume');
                      if (!b) return false;
                      b.click();
                      return true;
                    }""",
                    email,
                )
                if not clicked:
                    raise RuntimeError(f"Ongoing Resume button missing for {email}")
                page.wait_for_function("() => (document.querySelector('.context-panel')?.innerText||'').trim().length > 20", polling=100, timeout=15000)

                saved = []
                if not submit_only:
                    visited = set()
                    for idx_q in range(len(evals)):
                        qtext = _visible_context_text(page)
                        ev = _find_eval(qtext, evals)
                        if ev["key"] in visited:
                            raise RuntimeError(f"Duplicate question visited: {ev['key']}")
                        visited.add(ev["key"])

                        for c_i, c_val in enumerate(ev["checks"]):
                            _select_pselect_option(page, c_i, c_val)

                        rid = RATING_RADIO[ev["rating"]]
                        page.evaluate(
                            """(rid) => {
                              const lbl = document.querySelector(`label[for="${rid}"]`);
                              const inp = document.getElementById(rid);
                              if (lbl) lbl.click();
                              else if (inp) inp.click();
                            }""",
                            rid,
                        )
                        _fill_visible_textarea(page, ev["feedback"], "Feedback")
                        before = len(posts)
                        _click_visible_button(page, "Save & Next")
                        for _ in range(50):
                            page.wait_for_timeout(150)
                            if len(posts) > before:
                                break
                        if len(posts) == before or posts[-1][0] not in (200, 201):
                            raise RuntimeError(f"Save failed on {label}/{ev['key']}")
                        if idx_q < len(evals) - 1:
                            page.wait_for_function(
                                "(prev) => (document.querySelector('.context-panel')?.innerText||'').trim() !== prev",
                                arg=qtext,
                                polling=80,
                                timeout=8000,
                            )
                        saved.append(ev["key"])
                        print(f"[{label}] {idx_q+1}/{len(evals)} {ev['key']} -> {ev['rating']} (HTTP {posts[-1][0]})", flush=True)

                    page.screenshot(path=f"{SHOT_DIR}/ninja-saved-{label}.png", full_page=False)

                if preview_ratings or submit_final or submit_only:
                    _click_visible_button(page, "Ratings")
                    _click_visible_button(page, "Okay")
                    _click_visible_button(page, "Final Feedback")
                    vlbl = VERDICT_LABELS[verdict]
                    page.wait_for_selector(f".feedback-option:has-text('{vlbl}')", timeout=15000)
                    page.evaluate(
                        """(vl) => {
                          const opt = Array.from(document.querySelectorAll('.feedback-option')).find(el => (el.innerText||'').includes(vl));
                          if (opt) opt.click();
                        }""",
                        vlbl,
                    )
                    _fill_visible_textarea(page, ffb, "")
                    page.screenshot(path=f"{SHOT_DIR}/ninja-final-{label}.png", full_page=True)

                    if submit_final or submit_only:
                        before_put = len(puts)
                        _click_visible_button(page, "Save")
                        _click_visible_button(page, "Okay")
                        for _ in range(50):
                            page.wait_for_timeout(200)
                            if len(puts) > before_put:
                                break
                        if len(puts) == before_put or puts[-1][0] not in (200, 201):
                            raise RuntimeError(f"Final submit failed for {label}")
                        page.wait_for_selector("text=Feedback Submitted", timeout=15000)
                        page.screenshot(path=f"{SHOT_DIR}/ninja-submitted-{label}.png", full_page=True)
                        print(f"[{label}] SUBMITTED FINAL VERDICT={vlbl} (HTTP {puts[-1][0]})", flush=True)

                out[label] = {"email": email, "saved_questions": len(saved), "submitted": bool(submit_final or submit_only), "verdict": verdict}

            pend_after = page.evaluate("async () => await (await fetch('/api/pending-interviews')).json()")
            return {"results": out, "pending_after": pend_after}
        finally:
            ctx.close()


def main():
    ap = argparse.ArgumentParser(description="Ninja Automation Revamped — Unified Fast CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("discover", help="Part 1A: Discover MS Teams interview chats & check local transcripts")
    p_dl = sub.add_parser("download", help="Part 1B: Batch-download Teams transcripts in a single browser session")
    p_dl.add_argument("--target", action="append", required=True, help="Chat title substring (repeatable or ';;'-separated)")

    p_st = sub.add_parser("start", help="Part 1D: Lookup bookings (+/-45d) & start interviews on InterviewNinja")
    p_st.add_argument("--candidate", action="append", required=True, help="Candidate name or email (repeatable)")
    p_st.add_argument("--question-set", default="auto", help="Override Question Set or 'auto' from booking")
    p_st.add_argument("--level", default="Intermediate")
    p_st.add_argument("--confirm", action="store_true", help="Actually click Start (default is --dry-run)")
    p_st.add_argument("--out-dir", default="/tmp")

    p_fq = sub.add_parser("fetch-questions", help="Part 2A: Dump live questions, answer checks, and constraints")
    p_fq.add_argument("--interview-id", action="append", default=[])
    p_fq.add_argument("--all-pending", action="store_true")
    p_fq.add_argument("--out-dir", default="/tmp")

    p_val = sub.add_parser("validate", help="Part 2B: Validate eval JSON strictly (1:1 match, lengths, zero timings)")
    p_val.add_argument("--eval-file", required=True)
    p_val.add_argument("--qdir", default="/tmp")
    p_val.add_argument("--allow-timings", action="store_true")

    p_sub = sub.add_parser("submit-feedback", help="Part 2 & Part 3: Validate + fill rubrics + save or submit")
    p_sub.add_argument("--eval-file", required=True)
    p_sub.add_argument("--qdir", default="/tmp")
    p_sub.add_argument("--allow-timings", action="store_true")
    p_sub.add_argument("--preview-ratings", action="store_true")
    p_sub.add_argument("--submit", action="store_true")
    p_sub.add_argument("--submit-only", action="store_true")

    args = ap.parse_args()
    if args.cmd == "discover":
        print(json.dumps({"chats": cmd_discover_chats(), "local": list_local_transcripts()}, indent=2))
    elif args.cmd == "download":
        tgts = [x.strip() for raw in args.target for x in raw.split(";;") if x.strip()]
        print(json.dumps({"downloaded": cmd_download_transcripts(tgts)}, indent=2))
    elif args.cmd == "start":
        print(json.dumps(cmd_start(args.candidate, args.question_set, args.level, args.confirm, args.out_dir), indent=2))
    elif args.cmd == "fetch-questions":
        print(json.dumps(cmd_fetch_questions(args.interview_id, args.all_pending, args.out_dir), indent=2))
    elif args.cmd == "validate":
        spec = json.load(open(args.eval_file))
        spec = spec if isinstance(spec, list) else [spec]
        print(json.dumps(validate_eval_spec(spec, args.qdir, args.allow_timings), indent=2))
    elif args.cmd == "submit-feedback":
        spec = json.load(open(args.eval_file))
        spec = spec if isinstance(spec, list) else [spec]
        validate_eval_spec(spec, args.qdir, args.allow_timings)
        print(json.dumps(cmd_submit_feedback(spec, args.preview_ratings, args.submit, args.submit_only), indent=2))


if __name__ == "__main__":
    main()
