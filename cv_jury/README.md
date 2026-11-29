# CV jury

A small harness that puts a CV on trial. Several Claude jurors judge it in
parallel, each from a different seat, and return structured verdicts
(ADVANCE / HOLD / REJECT, score, quoted defects with exact rewrites, interview
probes). A presiding judge then reads all verdicts and writes one statement:
the ruling per job, what the jurors agree on, where they disagree, and the
ordered list of fixes.

| Juror | Runs | Looks at |
|---|---|---|
| `ats` | once per job | ATS keyword match, knockout filters, 10-second skim, EU CV norms |
| `manager` | once per job | requirement-by-requirement fit, believed seniority, credibility |
| `bar` | once | every number and claim, unbacked skills, writing quality |

```bash
pip install anthropic
export ANTHROPIC_API_KEY=...              # or: ant auth login
python cv_jury/jury.py --cv ~/cv.pdf \
  --jd xm=~/jd_xm.txt --jd gcore=~/jd_gcore.txt --lang Russian
```

`--dry-run` prints the plan without calling the API. Two jobs means 5 juror
calls plus the judge on `claude-opus-5-5` at `high` effort; expect well under
a dollar per run. Results are written to `cv_jury/out/<timestamp>/`.

This repository is public, so CVs, job texts and results stay out of git
(`cv_jury/case/` and `cv_jury/out/` are ignored).
