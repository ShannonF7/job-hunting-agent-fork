---
name: job-hunt
description: Orchestrate the repo-local job hunting workflow from verified candidate profile and manually supplied job URLs through JD parsing, matching, application tracking, and reviewed drafts. Use when the user asks to start, organize, or continue a job search in this repository; do not submit applications without immediate approval.
---

# Job Hunt

Use deterministic services for storage, deduplication, scoring arithmetic, and state transitions. Keep model work focused on interpreting source material and explaining decisions.

## Workflow

1. Keep real candidate data under the ignored `workspace/` directory, never inside this Skill or tests.
2. Initialize tracking with `D:\python\python.exe -m backend.app --db workspace/job-hunt.db init`.
3. Import a verified profile with `profile-import`, then add manually reviewed job JSON files with `job-add`.
4. Run `job-score` and report the component scores plus matched, partial, and missing skills. Do not turn a model inference into a candidate fact.
5. Use `application-prepare` to shortlist only jobs meeting the chosen threshold and select from verified resume files. A missing resume file is blocking; do not mark it `RESUME_READY`.
6. Export queued work with `queue-export`, then invoke `$resume-autofill-agent` for live form work.
7. After the executor updates the queue JSON, use `queue-sync` to validate identity and import progress. A saved draft must be verified before it can reach `AWAITING_APPROVAL`.
8. Move through the recorded state machine rather than keeping status only in chat.
9. Stop before `SUBMITTING`. Queue JSON alone is not approval. Import `submitted` only when the queue records both a verified draft and immediate confirmation, and the user explicitly passes `--approve-submission APPLICATION_ID` for that exact sync command.

Run `D:\python\python.exe -m unittest discover -s tests -v` after changing deterministic services.
