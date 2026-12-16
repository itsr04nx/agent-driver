#!/usr/bin/env python3
"""
Step 2 & Step 3 of InterviewNinja Automation (Playwright Browser Automation).

Supports both:
  - Reusable JSON config (`--eval-file /path/to/eval.json`) for ANY future candidate/question-set
  - Built-in reference presets (`--candidate mohit|rukhsar|both`)
  - Subcommands / modes:
      fetch-questions --interview-id <ID> [--out /tmp/questions.json]
      run (--eval-file <JSON> | --candidate ...) [--preview-ratings] [--submit] [--submit-only]

Safety Guardrail:
  - By default (Part 2), clicks ONLY 'Save & Next' per question (NEVER submits final interview).
  - Part 3 (final verdict selection + 'Save' -> 'Okay' -> PUT /api/interviews) runs ONLY when `--submit` or `--submit-only` is explicitly passed after user approval.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, "/config/agent-driver/pylibs")
sys.path.insert(0, "/config/agent-driver/scripts")
from playwright.sync_api import sync_playwright
import step1_interview_pipeline as s1

SHOT_DIR = s1.SHOT_DIR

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

# Built-in reference calibration from Dec 16, 2026 R1 Python runs
MOHIT_EVALS = [
    {
        "match": "PhoneDirectory",
        "key": "3270257_PhoneDirectory",
        "checks": ["Satisfactory"],
        "rating": "Satisfactory",
        "feedback": (
            "Not directly asked verbatim in this live session (focused on DBaaS OpenStack/Temporal project, "
            "recursive nested-list coding, data discussion, and backend architecture). 5.2 yrs strong Python "
            "Django/FastAPI service design experience and great communication; baseline rated Satisfactory."
        ),
    },
    {
        "match": "parent members in the child class",
        "key": "3270261_ParentMembers",
        "checks": ["Satisfactory", "Satisfactory"],
        "rating": "Satisfactory",
        "feedback": (
            "Not directly asked verbatim during this live session (time focused on DBaaS engineering, live coding, "
            "and Python backend architecture). Candidate communicated clearly throughout with really good hands-on "
            "backend experience; baseline rated Satisfactory."
        ),
    },
    {
        "match": "DataFrame with Department and Salary",
        "key": "3270253_DataFrameSalary",
        "checks": ["Satisfactory"],
        "rating": "Satisfactory",
        "feedback": (
            "Asked live (around 00:32-00:40). Candidate transparently explained his 5.2 yrs experience centers on "
            "Python backend/Django/FastAPI/DBaaS infrastructure rather than Pandas DataFrames, and clearly articulated "
            "the SQL GROUP BY aggregation logic conceptually. Great communicator and solid engineering depth."
        ),
    },
    {
        "match": "50GB log file",
        "key": "3270256_50GBLog",
        "checks": ["Satisfactory"],
        "rating": "Satisfactory",
        "feedback": (
            "Not directly asked verbatim as local file I/O (candidate walked through Kafka, Flink, NiFi, and "
            "Postgres WAL replication pipelines in his DBaaS project with strong clarity). Baseline rated "
            "Satisfactory for mandatory rubric completion."
        ),
    },
    {
        "match": "nested list, but the nesting can be entirely random",
        "key": "3270252_FlattenNestedList",
        "checks": ["Excellent"],
        "rating": "Excellent",
        "feedback": (
            "Asked live (00:23-00:31). Candidate clearly explained his recursive approach using isinstance(item, list), "
            "immediately caught the .append vs .extend nuance when cued, and delivered a clean working flat-list "
            "implementation while communicating his thought process very well."
        ),
    },
    {
        "match": "list comprehension",
        "key": "3270259_ListComprehension",
        "checks": ["Satisfactory", "Satisfactory", "Satisfactory"],
        "rating": "Satisfactory",
        "feedback": (
            "Not asked as a separate standalone question; candidate briefly wrote an inline loop/comprehension "
            "transformation during coding discussion around 00:35. Clear explanation and baseline rated Satisfactory."
        ),
    },
    {
        "match": "deep and shallow copies",
        "key": "3270258_DeepShallowCopy",
        "checks": ["Satisfactory", "Satisfactory"],
        "rating": "Satisfactory",
        "feedback": (
            "Not directly asked verbatim during this 50-minute interview (session focused on 5.2 yrs DBaaS backend "
            "architecture, recursive list flattening, and API/data workflows). Baseline rated Satisfactory."
        ),
    },
    {
        "match": "Production Database",
        "key": "3270255_ProdDBTesting",
        "checks": ["Excellent"],
        "rating": "Excellent",
        "feedback": (
            "While formal mock unit testing wasn't asked verbatim, candidate demonstrated really strong production "
            "database engineering experience — building an in-house DBaaS on OpenStack/K8s with Postgres WAL "
            "replication, HAProxy/Keepalived failover, Temporal/Argo workflows, and automated backups. Great communicator."
        ),
    },
    {
        "match": "ETL script that connects to a database",
        "key": "3270254_ETLDBClose",
        "checks": ["Excellent"],
        "rating": "Excellent",
        "feedback": (
            "Not directly asked verbatim in this call. Overall assessment: Must Hire — Mohit brings 5.2 yrs of "
            "strong Python/Django/FastAPI and production DBaaS infrastructure experience, solves coding problems "
            "methodically, and is a really clear, confident communicator."
        ),
    },
]

RUKHSAR_EVALS = [
    {
        "match": "DataFrame with Department and Salary",
        "key": "3270253_DataFrameSalary",
        "checks": ["Satisfactory"],
        "rating": "Satisfactory",
        "feedback": (
            "Not tested as a live Pandas groupby snippet during this call. Candidate walked clearly through her J&J "
            "shipping-lane optimization project (Databricks + SQLite SQL KPIs/aggregations) and accurately contrasted "
            "homogeneous NumPy arrays vs Python lists (00:24); baseline rated Satisfactory."
        ),
    },
    {
        "match": "50GB log file",
        "key": "3270256_50GBLog",
        "checks": ["Excellent"],
        "rating": "Excellent",
        "feedback": (
            "Asked live (00:30-00:33). Immediately explained not loading the 50GB file into memory via readlines() on "
            "8GB RAM; proposed streaming line-by-line / chunked processing while keeping only running summaries in "
            "memory. Strong practical systems awareness and very clear explanation."
        ),
    },
    {
        "match": "deep and shallow copies",
        "key": "3270258_DeepShallowCopy",
        "checks": ["Satisfactory", "Satisfactory"],
        "rating": "Satisfactory",
        "feedback": (
            "Not directly asked verbatim in this live call (session focused on iterative nested-list coding, NumPy "
            "vs lists, list comprehensions/generators, 50GB streaming I/O, DB exception safety, and LangChain/Redis "
            "LLM Foundry architecture). Baseline rated Satisfactory."
        ),
    },
    {
        "match": "nested list, but the nesting can be entirely random",
        "key": "3270252_FlattenNestedList",
        "checks": ["Excellent"],
        "rating": "Excellent",
        "feedback": (
            "Asked live (00:11-00:24). Deliberately chose an iterative stack-based solution over recursion to handle "
            "arbitrary nesting depth cleanly; used isinstance(item, list) and accurately contrasted it with type() "
            "for subclass support. Quickly fixed an indentation slip and explained every step clearly."
        ),
    },
    {
        "match": "ETL script that connects to a database",
        "key": "3270254_ETLDBClose",
        "checks": ["Excellent"],
        "rating": "Excellent",
        "feedback": (
            "Asked live (00:33-00:35). Accurately explained wrapping DB operations in try/finally (closing inside "
            "finally) as well as using Python's 'with' context manager so DB connections always close on exceptions "
            "and never leak pooled connections."
        ),
    },
    {
        "match": "parent members in the child class",
        "key": "3270261_ParentMembers",
        "checks": ["Satisfactory", "Satisfactory"],
        "rating": "Satisfactory",
        "feedback": (
            "Not directly asked verbatim during this live session. Candidate demonstrated clear OOP/inheritance "
            "understanding when defending isinstance() subclass behavior during coding (00:17) and production "
            "FastAPI/Django backend design; baseline rated Satisfactory."
        ),
    },
    {
        "match": "PhoneDirectory",
        "key": "3270257_PhoneDirectory",
        "checks": ["Excellent"],
        "rating": "Excellent",
        "feedback": (
            "Not directly asked verbatim (live coding covered iterative Flatten Nested List). Candidate has really "
            "strong 4+ yrs Full-Stack Python (FastAPI/Django/React/Next.js) plus GenAI/LangChain/LLM Foundry + Redis "
            "MD5 caching & OAuth2 experience at Straive, and is a great communicator."
        ),
    },
    {
        "match": "child of another class",
        "key": "3270260_IsSubclass",
        "checks": ["Satisfactory"],
        "rating": "Satisfactory",
        "feedback": (
            "issubclass() was not directly asked verbatim; however, candidate articulated Python class hierarchy and "
            "subclass checking accurately when explaining why isinstance() handles inherited subclasses unlike "
            "type() (00:17). Baseline rated Satisfactory."
        ),
    },
    {
        "match": "list comprehension",
        "key": "3270259_ListComprehension",
        "checks": ["Excellent", "Satisfactory", "Excellent"],
        "rating": "Excellent",
        "feedback": (
            "Asked live (00:25-00:30). Clearly explained list comprehension usage, wrote a clean working example, "
            "and proactively highlighted generator expressions to keep memory usage low on large datasets. Very "
            "clear technical communication."
        ),
    },
]

FINAL_PREVIEWS = {
    "singhalmohit234@gmail.com": (
        "Must Hire. Mohit brings 5.2 years of really strong Python (Django/FastAPI) and production infrastructure "
        "experience, including building an in-house DBaaS on OpenStack and Kubernetes with PostgreSQL WAL "
        "replication, HAProxy/Keepalived failover, and Argo Workflows/Temporal orchestration. He solved the nested "
        "list flattening coding exercise cleanly after quick self-correction and is a great, articulate communicator."
    ),
    "fatimarukhsar318@gmail.com": (
        "Must Hire. Rukhsar brings 4+ years of strong full-stack Python (FastAPI/Django, React/Next.js) experience "
        "with practical GenAI architecture (LLM Foundry, Azure OpenAI, LangChain with Redis MD5 caching and OAuth2) "
        "plus Databricks/SQLite analytics. She excelled across iterative stack coding, 50GB log streaming on 8GB RAM, "
        "and try/finally + context manager DB cleanup, and is a great communicator."
    ),
}


def find_eval(qtext: str, evals: list) -> dict:
    for item in evals:
        if item["match"].lower() in qtext.lower():
            return item
    raise RuntimeError(f"Could not match visible question text: {qtext[:160]!r}")


def visible_context_text(page) -> str:
    return page.evaluate(
        "() => { const el = document.querySelector('.context-panel'); return el ? el.innerText.trim() : ''; }"
    )


def expand_all_tree_groups(page):
    page.evaluate("""() => {
      document.querySelectorAll('.group-toggle-button').forEach(btn => {
        const node = btn.closest('.p-tree-node');
        const expanded = node && node.getAttribute('aria-expanded') === 'true';
        if (!expanded) btn.click();
      });
    }""")
    page.wait_for_timeout(400)


def select_pselect_option(page, select_idx: int, option_label: str):
    sel_ok = page.evaluate("""(idx) => {
      const vis = Array.from(document.querySelectorAll('p-select')).filter(el => {
        let p = el; while(p) { if (getComputedStyle(p).display === 'none') return false; p = p.parentElement; }
        return true;
      });
      const el = vis[idx];
      if (!el) return false;
      const trig = el.querySelector('.p-select-dropdown') || el;
      trig.scrollIntoView({block: 'center'});
      trig.click();
      return true;
    }""", select_idx)
    if not sel_ok:
        raise RuntimeError(f"Visible p-select[{select_idx}] not found")
    page.wait_for_timeout(350)
    picked = page.evaluate("""(lbl) => {
      const opts = Array.from(document.querySelectorAll('.p-select-option, [role="option"]'));
      const target = opts.find(o => (o.innerText || '').trim().toLowerCase() === lbl.toLowerCase());
      if (!target) return {ok: false, seen: opts.map(o => (o.innerText||'').trim())};
      target.click();
      return {ok: true};
    }""", option_label)
    if not picked or not picked.get("ok"):
        raise RuntimeError(f"Failed selecting {option_label!r} on p-select[{select_idx}]: {picked}")
    page.wait_for_timeout(300)


def fill_visible_feedback(page, text: str, placeholder_substr: str = "Feedback"):
    idx = page.evaluate("""(phSub) => {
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
    }""", placeholder_substr)
    if idx < 0:
        raise RuntimeError(f"No visible textarea found matching {placeholder_substr!r}")
    loc = page.locator(f'textarea[placeholder*="{placeholder_substr}"]').nth(idx) if placeholder_substr else page.locator("textarea").nth(idx)
    loc.scroll_into_view_if_needed()
    loc.fill(text)
    loc.dispatch_event("input")
    loc.dispatch_event("change")
    page.wait_for_timeout(300)


def find_visible_button(page, exact_text: str):
    return page.evaluate("""(txt) => {
      const btns = Array.from(document.querySelectorAll('button')).filter(b => {
        if ((b.innerText || '').trim() !== txt) return false;
        let p = b;
        while (p) {
          const cs = getComputedStyle(p);
          if (cs.display === 'none' || cs.visibility === 'hidden') return false;
          p = p.parentElement;
        }
        const r = b.getBoundingClientRect();
        return r.width > 10 && r.height > 10;
      });
      if (!btns.length) return null;
      return {count: btns.length, disabled: !!btns[0].disabled};
    }""", exact_text)


def click_visible_button(page, exact_text: str):
    ok = page.evaluate("""(txt) => {
      const btns = Array.from(document.querySelectorAll('button')).filter(b => {
        if ((b.innerText || '').trim() !== txt) return false;
        let p = b;
        while (p) {
          const cs = getComputedStyle(p);
          if (cs.display === 'none' || cs.visibility === 'hidden') return false;
          p = p.parentElement;
        }
        const r = b.getBoundingClientRect();
        return r.width > 10 && r.height > 10;
      });
      if (!btns.length) return false;
      btns[0].scrollIntoView({block:'center'});
      btns[0].click();
      return true;
    }""", exact_text)
    if not ok:
        raise RuntimeError(f"Visible button {exact_text!r} not found")


def fetch_questions_json(interview_id: str, out_path: str = "") -> dict:
    with sync_playwright() as p:
        ctx = p.firefox.launch_persistent_context(s1.FF_PROFILE, headless=True, viewport={"width": 1600, "height": 1000})
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            if not s1.ninja_login(page)["logged_in"]:
                raise RuntimeError("Login failed for wissen.interviewninja.app")
            qdata = page.evaluate(f"async () => await (await fetch('/api/interviewquestions1/{interview_id}/1')).json()")
            fb = page.evaluate(f"async () => await (await fetch('/api/question-full-feedback/{interview_id}')).json()")
            pend = page.evaluate("async () => await (await fetch('/api/pending-interviews')).json()")
            iset = None
            for v in (pend or {}).values():
                if str(v.get("id")) == str(interview_id):
                    iset = v.get("interviewSet")
            payload = {
                "interview_id": str(interview_id),
                "interviewSet": iset,
                "questions": qdata.get("interviewQuestions", []),
                "existing_feedback": fb,
            }
            if out_path:
                with open(out_path, "w") as f:
                    json.dump(payload, f, indent=2)
            return payload
        finally:
            ctx.close()


def process_candidate(
    candidate_email: str,
    evals: list,
    label: str,
    verdict: str = "MUST_HIRE",
    final_feedback: str = "",
    preview_ratings: bool = False,
    submit_final: bool = False,
    submit_only: bool = False,
) -> dict:
    os.makedirs(SHOT_DIR, exist_ok=True)
    with sync_playwright() as p:
        ctx = p.firefox.launch_persistent_context(
            s1.FF_PROFILE, headless=True, viewport={"width": 1600, "height": 1000}
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            posts = []
            puts = []

            def on_resp(r):
                if "/api/question-full-feedback" in r.url and r.request.method == "POST":
                    posts.append((r.status, r.url))
                elif "/api/interviews" in r.url and r.request.method == "PUT":
                    puts.append((r.status, r.url, r.text()[:300]))

            page.on("response", on_resp)

            if not s1.ninja_login(page)["logged_in"]:
                raise RuntimeError("Login failed for wissen.interviewninja.app")

            clicked_resume = page.evaluate("""(email) => {
              const rows = Array.from(document.querySelectorAll('tr, .p-datatable-tbody tr'));
              const row = rows.find(r => (r.innerText || '').toLowerCase().includes(email.toLowerCase()));
              if (!row) return false;
              const btn = Array.from(row.querySelectorAll('button')).find(b => (b.innerText||'').trim() === 'Resume');
              if (!btn) return false;
              btn.click();
              return true;
            }""", candidate_email)
            if not clicked_resume:
                raise RuntimeError(f"Could not find Ongoing Resume button for {candidate_email}")

            for _ in range(25):
                page.wait_for_timeout(500)
                if len(visible_context_text(page)) > 20:
                    break
            page.wait_for_timeout(1000)

            results = []
            if not submit_only:
                visited_keys = set()
                max_questions = len(evals)
                for step_i in range(max_questions):
                    qtext = visible_context_text(page)
                    ev = find_eval(qtext, evals)
                    if ev["key"] in visited_keys:
                        raise RuntimeError(f"Revisited duplicate question {ev['key']} at step {step_i}")
                    visited_keys.add(ev["key"])

                    vis_select_count = page.evaluate("""() => Array.from(document.querySelectorAll('p-select')).filter(el => {
                      let p = el; while(p) { if (getComputedStyle(p).display === 'none') return false; p = p.parentElement; } return true;
                    }).length""")
                    if vis_select_count != len(ev["checks"]):
                        raise RuntimeError(f"{ev['key']}: expected {len(ev['checks'])} Answer Checks, found {vis_select_count}")

                    for c_idx, c_val in enumerate(ev["checks"]):
                        select_pselect_option(page, c_idx, c_val)

                    rid = RATING_RADIO[ev["rating"]]
                    page.evaluate("""(rid) => {
                      const lbl = document.querySelector(`label[for="${rid}"]`);
                      const inp = document.getElementById(rid);
                      if (lbl) { lbl.scrollIntoView({block:'center'}); lbl.click(); }
                      else if (inp) { inp.click(); }
                    }""", rid)
                    page.wait_for_timeout(250)

                    fill_visible_feedback(page, ev["feedback"], "Feedback")
                    btn_state = find_visible_button(page, "Save & Next")
                    if not btn_state or btn_state["disabled"]:
                        page.screenshot(path=f"{SHOT_DIR}/ninja-err-{label}-{ev['key']}.png", full_page=False)
                        raise RuntimeError(f"Save & Next disabled on {ev['key']}: {btn_state}")

                    before_posts = len(posts)
                    click_visible_button(page, "Save & Next")
                    saved_ok = False
                    for _ in range(30):
                        page.wait_for_timeout(300)
                        if len(posts) > before_posts:
                            saved_ok = posts[-1][0] in (200, 201)
                            break
                    if not saved_ok:
                        raise RuntimeError(f"POST /api/question-full-feedback failed/timed out on {ev['key']}")

                    if step_i < max_questions - 1:
                        for _ in range(20):
                            page.wait_for_timeout(250)
                            if visible_context_text(page) != qtext:
                                break
                    else:
                        page.wait_for_timeout(1200)

                    results.append({
                        "step": step_i + 1,
                        "key": ev["key"],
                        "checks": ev["checks"],
                        "rating": ev["rating"],
                        "post_status": posts[-1][0],
                    })
                    print(f"[{label}] Saved {step_i+1}/{max_questions}: {ev['key']} -> {ev['checks']} / {ev['rating']} (HTTP {posts[-1][0]})", flush=True)

                expand_all_tree_groups(page)
                page.wait_for_timeout(400)
                page.screenshot(path=f"{SHOT_DIR}/ninja-saved-{label}.png", full_page=False)

            ratings_shot = ""
            final_shot = ""
            if preview_ratings or submit_final or submit_only:
                click_visible_button(page, "Ratings")
                page.wait_for_timeout(1000)
                click_visible_button(page, "Okay")
                page.wait_for_selector("button:has-text('Final Feedback')", timeout=15000)
                page.wait_for_timeout(800)
                ratings_shot = f"{SHOT_DIR}/ninja-ratings-{label}.png"
                page.screenshot(path=ratings_shot, full_page=True)

                click_visible_button(page, "Final Feedback")
                verdict_lbl = VERDICT_LABELS[verdict.upper()]
                page.wait_for_selector(f".feedback-option:has-text('{verdict_lbl}')", timeout=15000)
                page.wait_for_timeout(500)
                page.evaluate("""(vl) => {
                  const opt = Array.from(document.querySelectorAll('.feedback-option')).find(el => (el.innerText||'').includes(vl));
                  if (opt) opt.click();
                }""", verdict_lbl)
                page.wait_for_timeout(300)

                fb_text = final_feedback or FINAL_PREVIEWS.get(candidate_email, "")
                if not fb_text or len(fb_text.strip()) < 200:
                    raise RuntimeError(f"Final feedback must be >= 200 chars for R1 Python (got {len(fb_text.strip())})")
                fill_visible_feedback(page, fb_text.strip(), "")
                page.wait_for_timeout(400)

                save_state = find_visible_button(page, "Save")
                if not save_state or save_state["disabled"]:
                    page.screenshot(path=f"{SHOT_DIR}/ninja-err-final-{label}.png", full_page=True)
                    raise RuntimeError(f"Final Save button unavailable/disabled for {label}: {save_state}")

                final_shot = f"{SHOT_DIR}/ninja-final-{label}.png"
                page.screenshot(path=final_shot, full_page=True)

                if submit_final or submit_only:
                    click_visible_button(page, "Save")
                    page.wait_for_selector("button:has-text('Okay')", timeout=10000)
                    page.wait_for_timeout(400)
                    click_visible_button(page, "Okay")
                    for _ in range(40):
                        page.wait_for_timeout(300)
                        if puts:
                            break
                    if not puts or puts[-1][0] not in (200, 201):
                        raise RuntimeError(f"PUT /api/interviews did not succeed for {label}: {puts}")
                    page.wait_for_timeout(2000)
                    page.screenshot(path=f"{SHOT_DIR}/ninja-submitted-{label}.png", full_page=True)
                    print(f"[{label}] SUBMITTED FINAL VERDICT={verdict_lbl} (HTTP {puts[-1][0]})", flush=True)

            iid = page.url.split(";id=")[1].split(";")[0] if ";id=" in page.url else ""
            return {
                "candidate_email": candidate_email,
                "interview_id": iid,
                "saved_count": len(results),
                "submitted": bool(submit_final or submit_only),
                "verdict": verdict if (submit_final or submit_only or preview_ratings) else None,
                "put_responses": puts,
                "final_url": page.url,
                "ratings_screenshot": ratings_shot,
                "final_screenshot": final_shot,
            }
        finally:
            ctx.close()


def main():
    ap = argparse.ArgumentParser(description="InterviewNinja Part 2 & Part 3 Automation")
    sub = ap.add_subparsers(dest="cmd")

    p_fq = sub.add_parser("fetch-questions", help="Fetch live questions + constraints + saved feedbacks for an interviewId")
    p_fq.add_argument("--interview-id", required=True)
    p_fq.add_argument("--out", default="")

    p_run = sub.add_parser("run", help="Fill/save question rubrics (Part 2) and optionally preview or submit final verdict (Part 3)")
    p_run.add_argument("--eval-file", help="JSON file with candidates list: [{email, label, verdict, final_feedback, evals: [...]}]")
    p_run.add_argument("--candidate", choices=["mohit", "rukhsar", "both"], default="both")
    p_run.add_argument("--preview-ratings", action="store_true")
    p_run.add_argument("--submit", action="store_true", help="Part 3: Save Part 2 rubrics AND submit final verdict")
    p_run.add_argument("--submit-only", action="store_true", help="Part 3 only: Skip Part 2 (already saved) and submit final verdict")

    # Backward-compatible flat CLI flags
    ap.add_argument("--candidate", choices=["mohit", "rukhsar", "both"], default="both")
    ap.add_argument("--eval-file", default="")
    ap.add_argument("--preview-ratings", action="store_true")
    ap.add_argument("--submit", action="store_true")
    ap.add_argument("--submit-only", action="store_true")

    args = ap.parse_args()
    if args.cmd == "fetch-questions":
        res = fetch_questions_json(args.interview_id, args.out)
        print(json.dumps(res, indent=2))
        return

    out = {}
    if getattr(args, "eval_file", ""):
        spec = json.load(open(args.eval_file))
        items = spec if isinstance(spec, list) else [spec]
        for c in items:
            out[c["label"]] = process_candidate(
                candidate_email=c["email"],
                evals=c.get("evals", []),
                label=c["label"],
                verdict=c.get("verdict", "MUST_HIRE"),
                final_feedback=c.get("final_feedback", ""),
                preview_ratings=args.preview_ratings,
                submit_final=args.submit,
                submit_only=args.submit_only,
            )
    else:
        cand = args.candidate
        if cand in ("mohit", "both"):
            out["mohit"] = process_candidate(
                "singhalmohit234@gmail.com", MOHIT_EVALS, "mohit",
                verdict="MUST_HIRE",
                final_feedback=FINAL_PREVIEWS["singhalmohit234@gmail.com"],
                preview_ratings=args.preview_ratings,
                submit_final=args.submit,
                submit_only=args.submit_only,
            )
        if cand in ("rukhsar", "both"):
            out["rukhsar"] = process_candidate(
                "fatimarukhsar318@gmail.com", RUKHSAR_EVALS, "rukhsar",
                verdict="MUST_HIRE",
                final_feedback=FINAL_PREVIEWS["fatimarukhsar318@gmail.com"],
                preview_ratings=args.preview_ratings,
                submit_final=args.submit,
                submit_only=args.submit_only,
            )
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
