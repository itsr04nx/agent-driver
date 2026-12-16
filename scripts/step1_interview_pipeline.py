#!/usr/bin/env python3
"""
Step 1 of InterviewNinja Automation:
  Teams Chat Discovery -> User Confirmation -> Transcript Download -> InterviewNinja Start (Dry-Run by default)

Runs inside ff-rohan with:
  PLAYWRIGHT_BROWSERS_PATH=/config/agent-driver/browsers
  HOME=/config (as uid 1000)
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, "/config/agent-driver/pylibs")
from playwright.sync_api import sync_playwright

FF_PROFILE = "/config/agent-driver/profiles/firefox-auth"
CR_PROFILE = "/config/agent-driver/profiles/chromium-teams-inject"
DOWNLOADS_DIR = "/config/Downloads"
SHOT_DIR = "/config/agent-driver/screenshots"

KNOWN_EMAILS = {
    "mohit singhal": "singhalmohit234@gmail.com",
    "rukhsar fatima": "fatimarukhsar318@gmail.com",
}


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
        cand = base
        qhint = ""
        guid = ""
    return {
        "title": base,
        "candidate_name": cand,
        "question_set_hint": qhint,
        "guid": guid,
        "email": KNOWN_EMAILS.get(cand.lower(), ""),
    }


def list_local_transcripts(only_today: bool = False, candidate_filter: str = "") -> list:
    import datetime
    today_date = datetime.date.today()
    out = []
    files = sorted(glob.glob(os.path.join(DOWNLOADS_DIR, "Interview*.txt")), key=lambda p: os.path.getmtime(p), reverse=True)
    for p in files:
        if only_today and datetime.date.fromtimestamp(os.path.getmtime(p)) != today_date:
            continue
        meta = parse_interview_title(p)
        if candidate_filter and candidate_filter.lower() not in meta["candidate_name"].lower():
            continue
        meta["path"] = p
        meta["bytes"] = os.path.getsize(p)
        out.append(meta)
    return out


def discover_teams_chats(limit: int = 25) -> list:
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            CR_PROFILE, headless=True, viewport={"width": 1440, "height": 900}
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto("https://teams.cloud.microsoft/", wait_until="domcontentloaded", timeout=60000)
            for _ in range(20):
                page.wait_for_timeout(2000)
                page.evaluate("""() => {
                  const c = [...document.querySelectorAll('[role="treeitem"]')].find(x =>
                    (x.innerText||'').trim().split(/\r?\n/)[0].trim() === 'Chats' && x.getAttribute('aria-expanded')==='false'
                  );
                  if (c) c.click();
                }""")
                cnt = page.evaluate("() => document.querySelectorAll('[role=\"treeitem\"]').length")
                if cnt > 20:
                    break
            titles = page.evaluate(
                """(lim) => [...document.querySelectorAll('[role="treeitem"]')]
                  .map(e => (e.innerText || '').trim().split('\\n')[0].trim())
                  .filter(t => /interview/i.test(t))
                  .slice(0, lim)""",
                limit,
            )
            dl_files = set(os.listdir(DOWNLOADS_DIR)) if os.path.isdir(DOWNLOADS_DIR) else set()
            results = []
            for t in titles:
                info = parse_interview_title(t)
                info["already_downloaded"] = any(t.split("[")[0].strip().lower() in fn.lower() for fn in dl_files)
                results.append(info)
            return results
        finally:
            ctx.close()


def download_teams_transcript(chat_title: str) -> dict:
    env = dict(os.environ)
    env["TARGET_CHAT"] = chat_title
    env["LABEL"] = re.sub(r"[^a-zA-Z0-9_-]", "_", chat_title[:32])
    res = subprocess.run(
        ["python3", "/config/agent-driver/scripts/cr_download_any.py"],
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
    )
    return {
        "chat_title": chat_title,
        "exit_code": res.returncode,
        "stdout_tail": res.stdout[-800:],
        "stderr_tail": res.stderr[-400:],
    }


def ninja_login(page) -> dict:
    bookings = []
    def on_resp(r):
        if "wissen.interviewninja.app/api/bookings/search" in r.url and r.status == 200:
            try:
                data = r.json()
                if isinstance(data, list):
                    bookings.extend(data)
            except Exception:
                pass
    page.on("response", on_resp)
    page.goto("https://wissen.interviewninja.app/", wait_until="domcontentloaded", timeout=30000)
    logged = False
    for _ in range(35):
        page.wait_for_timeout(1000)
        try:
            txt = page.evaluate("() => document.body?.innerText||''")
            if "Start Interview" in txt or "Ongoing Interviews" in txt:
                logged = True
                break
            if page.locator("button.btn.btn-primary.rounded").count() and "Sign in" in txt:
                page.locator("button.btn.btn-primary.rounded").first.evaluate("el => el.click()")
                break
        except Exception:
            pass
    if not logged:
        for _ in range(30):
            page.wait_for_timeout(1200)
            try:
                u = page.url
                txt = page.evaluate("() => document.body?.innerText||''")
            except Exception:
                continue
            if "auth.interviewninja.app" in u and "Microsoft" in txt:
                try:
                    page.locator("a,button").filter(has_text="Microsoft").first.evaluate("el => el.click()")
                except Exception:
                    pass
            elif "wissen.interviewninja.app" in u and ("Start Interview" in txt or "Ongoing Interviews" in txt):
                logged = True
                break
    page.wait_for_timeout(1500)
    return {"logged_in": logged, "bookings_captured": bookings, "url": page.url}


def dry_run_or_start_ninja(candidates: list, question_set: str, level: str, confirm_submit: bool = False) -> dict:
    os.makedirs(SHOT_DIR, exist_ok=True)
    with sync_playwright() as p:
        ctx = p.firefox.launch_persistent_context(
            FF_PROFILE, headless=True, viewport={"width": 1440, "height": 900}
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            login_res = ninja_login(page)
            if not login_res["logged_in"]:
                raise RuntimeError("Could not authenticate into wissen.interviewninja.app (refresh GUI Firefox login first)")

            # Switch to Today's Interviews tab cleanly via JS click
            today_tab = page.locator(".hd-tab:has-text(\"Today's Interviews\")").first
            if today_tab.count():
                today_tab.evaluate("el => el.click()")
                page.wait_for_timeout(2000)

            today_bookings = login_res["bookings_captured"]
            # Query bookings explicitly in browser context for today/month if needed
            rows_txt = page.evaluate("() => [...document.querySelectorAll('tr, .p-datatable-tbody tr')].map(r => (r.innerText||'').replace(/\\s+/g,' ').trim())")

            # Inspect Start Interview drawer + Interview Set autocomplete for question_set
            qset_matches = []
            plan = []
            start_btn = page.locator("button:has-text('Start Interview')").first
            if start_btn.count():
                start_btn.evaluate("el => el.click()")
                page.wait_for_timeout(1500)

                first_c = candidates[0] if candidates else {"email": "", "candidate_name": ""}
                email_inp = page.locator("input[name='Email ID']").first
                if email_inp.count() and first_c.get("email"):
                    email_inp.fill(first_c["email"])
                    page.wait_for_timeout(900)
                    ac_em = page.locator(".p-autocomplete-option, [role='option']").first
                    if ac_em.count() and "@" in (ac_em.inner_text() or ""):
                        ac_em.evaluate("e => e.click()")
                        page.wait_for_timeout(400)

                name_inp = page.locator("input[placeholder='Enter Name']").first
                if name_inp.count() and first_c.get("candidate_name") and not (name_inp.input_value() or "").strip():
                    name_inp.fill(first_c["candidate_name"])

                # Pick Level * before querying Interview Set * (required so Interview Set filters populate!)
                lvl_sel = page.locator("[aria-label='Select Level'], .p-select:has-text('Select Level')").first
                if lvl_sel.count():
                    lvl_sel.evaluate("e => e.click()")
                    page.wait_for_timeout(800)
                    lvl_opt = page.locator(f".p-select-option:has-text('{level.split()[0]}'), [role='option']:has-text('{level.split()[0]}')").first
                    if lvl_opt.count():
                        lvl_opt.evaluate("e => e.click()")
                        page.wait_for_timeout(800)

                set_inp = page.locator("input[name='Interview Set']").first
                if set_inp.count():
                    kw = "Python" if "python" in question_set.lower() else question_set.split()[0]
                    set_inp.evaluate("e => { e.focus(); }")
                    set_inp.fill("")
                    set_inp.type(kw, delay=40)
                    page.wait_for_timeout(1800)
                    qset_matches = page.evaluate(
                        """() => [...document.querySelectorAll('.p-autocomplete-option, [role="option"], .p-autocomplete-items li')]
                          .map(o => (o.innerText || '').trim()).filter(t => t && !/no results/i.test(t) && !/@/.test(t))"""
                    )

                shot_path = os.path.join(SHOT_DIR, "ninja-step1-dryrun.png")
                page.screenshot(path=shot_path)
                # Close drawer without submitting
                page.keyboard.press("Escape")
                page.wait_for_timeout(400)

            for c in candidates:
                em = (c.get("email") or "").lower()
                matched_booking = next(
                    (b for b in today_bookings if (b.get("candidateEmail") or "").lower() == em),
                    None,
                )
                entry = {
                    "candidate_name": c.get("candidate_name"),
                    "email": c.get("email"),
                    "chat_question_hint": c.get("question_set_hint"),
                    "selected_question_set": matched_booking.get("interviewSetName") if matched_booking and question_set.lower() in ("auto", "r1 python", "python r1") else question_set,
                    "portal_available_question_sets": qset_matches,
                    "level": level,
                    "booked_today_match": {
                        "id": matched_booking.get("id"),
                        "status": matched_booking.get("status"),
                        "interviewSetId": matched_booking.get("interviewSetId"),
                        "interviewSetName": matched_booking.get("interviewSetName"),
                        "startDateTime": matched_booking.get("startDateTime"),
                    } if matched_booking else None,
                    "mode": "CONFIRM_SUBMIT" if confirm_submit else "DRY_RUN",
                    "started": False,
                }
                if confirm_submit and matched_booking:
                    page.goto("https://wissen.interviewninja.app/#/", wait_until="domcontentloaded", timeout=30000)
                    page.wait_for_timeout(1800)
                    ttab = page.locator(".hd-tab:has-text(\"Today's Interviews\")").first
                    if ttab.count():
                        ttab.evaluate("e => e.click()")
                        page.wait_for_timeout(1800)
                    row_start = page.locator(f"tr:has-text('{c['email']}') button:has-text('Start')").first
                    if row_start.count():
                        row_start.evaluate("el => el.click()")
                        page.wait_for_timeout(2000)
                        drawer_res = page.evaluate("""() => {
                          const candBtns = [...document.querySelectorAll('button')].filter(b => (b.innerText||'').trim() === 'Start');
                          const formBtn = candBtns.find(b => b.closest('form, .p-drawer, .mat-drawer, [class*="drawer"], [class*="modal"], [class*="sidebar"]')) || candBtns[0];
                          if (!formBtn) return {ok: false};
                          formBtn.scrollIntoView();
                          formBtn.click();
                          return {ok: true};
                        }""")
                        page.wait_for_timeout(4500)
                        entry["started"] = bool(drawer_res.get("ok"))
                        entry["post_start_url"] = page.url
                plan.append(entry)

            return {
                "portal_url": page.url,
                "portal_logged_in": True,
                "today_rows_count": len(rows_txt),
                "screenshot": "/config/agent-driver/screenshots/ninja-step1-dryrun.png",
                "candidates": plan,
            }
        finally:
            ctx.close()


def main():
    ap = argparse.ArgumentParser(description="Step 1 Automation: Teams Transcripts + InterviewNinja Start")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_loc = sub.add_parser("list-local", help="List downloaded interview transcripts and parsed metadata")
    p_loc.add_argument("--today", action="store_true", help="Only transcripts downloaded/modified today")
    p_ch = sub.add_parser("discover-chats", help="Discover Interview chats in MS Teams before confirming download")
    p_dl = sub.add_parser("download", help="Download confirmed Teams chat transcript(s)")
    p_dl.add_argument("--target", required=True, help="Exact Teams chat title")

    p_st = sub.add_parser("ninja-start", help="Dry-run or start interviews on wissen.interviewninja.app")
    p_st.add_argument("--question-set", default="Python R1", help="Question Set name (confirm with user first)")
    p_st.add_argument("--level", default="Intermediate (>4 and <=8 years)")
    p_st.add_argument("--today", action="store_true", help="Only process transcripts from today")
    p_st.add_argument("--email", action="append", default=[], help="Optional extra candidate email")
    p_st.add_argument("--name", action="append", default=[], help="Optional extra candidate name")
    p_st.add_argument("--confirm", action="store_true", help="Actually click Start (default is dry-run)")

    args = ap.parse_args()
    if args.cmd == "list-local":
        print(json.dumps(list_local_transcripts(only_today=args.today), indent=2))
    elif args.cmd == "discover-chats":
        print(json.dumps(discover_teams_chats(), indent=2))
    elif args.cmd == "download":
        print(json.dumps(download_teams_transcript(args.target), indent=2))
    elif args.cmd == "ninja-start":
        cands = list_local_transcripts(only_today=args.today)
        if args.email:
            cands = [
                {
                    "candidate_name": (args.name[i] if i < len(args.name) else args.email[i].split("@")[0]),
                    "email": args.email[i],
                    "question_set_hint": args.question_set,
                }
                for i in range(len(args.email))
            ]
        print(json.dumps(dry_run_or_start_ninja(cands, args.question_set, args.level, confirm_submit=args.confirm), indent=2))


if __name__ == "__main__":
    main()
