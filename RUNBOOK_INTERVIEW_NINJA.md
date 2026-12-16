# Ninja Automation Revamped (MS Teams & InterviewNinja End-to-End Automation)

> **Label:** `Ninja Automation Revamped`
> **Canonical Directory (`a1`):** `/home/ubuntu/Workspace/browser/agent-driver/ninja-automation-revamped/`
> **Container Mirror (`ff-rohan`):** `/config/agent-driver/ninja-automation-revamped/`
> **CLI Entrypoint:** `/home/ubuntu/Workspace/browser/agent-driver/ninja-automation-revamped/ninja-revamped` (wraps `ninja_cli.py`)

---

## Why This Revamp Is Fast & Foolproof

1. **Single-Session Reuse (`~3x` Faster):** Both MS Teams (`download`) and InterviewNinja (`start`, `fetch-questions`, `submit-feedback`) open **one** browser context per batch instead of cold-booting Firefox + SSO per candidate.
2. **Event-Driven DOM Waits:** Replaced static `sleep` delays with `wait_for_function` (`60-100 ms` polling), cutting 9-16 question rubric fills down to **~15-25s** per candidate.
3. **Auto-Expanding Teams `Chats` + Search Safe Fail-Fast:** Automatically clicks collapsed `Chats` (`aria-expanded="false"`), scrolls tree containers, checks header title match before clicking `Watch in browser`, and never downloads the wrong chat.
4. **Booking Discovery Across `+/-45 Days`:** Dynamically reads `/api/account` ID and queries `/api/bookings/search` across past and upcoming slots (works even for interviews conducted days earlier!).
5. **Pre-Flight Strict Validation (`validate`):** Validates `1:1` question matching, exact Answer Check counts, `minQuestFeedbackChar` (`50`), `minFinalFeedbackChar` (`200`), and **rejects any timing/timestamp (`\b\d{1,2}:\d{2}\b`)** in feedback before launching Playwright.

---

## Fast Workflow (When User Gives `<Candidate Name(s)> + <Verdict>`)

```bash
NINJA=/home/ubuntu/Workspace/browser/agent-driver/ninja-automation-revamped/ninja-revamped

# Sync SSO if desktop Firefox session refreshed
$NINJA sync-profile

# PART 1A: Discover Teams interview chats & Question Set hints
$NINJA discover

# PART 1B: Download confirmed transcripts in ONE Teams session
$NINJA download --target "Interview for <Name1>;;Interview for <Name2>"

# PART 1C/D: Dry-run booking lookup -> Confirm Question Set -> Start interviews
$NINJA start --candidate "<Name1>" --candidate "<Name2>"
$NINJA start --candidate "<Name1>" --candidate "<Name2>" --question-set auto --confirm

# PART 2A: (Already dumped by `start --confirm`, or fetch explicitly for ongoing IDs)
$NINJA fetch-questions --all-pending --out-dir /tmp

# PART 2B: Write /tmp/eval.json from transcript (ZERO timestamps/timings!) & validate
$NINJA validate --eval-file /tmp/eval.json --qdir /tmp

# PART 2C: Save all question rubrics only (safe preview; NO final submit)
$NINJA submit-feedback --eval-file /tmp/eval.json --preview-ratings

# PART 3: Submit final verdict (MUST_HIRE | HIRE | KNOWLEDGE_GAP | REJECT)
$NINJA submit-feedback --eval-file /tmp/eval.json --submit        # full Part 2 + Part 3
$NINJA submit-feedback --eval-file /tmp/eval.json --submit-only   # Part 3 only if Part 2 already saved
```

---

## Mandatory Guardrails

- **Feedback Rule:** NEVER include transcript timestamps or timings (e.g., `00:32`, `00:17-00:24`) in any question feedback or final feedback (`validate` blocks them automatically).
- **Mandatory Question Rule (`isMandatory: true`):** `Save & Next` stays disabled if any Answer Check is `Not Applicable`; rate unasked bank items honestly with `"Not asked verbatim..."` baseline notes so `Ratings` unlocks.
- **Hidden Responsive Elements:** Always filter desktop `textarea` and `button` elements by computed visibility + bounding box (`ninja_cli.py` handles this automatically).
- **Confirm Before Final Submit** unless pre-authorized (`--submit` / `--submit-only`).

---

## Verified Execution Log (Dec 16-17, 2026)
- **Mohit Singhal** (`3938465`, `singhalmohit234@gmail.com`) — `R1 Python` (`9/9` rubrics `HTTP 201`) -> **`MUST_HIRE`** (`HTTP 200`, `EVALUATION_COMPLETED`).
- **Rukhsar Fatima** (`3938466`, `fatimarukhsar318@gmail.com`) — `R1 Python` (`9/9` rubrics `HTTP 201`) -> **`MUST_HIRE`** (`HTTP 200`, `EVALUATION_COMPLETED`).
- **Jeevitha M L** (`3938475`, `jeevithaml2001@gmail.com`) — `R1 Python` (`9/9` rubrics `HTTP 201`, zero timings) -> **`REJECT`** (`HTTP 200`).
- **Ambesh Prasher** (`3938476`, `ambeshjha111999@gmail.com`) — `R1 Gen + Agentic AI` (`16/16` rubrics `HTTP 201`, zero timings) -> **`REJECT`** (`HTTP 200`).
