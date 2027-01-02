# go-job-radar

Every 6 hours a GitHub Actions job collects fresh Go, backend and fullstack
vacancies where the stack roughly fits, drops the ones already seen, and commits them to
`data/candidates/latest.json` (plus a dated copy). At 08:50 Claude reads that
file, picks the best matches for the CV, and writes the cover letters.

Sources: hh.kz and hh remote (the hh API returns 403 to GitHub runners), Habr Career
(golang and backend), Djinni, We Work Remotely, Remotive, RemoteOK, GitHub Careers,
Himalayas, Jobicy, Telegram channels (go_kz_vacancy, devkz_jobs, GolangJobsit),
enbek.kz (Astana and Almaty), and career sites of target companies. A source that
fails is reported in the `sources` field of the output and the rest still run.

Matching (since 2026-12-10): any Go role, plus backend or fullstack roles whose text
overlaps the stack (Go, PostgreSQL, Kafka, gRPC, Redis, Docker, Kubernetes...).
Years of experience and seniority are not filtered; each vacancy carries `flags`
with `level`, `years`, `fit` (stack overlap, 0-10) and, for remote boards, `kz`
(yes / maybe: is Kazakhstan allowed). Remote postings closed to Kazakhstan are dropped.

Test a change without writing anything: Actions → collect-go-jobs → Run workflow
with "dry_run" checked, then read the job log.

Run by hand: Actions → collect-go-jobs → Run workflow, or locally `python3 collect.py`.
No dependencies beyond the Python standard library. Nothing here applies to jobs.
