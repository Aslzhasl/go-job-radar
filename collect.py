#!/usr/bin/env python3
"""Collect fresh Go/Golang backend vacancies from job boards, drop ones already
seen, and write data/candidates/latest.json for the morning digest.

Standard library only. Every source is optional: a failing source is logged
in the output and the rest still run.
"""
import datetime as dt
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET

UA = "go-job-radar/1.0 (personal job search script)"
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
SEEN_PATH = os.path.join(DATA, "seen.json")
KEEP_SEEN_DAYS = 120

GO_RE = re.compile(r"(?<![a-zа-я])(golang|go|го)(?![a-zа-я])|go-?разраб|go-?developer|go-?engineer", re.I)
EXCLUDE_RE = re.compile(r"junior|trainee|intern|стаж[её]р|джун|frontend|фронтенд|android|ios\b|qa\b|тестировщик|1с|1c|designer|дизайнер|sales|продаж", re.I)
STRIP_TAGS = re.compile(r"<[^>]+>")


def clean(text, limit=600):
    text = html.unescape(STRIP_TAGS.sub(" ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def get(url, accept="application/json", extra=None):
    headers = {"User-Agent": UA, "Accept": accept}
    headers.update(extra or {})
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        body = e.read()[:300].decode("utf-8", "replace")
        raise RuntimeError(f"HTTP {e.code}: {body}") from None


def is_go_role(title, body=""):
    if EXCLUDE_RE.search(title):
        return False
    if GO_RE.search(title):
        return True
    eng_title = re.search(r"backend|back-end|бэкенд|бекенд|software engineer|platform engineer", title, re.I)
    go_in_text = re.search(r"\bgolang\b|\bGo\b(?=[ ,/)(.])", body)
    return bool(eng_title and go_in_text)


# ---------- sources ----------

def hh(params, tag):
    base = "https://api.hh.ru/vacancies?"
    q = {"text": "golang OR go-разработчик OR \"go developer\" OR \"go engineer\" OR \"go backend\"",
         "search_field": "name", "period": 3, "per_page": 100, "order_by": "publication_time"}
    q.update(params)
    data = json.loads(get(base + urllib.parse.urlencode(q), extra={"HH-User-Agent": UA}))
    out = []
    for v in data.get("items", []):
        sal = v.get("salary") or {}
        salary = ""
        if sal:
            salary = f"{sal.get('from') or ''}–{sal.get('to') or ''} {sal.get('currency') or ''} {'gross' if sal.get('gross') else 'net'}".strip("– ")
        snip = v.get("snippet") or {}
        out.append({
            "id": f"hh:{v['id']}",
            "source": tag,
            "title": v.get("name", ""),
            "company": (v.get("employer") or {}).get("name", ""),
            "location": (v.get("area") or {}).get("name", ""),
            "format": ", ".join(x.get("name", "") for x in (v.get("work_format") or [])) or (v.get("schedule") or {}).get("name", ""),
            "experience": (v.get("experience") or {}).get("name", ""),
            "salary": salary,
            "published": (v.get("published_at") or "")[:10],
            "url": v.get("alternate_url", ""),
            "summary": clean(f"{snip.get('requirement') or ''} {snip.get('responsibility') or ''}"),
        })
    return out


def rss(url, tag, need_go_filter=True):
    root = ET.fromstring(get(url, accept="application/rss+xml, application/xml, text/xml"))
    out = []
    for it in root.iter("item"):
        title = clean(it.findtext("title"), 200)
        link = (it.findtext("link") or "").strip().split("?utm_")[0]
        desc = clean(it.findtext("description"))
        if need_go_filter and not is_go_role(title, desc):
            continue
        pub = it.findtext("pubDate") or ""
        try:
            pub = dt.datetime.strptime(pub[:25].strip(), "%a, %d %b %Y %H:%M:%S").date().isoformat()
        except ValueError:
            pub = pub[:16]
        out.append({"id": f"{tag}:{link}", "source": tag, "title": title, "company": "",
                    "location": "", "format": "", "experience": "", "salary": "",
                    "published": pub, "url": link, "summary": desc})
    return out


def remotive():
    data = json.loads(get("https://remotive.com/api/remote-jobs?search=golang&limit=100"))
    out = []
    for j in data.get("jobs", []):
        if not is_go_role(j.get("title", ""), j.get("description", "")):
            continue
        out.append({"id": f"remotive:{j['id']}", "source": "remotive", "title": j.get("title", ""),
                    "company": j.get("company_name", ""), "location": j.get("candidate_required_location", ""),
                    "format": "remote", "experience": "", "salary": j.get("salary", ""),
                    "published": (j.get("publication_date") or "")[:10], "url": j.get("url", ""),
                    "summary": clean(j.get("description"))})
    return out


def remoteok():
    data = json.loads(get("https://remoteok.com/api?tag=golang"))
    out = []
    for j in data[1:]:
        if not is_go_role(j.get("position", ""), j.get("description", "")):
            continue
        sal = f"{j.get('salary_min') or ''}–{j.get('salary_max') or ''} USD" if j.get("salary_min") else ""
        out.append({"id": f"remoteok:{j.get('id')}", "source": "remoteok", "title": j.get("position", ""),
                    "company": j.get("company", ""), "location": j.get("location", ""), "format": "remote",
                    "experience": "", "salary": sal, "published": (j.get("date") or "")[:10],
                    "url": j.get("url", ""), "summary": clean(j.get("description"))})
    return out


def github_careers():
    """GitHub's own careers site (Jibe platform). Search is by keyword "golang"."""
    base = "https://www.github.careers"
    out = []
    for page in range(1, 4):
        raw = get(f"{base}/api/jobs?" + urllib.parse.urlencode(
            {"keywords": "golang", "page": page, "limit": 100, "sortBy": "posted_date", "descending": "true"}))
        try:
            data = json.loads(raw)
        except ValueError:
            raise RuntimeError(f"not JSON: {raw[:200]!r}") from None
        jobs = data.get("jobs", [])
        for j in jobs:
            d = j.get("data", j)
            title = d.get("title", "")
            body = d.get("description", "") or ""
            if not is_go_role(title, body + " golang"):
                continue
            rid = d.get("req_id") or d.get("slug") or ""
            locs = d.get("full_location") or d.get("location_name") or ", ".join(
                x for x in (d.get("city"), d.get("country")) if x)
            url = ((d.get("meta_data") or {}).get("canonical_url")
                   or f"{base}/careers-home/jobs/{rid}?lang=en-us")
            out.append({"id": f"github:{rid}", "source": "github-careers", "title": title,
                        "company": "GitHub", "location": locs,
                        "format": "remote" if "remote" in (locs + title).lower() else "",
                        "experience": "", "salary": "", "published": (d.get("posted_date") or "")[:10],
                        "url": url, "summary": clean(body)})
        if len(jobs) < 100:
            break
    return out


# ---------- target companies (career-site APIs) and remote boards with location data ----------

BACKEND_TITLE = re.compile(r"backend|back-end|software engineer|platform engineer|golang|\bgo\b|developer|разработчик", re.I)


def is_wanted(title, body, any_backend):
    if is_go_role(title, body):
        return True
    return any_backend and not EXCLUDE_RE.search(title) and bool(BACKEND_TITLE.search(title))


def item(tag, rid, title, company, location, url, published="", body="", fmt=""):
    return {"id": f"{tag}:{rid}", "source": tag, "title": clean(title, 200), "company": company,
            "location": clean(location, 200), "format": fmt, "experience": "", "salary": "",
            "published": str(published or "")[:10], "url": (url or "").split("?utm_")[0], "summary": clean(body)}


def ms_date(v):
    try:
        return dt.datetime.utcfromtimestamp(int(v) / (1000 if int(v) > 10**11 else 1)).date().isoformat()
    except (TypeError, ValueError):
        return str(v or "")[:10]


def lever(slug, company, eu=True, any_backend=True):
    host = "api.eu.lever.co" if eu else "api.lever.co"
    out = []
    for j in json.loads(get(f"https://{host}/v0/postings/{slug}?mode=json")):
        cat = j.get("categories") or {}
        if is_wanted(j.get("text", ""), j.get("descriptionPlain", ""), any_backend):
            out.append(item("lever-" + slug, j.get("id"), j.get("text", ""), company,
                            f"{cat.get('location', '')} {j.get('workplaceType', '')}", j.get("hostedUrl", ""),
                            ms_date(j.get("createdAt")), j.get("descriptionPlain", "")))
    return out


def greenhouse(slug, company, any_backend=True):
    out = []
    data = json.loads(get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"))
    for j in data.get("jobs", []):
        body = html.unescape(j.get("content", ""))
        if is_wanted(j.get("title", ""), body, any_backend):
            out.append(item("gh-" + slug, j.get("id"), j.get("title", ""), company,
                            (j.get("location") or {}).get("name", ""), j.get("absolute_url", ""),
                            j.get("updated_at", ""), body))
    return out


def ashby(slug, company):
    out = []
    data = json.loads(get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}"))
    for j in data.get("jobs", []):
        body = j.get("descriptionPlain", "")
        if is_wanted(j.get("title", ""), body, True):
            loc = j.get("location", "") + (" (remote)" if j.get("isRemote") else "")
            out.append(item("ashby-" + slug, j.get("id"), j.get("title", ""), company, loc,
                            j.get("jobUrl", ""), j.get("publishedAt", ""), body))
    return out


def smartrecruiters(slug, company):
    out = []
    data = json.loads(get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100"))
    for j in data.get("content", []):
        loc = j.get("location") or {}
        where = ", ".join(x for x in (loc.get("city"), loc.get("country")) if x) + (" (remote)" if loc.get("remote") else "")
        if is_wanted(j.get("name", ""), "", True):
            out.append(item("sr-" + slug, j.get("id"), j.get("name", ""), company, where,
                            f"https://jobs.smartrecruiters.com/{slug}/{j.get('id')}", j.get("releasedDate", "")))
    return out


def pinpoint(slug, company):
    out = []
    data = json.loads(get(f"https://{slug}.pinpointhq.com/postings.json"))
    for j in data.get("data", data if isinstance(data, list) else []):
        loc = j.get("location") or {}
        where = loc.get("name", "") if isinstance(loc, dict) else str(loc)
        body = clean(j.get("description", ""))
        if is_wanted(j.get("title", ""), body, True):
            out.append(item("pinpoint-" + slug, j.get("id"), j.get("title", ""), company,
                            f"{where} {j.get('workplace_type_text') or j.get('workplace_type') or ''}",
                            j.get("url", ""), j.get("published_at", ""), body))
    return out


def himalayas():
    out = []
    data = json.loads(get("https://himalayas.app/jobs/api/search?q=golang&sort=recent"))
    for j in data.get("jobs", []):
        body = j.get("description", "") or j.get("excerpt", "")
        if not is_go_role(j.get("title", ""), body + " golang"):
            continue
        locs = ", ".join(j.get("locationRestrictions") or []) or "Worldwide"
        out.append(item("himalayas", j.get("guid") or j.get("applicationLink"), j.get("title", ""),
                        j.get("companyName", ""), locs, j.get("applicationLink") or j.get("guid", ""),
                        ms_date(j.get("pubDate")), body, "remote"))
    return out


def jobicy():
    out = []
    data = json.loads(get("https://jobicy.com/api/v2/remote-jobs?count=50&tag=golang"))
    for j in data.get("jobs", []):
        body = j.get("jobDescription", "") or j.get("jobExcerpt", "")
        if not is_go_role(j.get("jobTitle", ""), body + " golang"):
            continue
        out.append(item("jobicy", j.get("id"), j.get("jobTitle", ""), j.get("companyName", ""),
                        j.get("jobGeo", ""), j.get("url", ""), j.get("pubDate", ""), body, "remote"))
    return out


SOURCES = [
    ("hh.kz (Казахстан)", lambda: hh({"area": 40}, "hh.kz")),
    ("hh (удалённо, любая страна)", lambda: hh({"work_format": "REMOTE"}, "hh-remote")),
    ("Habr Career", lambda: rss("https://career.habr.com/vacancies/rss?q=golang&type=all&sort=date", "habr")),
    ("Djinni", lambda: rss("https://djinni.co/jobs/rss/?primary_keyword=Golang", "djinni", need_go_filter=False)),
    ("We Work Remotely", lambda: rss("https://weworkremotely.com/categories/remote-back-end-programming-jobs.rss", "wwr")),
    ("Remotive", remotive),
    ("RemoteOK", remoteok),
    ("GitHub Careers", github_careers),
    ("Himalayas", himalayas),
    ("Jobicy", jobicy),
    ("Tabby (сайт)", lambda: pinpoint("tabby", "Tabby")),
    ("XM (сайт)", lambda: lever("xm", "XM")),
    ("Gcore (сайт)", lambda: smartrecruiters("Gcore", "Gcore")),
    ("JustMarkets (сайт)", lambda: greenhouse("justmarkets", "JustMarkets")),
    ("RubyLabs (сайт)", lambda: ashby("ruby-labs", "RubyLabs")),
    ("Woven by Toyota (сайт)", lambda: lever("woven-by-toyota", "Woven by Toyota", eu=False, any_backend=False)),
    ("Canonical (сайт)", lambda: greenhouse("canonical", "Canonical", any_backend=False)),
]


def main():
    today = dt.date.today().isoformat()
    os.makedirs(os.path.join(DATA, "candidates"), exist_ok=True)
    try:
        with open(SEEN_PATH) as f:
            seen = json.load(f)
    except FileNotFoundError:
        seen = {}

    fresh, report = [], []
    for name, fn in SOURCES:
        try:
            items = fn()
        except Exception as e:  # noqa: BLE001 - one bad source must not stop the run
            report.append({"source": name, "ok": False, "error": f"{type(e).__name__}: {e}"[:300]})
            continue
        new = [i for i in items if i["id"] not in seen and i["url"]]
        for i in new:
            seen[i["id"]] = today
        fresh.extend(new)
        report.append({"source": name, "ok": True, "found": len(items), "new": len(new)})

    # same vacancy from two hh queries: keep one
    uniq, ids = [], set()
    for i in fresh:
        if i["id"] not in ids:
            ids.add(i["id"])
            uniq.append(i)

    cutoff = (dt.date.today() - dt.timedelta(days=KEEP_SEEN_DAYS)).isoformat()
    seen = {k: v for k, v in seen.items() if v >= cutoff}

    # a second run on the same day adds to that day's file instead of replacing it
    dated = os.path.join(DATA, "candidates", f"{today}.json")
    if os.path.exists(dated):
        with open(dated) as f:
            earlier = json.load(f).get("vacancies", [])
        uniq = earlier + [i for i in uniq if i["id"] not in {e["id"] for e in earlier}]

    out = {"date": today, "sources": report, "count": len(uniq), "vacancies": uniq}
    for path in (os.path.join(DATA, "candidates", f"{today}.json"), os.path.join(DATA, "candidates", "latest.json")):
        with open(path, "w") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    with open(SEEN_PATH, "w") as f:
        json.dump(seen, f, ensure_ascii=False, indent=0, sort_keys=True)

    for r in report:
        print(r)
    print(f"{len(uniq)} new vacancies")
    return 0


if __name__ == "__main__":
    sys.exit(main())
