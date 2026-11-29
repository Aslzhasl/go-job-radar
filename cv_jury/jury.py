#!/usr/bin/env python3
"""CV jury: several Claude "jurors" judge a CV against job descriptions, then a
"presiding judge" reads their verdicts and writes one statement.

Jurors (run in parallel):
  - ats:      Talent Acquisition screener (one per job description)
  - manager:  hiring manager for the role (one per job description)
  - bar:      skeptical Staff engineer who audits every claim (one, CV only)

Usage:
  pip install anthropic
  export ANTHROPIC_API_KEY=...        # or `ant auth login`
  python cv_jury/jury.py --cv my_cv.pdf --jd xm=jd_xm.txt --jd gcore=jd_gcore.txt
  python cv_jury/jury.py --cv my_cv.pdf --jd xm=jd_xm.txt --dry-run   # no API calls

The CV may be a .pdf (sent as a document, so jurors see the real layout) or a
text/markdown file. Results go to cv_jury/out/<timestamp>/ (git-ignored):
jurors.json with every structured verdict and verdict.md with the judge's
statement. Nothing personal is committed: keep CVs and job texts outside the
repo or under cv_jury/case/ (also git-ignored).
"""
import argparse
import base64
import concurrent.futures as cf
import datetime as dt
import json
import os
import sys

MODEL = "claude-opus-5-5"

VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["ADVANCE", "HOLD", "REJECT"]},
        "score": {"type": "integer", "description": "1 (no chance) to 10 (hire-level evidence)"},
        "one_line_reason": {"type": "string"},
        "keyword_match_percent": {"type": "integer", "description": "Estimated share of the job's must-have keywords present in the CV; 0 if not applicable"},
        "missing_keywords": {"type": "array", "items": {"type": "string"}},
        "knockout_risks": {"type": "array", "items": {"type": "string"}},
        "strengths": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"quote": {"type": "string"}, "why": {"type": "string"}},
                "required": ["quote", "why"],
                "additionalProperties": False,
            },
        },
        "problems": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "quote": {"type": "string", "description": "Exact CV text being criticised"},
                    "problem": {"type": "string"},
                    "fix": {"type": "string", "description": "Exact rewrite using only facts in the CV, or 'needs fact: ...'"},
                    "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                },
                "required": ["quote", "problem", "fix", "severity"],
                "additionalProperties": False,
            },
        },
        "interview_probes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim": {"type": "string"},
                    "question": {"type": "string"},
                    "convincing_answer": {"type": "string"},
                },
                "required": ["claim", "question", "convincing_answer"],
                "additionalProperties": False,
            },
        },
        "top_change": {"type": "string", "description": "The single change that would most improve this CV's chances"},
    },
    "required": ["verdict", "score", "one_line_reason", "keyword_match_percent", "missing_keywords",
                 "knockout_risks", "strengths", "problems", "interview_probes", "top_change"],
    "additionalProperties": False,
}

RULES = (
    "Be candid and specific; do not encourage for its own sake. Do not invent facts about the "
    "candidate. Quote the exact CV text you criticise. A proposed fix must use only facts already "
    "in the CV; if it needs a missing fact, write 'needs fact: <what>' instead of making one up. "
    "At most 3 strengths, 6 problems and 3 interview probes."
)

PERSONAS = {
    "ats": (
        "You are a senior Tech Talent Acquisition specialist at the hiring company. You screen 150+ "
        "applications per engineering role through an ATS and decide in under a minute whether a CV "
        "reaches the hiring manager. Judge: ATS parsing and keyword match against the job's must-haves "
        "(estimate a percentage), knockout filters (location, work authorisation, employment type, years, "
        "degree) and whether a screener or ATS rule would auto-reject, the 10-second skim, and fit with "
        "EU CV norms (length, personal data, tone, overclaiming)."
    ),
    "manager": (
        "You are the engineering manager who owns this role and its budget; a bad hire (especially one "
        "you relocate) is expensive. Judge: each requirement in the job description as met with evidence, "
        "weak, or missing; the seniority you actually believe and why; whether the strongest claims read "
        "as credible or inflated; how well the candidate's domain transfers; whether you would invite them "
        "to the next stage."
    ),
    "bar": (
        "You are a skeptical Staff engineer who sits on interview loops as the bar raiser. Find what will "
        "not survive a technical deep-dive: inflated claims, numbers without baseline or load context, "
        "skills listed but never evidenced in the experience section, internal inconsistencies, padded or "
        "AI-sounding writing. Also say which claims are unusually strong and specific. There is no job "
        "description: judge the CV on its own, and set keyword_match_percent to 0."
    ),
}

JUDGE_SYSTEM = (
    "You are the presiding judge of a CV jury. You receive the candidate's CV, the job descriptions, and "
    "the structured verdicts of several jurors (recruiter screeners, hiring managers, a bar raiser). "
    "Write the court's statement in Markdown for the candidate, in {lang}. Structure:\n"
    "1. The ruling: one line per job (ADVANCE / HOLD / REJECT, with the average juror score).\n"
    "2. Findings the jurors agree on (strengths and defects), each with the quoted CV line.\n"
    "3. Points where jurors disagree, and which side you find more persuasive and why.\n"
    "4. Sentence: the ordered list of changes the candidate must make, most impactful first, each with "
    "the exact rewrite or the fact the candidate must supply. Never invent facts.\n"
    "5. Interview preparation: the questions this CV will certainly trigger.\n"
    "Be direct and concrete. Keep it under 900 words."
)


def load_cv(path):
    if path.lower().endswith(".pdf"):
        with open(path, "rb") as f:
            data = base64.standard_b64encode(f.read()).decode()
        return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": data},
                "title": "Candidate CV"}
    with open(path, encoding="utf-8") as f:
        return {"type": "text", "text": "<cv>\n" + f.read() + "\n</cv>"}


def juror_tasks(jds):
    tasks = []
    for name in jds:
        tasks.append(("ats", name))
        tasks.append(("manager", name))
    tasks.append(("bar", None))
    return tasks


def juror_request(role, jd_name, cv_block, jds, model, effort):
    content = [cv_block]
    if jd_name:
        content.append({"type": "text", "text": f"<job_description name=\"{jd_name}\">\n{jds[jd_name]}\n</job_description>"})
        ask = f"Judge this CV for the job '{jd_name}' and return your verdict."
    else:
        ask = "Judge this CV and return your verdict."
    content.append({"type": "text", "text": ask})
    return dict(
        model=model,
        max_tokens=16000,
        system=PERSONAS[role] + "\n\n" + RULES,
        messages=[{"role": "user", "content": content}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": VERDICT_SCHEMA}},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )


def run_juror(client, role, jd_name, req):
    import anthropic
    try:
        resp = client.beta.messages.create(**req)
    except anthropic.RateLimitError as e:
        return {"role": role, "job": jd_name, "error": f"rate limited: {e.message}"}
    except anthropic.APIStatusError as e:
        return {"role": role, "job": jd_name, "error": f"API {e.status_code}: {e.message}"}
    except anthropic.APIConnectionError as e:
        return {"role": role, "job": jd_name, "error": f"connection error: {e}"}
    if resp.stop_reason == "refusal":
        return {"role": role, "job": jd_name, "error": "refused"}
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        verdict = json.loads(text)
    except json.JSONDecodeError:
        return {"role": role, "job": jd_name, "error": f"invalid JSON (stop_reason={resp.stop_reason})", "raw": text}
    return {"role": role, "job": jd_name, "verdict": verdict,
            "usage": {"input": resp.usage.input_tokens, "output": resp.usage.output_tokens}}


def run_judge(client, cv_block, jds, verdicts, model, effort, lang):
    content = [cv_block]
    for name, text in jds.items():
        content.append({"type": "text", "text": f"<job_description name=\"{name}\">\n{text}\n</job_description>"})
    content.append({"type": "text", "text": "<juror_verdicts>\n" + json.dumps(verdicts, ensure_ascii=False, indent=1) + "\n</juror_verdicts>"})
    content.append({"type": "text", "text": "Deliver the court's statement."})
    with client.beta.messages.stream(
        model=model,
        max_tokens=32000,
        system=JUDGE_SYSTEM.format(lang=lang),
        messages=[{"role": "user", "content": content}],
        output_config={"effort": effort},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    ) as stream:
        msg = stream.get_final_message()
    if msg.stop_reason == "refusal":
        return "The judge declined to rule on this input."
    return "".join(b.text for b in msg.content if b.type == "text")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cv", required=True, help="CV file: .pdf, .txt or .md")
    ap.add_argument("--jd", action="append", default=[], metavar="NAME=FILE", help="job description, repeatable")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--lang", default="English", help="language of the judge's statement, e.g. Russian")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "out"))
    ap.add_argument("--dry-run", action="store_true", help="print the plan and requests, call nothing")
    args = ap.parse_args()

    jds = {}
    for spec in args.jd:
        name, _, path = spec.partition("=")
        if not path:
            ap.error(f"--jd expects NAME=FILE, got {spec!r}")
        with open(path, encoding="utf-8") as f:
            jds[name] = f.read()

    cv_block = load_cv(args.cv)
    tasks = juror_tasks(jds)
    reqs = [(role, jd, juror_request(role, jd, cv_block, jds, args.model, args.effort)) for role, jd in tasks]

    if args.dry_run:
        print(f"{len(reqs)} jurors + 1 judge on {args.model} (effort {args.effort}):")
        for role, jd, req in reqs:
            print(f"  - {role:8s} job={jd or '-':10s} system={len(req['system'])} chars, blocks={len(req['messages'][0]['content'])}")
        return 0

    import anthropic
    client = anthropic.Anthropic()
    print(f"Calling {len(reqs)} jurors in parallel...", file=sys.stderr)
    with cf.ThreadPoolExecutor(max_workers=len(reqs)) as pool:
        results = list(pool.map(lambda t: run_juror(client, *t), reqs))
    for r in results:
        status = r.get("error") or f"{r['verdict']['verdict']} {r['verdict']['score']}/10"
        print(f"  {r['role']:8s} {r['job'] or '-':10s} {status}", file=sys.stderr)

    ok = [r for r in results if "verdict" in r]
    if not ok:
        print("No juror returned a verdict; not calling the judge.", file=sys.stderr)
        return 1
    print("Judge is writing the statement...", file=sys.stderr)
    statement = run_judge(client, cv_block, jds, ok, args.model, args.effort, args.lang)

    out = os.path.join(args.out, dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "jurors.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    with open(os.path.join(out, "verdict.md"), "w", encoding="utf-8") as f:
        f.write(statement)
    print(statement)
    print(f"\nSaved to {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
