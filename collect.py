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
EXCLUDE_RE = re.compile(r"trainee|intern\b|internship|стаж[её]р|frontend|фронтенд|android|ios\b|qa\b|тестировщик|1с|1c|designer|дизайнер|sales|продаж", re.I)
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



# ---------- broad matching (Asl, 2026-12-10) ----------
# Any Go, backend or fullstack developer role where the stack roughly fits.
# Years of experience and seniority are NOT filtered, only reported in "flags".

ROLE_TITLE_RE = re.compile(
    r"golang|(?<![a-z])go(?![a-z])|backend|back-end|back end|бэкенд|бекенд|full-?stack|full stack|фулстек|фуллстек"
    r"|software (engineer|developer)|разработчик|программист|developer|engineer", re.I)
NON_DEV_RE = re.compile(
    r"front-?end|фронтенд|android|\bios\b|mobile|мобильн|\bqa\b|tester|тестировщик|\b1[сc]\b|designer|дизайн"
    r"|sales|продаж|marketing|маркет|analyst|аналитик|devops|\bsre\b|data scientist|data engineer|machine learning|\bml\b"
    r"|support|поддержк|manager|менеджер|recruit|\bhr\b|intern\b|internship|trainee|стаж[её]р|unity|game dev"
    r"|embedded|sap\b|salesforce|abap|low-?code|rpa\b|creatio", re.I)
OTHER_LANG_RE = re.compile(r"\bjava\b(?!script)|\bphp\b|\.net\b|\bc#|\bpython\b|node\.?js|\bruby\b|\bscala\b|\bkotlin\b|c\+\+|\brust\b|\belixir\b", re.I)
STACK_TERMS = ["postgres", "microservice", "микросервис", "grpc", "kafka", "rabbitmq", "redis", "docker",
               "kubernetes", "k8s", "rest api", "elasticsearch", "nats", "mongodb", "clickhouse", "highload",
               "высоконагруж", "distributed", "распредел"]
GO_TEXT_RE = re.compile(r"\bgolang\b|\bGo\b(?=[ ,/)(.;:])|\bgo-?разраб|\bGo-?developer", re.I)
YEARS_RE = re.compile(r"(\d{1,2})\s*\+?\s*(?:years|year|yrs|лет|года|год)", re.I)
LEVEL_RE = [("lead", re.compile(r"\blead\b|лид|тимлид|head of|architect|архитектор|principal|staff", re.I)),
            ("senior", re.compile(r"senior|сеньор|старш|ведущ", re.I)),
            ("junior", re.compile(r"junior|джун|младш", re.I)),
            ("middle", re.compile(r"middle|мидл", re.I))]


def stack_fit(title, body=""):
    """0..10: Go counts most, then the rest of Asl's stack."""
    text = f"{title} {body}"
    score = 5 if GO_TEXT_RE.search(text) or re.search(r"golang|(?<![a-zа-я])go(?![a-zа-я])", title, re.I) else 0
    low = text.lower()
    score += min(5, sum(1 for t in STACK_TERMS if t in low))
    return score


def flags(title, body=""):
    text = f"{title} {body}"
    level = next((name for name, rx in LEVEL_RE if rx.search(title)), "")
    years = [int(y) for y in YEARS_RE.findall(text) if 0 < int(y) < 20]
    return {"level": level, "years": max(years) if years else None, "fit": stack_fit(title, body)}


def is_role(title, body=""):
    """Broad rule: a developer role whose stack roughly fits. Go roles always pass."""
    if is_go_role(title, body):
        return True
    full = re.search(r"full-?stack|full stack|фулстек|фуллстек", title, re.I)
    if NON_DEV_RE.search(title) and not full:
        return False
    if not ROLE_TITLE_RE.search(title):
        return False
    fit = stack_fit(title, body)
    if OTHER_LANG_RE.search(title) and fit < 5:
        return False  # e.g. "Senior Java Developer" with no Go in the text
    return fit >= 2 or bool(re.search(r"backend|back-end|бэкенд|бекенд|full-?stack|фулстек", title, re.I))


KZ_OK_RE = re.compile(r"kazakhstan|казахстан|almaty|алматы|astana|астана|worldwide|anywhere|global|emea|\bcis\b|снг"
                      r"|central asia|asia|europe|европ|world|remote$|^remote|any location", re.I)


def kz_eligible(location):
    """'yes' / 'maybe' / 'no' for location strings from remote boards."""
    loc = (location or "").strip()
    if not loc:
        return "maybe"
    if re.search(r"kazakhstan|казахстан|almaty|алматы|astana|астана|worldwide|anywhere|global|\bcis\b|снг", loc, re.I):
        return "yes"
    if KZ_OK_RE.search(loc):
        return "maybe"
    return "no"


# ---------- sources ----------

def hh(params, tag):
    base = "https://api.hh.ru/vacancies?"
    q = {"text": "golang OR go-разработчик OR \"go developer\" OR \"go engineer\" OR backend OR бэкенд OR fullstack OR фулстек",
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
        if need_go_filter and not is_role(title, desc):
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
    out, ids = [], set()
    for term in ("golang", "backend"):
        data = json.loads(get("https://remotive.com/api/remote-jobs?" + urllib.parse.urlencode({"search": term, "limit": 100})))
        for j in data.get("jobs", []):
            loc = j.get("candidate_required_location", "")
            if j["id"] in ids or not is_role(j.get("title", ""), j.get("description", "")) or kz_eligible(loc) == "no":
                continue
            ids.add(j["id"])
            out.append({"id": f"remotive:{j['id']}", "source": "remotive", "title": j.get("title", ""),
                        "company": j.get("company_name", ""), "location": loc,
                        "format": "remote", "experience": "", "salary": j.get("salary", ""),
                        "published": (j.get("publication_date") or "")[:10], "url": j.get("url", ""),
                        "summary": clean(j.get("description"))})
    return out


def remoteok():
    out, ids = [], set()
    for tag in ("golang", "backend"):
        data = json.loads(get(f"https://remoteok.com/api?tag={tag}"))
        for j in data[1:]:
            loc = j.get("location", "")
            if j.get("id") in ids or not is_role(j.get("position", ""), j.get("description", "")) or kz_eligible(loc) == "no":
                continue
            ids.add(j.get("id"))
            sal = f"{j.get('salary_min') or ''}–{j.get('salary_max') or ''} USD" if j.get("salary_min") else ""
            out.append({"id": f"remoteok:{j.get('id')}", "source": "remoteok", "title": j.get("position", ""),
                        "company": j.get("company", ""), "location": loc, "format": "remote",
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
            if kz_eligible(locs) == "no" and "remote" not in (locs or "").lower():
                continue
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
    return any_backend and is_role(title, body)


def item(tag, rid, title, company, location, url, published="", body="", fmt=""):
    return {"id": f"{tag}:{rid}", "source": tag, "title": clean(title, 200), "company": company,
            "location": clean(location, 200), "format": fmt, "experience": "", "salary": "",
            "published": str(published or "")[:10], "url": (url or "").split("?utm_")[0], "summary": clean(body),
            "flags": flags(title, clean(body, 4000))}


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
    out, ids = [], set()
    for term in ("golang", "backend"):
        data = json.loads(get("https://himalayas.app/jobs/api/search?" + urllib.parse.urlencode({"q": term, "sort": "recent"})))
        for j in data.get("jobs", []):
            body = j.get("description", "") or j.get("excerpt", "")
            rid = j.get("guid") or j.get("applicationLink")
            restr = j.get("locationRestrictions") or []
            locs = ", ".join(restr) or "Worldwide"
            if rid in ids or not is_role(j.get("title", ""), body):
                continue
            if restr and not any(re.search(r"kazakhstan|worldwide|anywhere", x, re.I) for x in restr):
                continue  # explicit country list without Kazakhstan
            ids.add(rid)
            out.append(item("himalayas", rid, j.get("title", ""), j.get("companyName", ""), locs,
                            j.get("applicationLink") or j.get("guid", ""), ms_date(j.get("pubDate")), body, "remote"))
    return out


def jobicy():
    out, ids = [], set()
    for tag in ("golang", "backend"):
        data = json.loads(get(f"https://jobicy.com/api/v2/remote-jobs?count=50&tag={tag}"))
        for j in data.get("jobs", []):
            body = j.get("jobDescription", "") or j.get("jobExcerpt", "")
            geo = j.get("jobGeo", "")
            if j.get("id") in ids or not is_role(j.get("jobTitle", ""), body) or kz_eligible(geo) == "no":
                continue
            ids.add(j.get("id"))
            out.append(item("jobicy", j.get("id"), j.get("jobTitle", ""), j.get("companyName", ""),
                            geo, j.get("url", ""), j.get("pubDate", ""), body, "remote"))
    return out


# ---------- Kazakhstan sources without an API (HTML pages) ----------

TG_POST_RE = re.compile(r'data-post="([\w_]+/\d+)"(.*?)(?=data-post="|\Z)', re.S)
TG_TEXT_RE = re.compile(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', re.S)
TG_TIME_RE = re.compile(r'<time datetime="([^"]+)"')


def telegram(channel, query=""):
    """Public channel preview t.me/s/<channel>: the newest ~20 posts with dates."""
    url = f"https://t.me/s/{channel}" + (f"?q={urllib.parse.quote(query)}" if query else "")
    page = get(url, accept="text/html").decode("utf-8", "replace")
    out = []
    for post, chunk in TG_POST_RE.findall(page):
        m = TG_TEXT_RE.search(chunk)
        if not m:
            continue
        text = clean(m.group(1).replace("<br/>", "\n").replace("<br>", "\n"), 3000)
        first = clean(re.split(r"[\n.!]", html.unescape(STRIP_TAGS.sub("\n", m.group(1).replace("<br/>", "\n"))).strip())[0], 160)
        if not re.search(r"ваканси|vacanc|hiring|ищем|требуется|в поиске|#job|#вакан", text, re.I):
            continue
        if not is_role(first, text) and not (GO_TEXT_RE.search(text) and ROLE_TITLE_RE.search(text)):
            continue
        t = TG_TIME_RE.search(chunk)
        loc = ", ".join(sorted({c for c in ("Алматы", "Астана", "удалённо") if re.search(
            {"Алматы": r"алмат|almaty", "Астана": r"астан|astana", "удалённо": r"удал[её]н|remote"}[c], text, re.I)}))
        out.append(item("tg-" + channel, post, first or text[:120], "", loc, f"https://t.me/{post}",
                        (t.group(1) if t else "")[:10], text))
    return out


ENBEK_CITY_RE = re.compile(r"г\.\s*(Астана|Алматы)")


def enbek():
    """enbek.kz (state job exchange): search pages, Astana and Almaty only."""
    out, ids = [], set()
    for q in ("golang", "backend", "бэкенд", "разработчик программного обеспечения", "fullstack", "программист приложений"):
        for page in (1, 2, 3):
            raw = get("https://www.enbek.kz/ru/search/vacancy?" + urllib.parse.urlencode({"prof": q, "page": page}),
                      accept="text/html").decode("utf-8", "replace")
            parts = re.split(r'href="(/ru/vacancy/[^"]*~(\d+))"', raw)
            if len(parts) < 4:
                break
            for i in range(1, len(parts) - 2, 3):
                href, vid, after = parts[i], parts[i + 1], parts[i + 2]
                if vid in ids:
                    continue
                card = clean(after[:4000], 1000)
                card = card.split("Опубликовано")[0] + ("Опубликовано" + card.split("Опубликовано")[1][:11] if "Опубликовано" in card else "")
                city = ENBEK_CITY_RE.search(card)
                if not city:
                    continue
                title = card[:150]
                if not is_role(title, card):
                    continue
                ids.add(vid)
                pub = re.search(r"Опубликовано (\d\d)\.(\d\d)\.(\d{4})", card)
                out.append(item("enbek", vid, title, "", city.group(1), "https://www.enbek.kz" + href,
                                f"{pub.group(3)}-{pub.group(2)}-{pub.group(1)}" if pub else "", card))
    return out


def justjoin():
    """JustJoin.it (Poland): Go and backend offers that are fully remote. Endpoint is unofficial."""
    out = []
    data = json.loads(get("https://api.justjoin.it/v2/user-panel/offers?" + urllib.parse.urlencode(
        [("categories[]", "go"), ("workplaceType[]", "remote"), ("perPage", 100), ("sortBy", "published"),
         ("orderBy", "DESC"), ("page", 1)]), extra={"Version": "2"}))
    for j in data.get("data", []):
        title = j.get("title", "")
        if not is_role(title, " ".join(j.get("requiredSkills") or []) + " golang"):
            continue
        slug = j.get("slug", "")
        out.append(item("justjoin", slug, title, j.get("companyName", ""),
                        f"{j.get('city', '')} {j.get('workplaceType', '')}", f"https://justjoin.it/job-offer/{slug}",
                        j.get("publishedAt", ""), ", ".join(j.get("requiredSkills") or []), "remote"))
    return out


SOURCES = [
    ("hh.kz (Казахстан)", lambda: hh({"area": 40}, "hh.kz")),
    ("hh (удалённо, любая страна)", lambda: hh({"work_format": "REMOTE"}, "hh-remote")),
    ("Habr Career", lambda: rss("https://career.habr.com/vacancies/rss?q=golang&type=all&sort=date", "habr")),
    ("Habr Career (backend)", lambda: rss("https://career.habr.com/vacancies/rss?q=backend&type=all&sort=date", "habr")),
    ("Djinni", lambda: rss("https://djinni.co/jobs/rss/?primary_keyword=Golang", "djinni", need_go_filter=False)),
    ("We Work Remotely", lambda: rss("https://weworkremotely.com/categories/remote-back-end-programming-jobs.rss", "wwr")),
    ("Remotive", remotive),
    ("RemoteOK", remoteok),
    ("GitHub Careers", github_careers),
    ("Himalayas", himalayas),
    ("Jobicy", jobicy),
    ("Telegram @go_kz_vacancy", lambda: telegram("go_kz_vacancy")),
    ("Telegram @devkz_jobs", lambda: telegram("devkz_jobs")),
    ("Telegram @devkz_jobs #go", lambda: telegram("devkz_jobs", "#go")),
    ("Telegram @GolangJobsit", lambda: telegram("GolangJobsit")),
    ("enbek.kz", enbek),
    ("JustJoin.it (remote)", justjoin),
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

    for i in fresh:
        f = i.get("flags") or flags(i.get("title", ""), i.get("summary", ""))
        if i.get("location") and i.get("source") not in ("hh.kz", "enbek") and not i["source"].startswith("tg-"):
            f["kz"] = kz_eligible(i["location"])
        i["flags"] = f

    if os.environ.get("DRY_RUN"):
        for r in report:
            print(r)
        for i in fresh:
            print(f"- [{i['source']}] {i['title'][:90]} | {i.get('company','')} | {i.get('location','')[:40]} | {i['flags']} | {i['url']}")
        print(f"DRY RUN: {len(fresh)} vacancies, nothing written")
        return 0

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
