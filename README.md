# go-job-radar

Every morning at 08:17 Almaty time a GitHub Actions job collects fresh Go/Golang
backend vacancies, drops the ones already seen, and commits them to
`data/candidates/latest.json` (plus a dated copy). At 08:50 Claude reads that
file, picks the best matches for the CV, and writes the cover letters.

Sources: hh.kz (Kazakhstan, last 3 days), hh remote roles, Habr Career, Djinni,
We Work Remotely, Remotive, RemoteOK. A source that fails is reported in the
`sources` field of the output and the rest still run.

Run by hand: Actions → collect-go-jobs → Run workflow, or locally `python3 collect.py`.
No dependencies beyond the Python standard library. Nothing here applies to jobs.
