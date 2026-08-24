---
name: job-match
description: Parse a supplied job description and compute an explainable, evidence-grounded fit score against a verified candidate profile in this repository. Use for JD analysis, job ranking, skill-gap review, or shortlist decisions; do not fabricate candidate experience.
---

# Job Match

Use the backend scorer so the arithmetic remains reproducible. Add the job with `D:\python\python.exe -m backend.app --db workspace/job-hunt.db job-add <job.json>`, then score it with `job-score <job_id>`.

Explain the seven score components and list `matched`, `partial`, and `missing` skills. Treat partial skills as adjacent experience, not proof of the missing skill. If the parser misses a technology or hard requirement, report the gap instead of silently overstating the score.

Only verified source-ledger items count toward `resume_evidence`. Recommendations may reorder or rephrase verified material but must not add unsupported employers, dates, metrics, credentials, or ownership claims.
