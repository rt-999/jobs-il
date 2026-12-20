"""Job scraper v2. Safe by design: never overwrites docs/jobs.json on a failed scan.
Exit codes: 0 = written (possibly partial, see scan.sources), 1 = critical, nothing written."""
import os, sys, json, re, time, shutil, datetime as dt, pathlib, xml.etree.ElementTree as ET
import urllib.request, urllib.error, urllib.parse, urllib.robotparser

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "jobs.json"
HIST = ROOT / "docs" / "history"
UA = {"User-Agent": "Mozilla/5.0 (jobs-il aggregator)"}
MISS_LIMIT, MIN_RATIO, KEEP_DAYS, KEEP_BACKUPS = 3, 0.5, 30, 10

IL = re.compile(r"israel|tel.?aviv|jerusalem|haifa|herzliya|petah.?tik|ramat.?gan|ra'?anana|netanya|beer.?sheva|rehovot|yokne?am|kfar.?saba|rishon|holon|modi.?in|ashdod|ישראל|תל.?אביב|ירושלים|חיפה|הרצליה|פתח.?תקווה|רמת.?גן|רעננה|נתניה|באר.?שבע|רחובות|יקנעם|כפר.?סבא|ראשון|חולון|מודיעין|אשדוד|לוד|ראש.?העין|בני.?ברק", re.I)
LANGS = {"Python":r"\bpython\b|פייתון","JavaScript":r"\bjavascript\b|\bjs\b","TypeScript":r"\btypescript\b","React":r"\breact\b","Node.js":r"\bnode(\.js)?\b","Java":r"\bjava\b(?!script)","Kotlin":r"\bkotlin\b","C#":r"c#|\.net\b","C++":r"c\+\+","Go":r"\bgolang\b|\bgo\b(?= ?(developer|engineer|backend|,|\)))","Rust":r"\brust\b","PHP":r"\bphp\b","Ruby":r"\bruby\b","Swift":r"\bswift\b","Scala":r"\bscala\b","SQL":r"\bsql\b","Terraform":r"terraform","Kubernetes":r"kubernetes|\bk8s\b","AWS":r"\baws\b","Azure":r"\bazure\b","GCP":r"\bgcp\b|google cloud"}
CATS = [("Frontend",r"front.?end|ui (developer|engineer)|פרונט"),("Backend",r"back.?end|server.?side|בק.?אנד"),
 ("DevOps / תשתיות",r"devops|\bsre\b|infrastructure|platform engineer|cloud engineer|site reliability|system admin|sysadmin|network|דבאופס|תשתיות"),
 ("QA / בדיקות",r"\bqa\b|quality|automation|sdet|tester|\btest|בדיק"),("Data / ML",r"data (engineer|scientist|analyst)|machine learning|\bml\b|\bai\b|דאטה"),
 ("Mobile",r"android|\bios\b|mobile"),("Security",r"security|cyber|appsec|סייבר|אבטחת"),("Embedded / Hardware",r"embedded|firmware|fpga|asic|vlsi|chip|hardware"),
 ("Management",r"engineering manager|team lead|\bvp\b|head of|director|tech lead|ראש צוות")]
NICE = re.compile(r"nice to have|a plus|advantage|preferred|bonus|desirable|יתרון|מועדף", re.I)
NAV = re.compile(r"^(home|about( us)?|contact( us)?|careers?|jobs?|all jobs|blog|news|login|sign ?in|apply|privacy|terms|more|read more|דף הבית|אודות|צור קשר|קריירה|משרות|כל המשרות|התחבר|עוד|קרא עוד|לכל המשרות)$", re.I)
ROLE = re.compile(r"developer|engineer|devops|\bqa\b|sdet|architect|analyst|scientist|manager|team lead|tester|programmer|sysadmin|student|מפתח|מהנדס|בודק|אנליסט|ארכיטקט|דבאופס|מנהל|תוכנה|סייבר|\bdata\b", re.I)
BAD_PATH = re.compile(r"/(category|tag|blog|news|about|contact|page|author|articles?|press)(/|$)", re.I)

def get(url, data=None, json_body=False):
    req = urllib.request.Request(url, data=data, headers={**UA, **({"Content-Type": "application/json"} if json_body else {})})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.load(r)

def strip(h): return re.sub("<[^>]+>", " ", h or "")
def iso(ts): return dt.datetime.fromtimestamp(int(ts)).date().isoformat()
def pub(s):
    m = re.match(r"\d{4}-\d{2}-\d{2}", s or "")
    return m.group(0) if m else None

# ---------- classification (conservative: unknown stays unknown) ----------
def israel_ok(loc):
    loc = loc or ""
    if IL.search(loc): return True
    return bool(re.search(r"remote", loc, re.I) and re.search(r"worldwide|anywhere|emea|global", loc, re.I)
                and not re.search(r"\bus\b|usa|united states|canada|\buk\b|latam|apac", loc, re.I))

def categorize(title):
    t = title.lower()
    if re.search(r"full.?stack|פול.?סטאק", t): return ["Full Stack"]
    hits = [n for n, p in CATS if re.search(p, t, re.I)]
    if hits: return hits[:2]
    if re.search(r"software|developer|programmer|engineer|מפתח|תוכנה", t): return ["Software (כללי)"]
    return ["לא ידוע"]

def extract_years(text):
    best = None
    for s in re.split(r"[.\n•;]+", text or ""):
        if not re.search(r"experience|ניסיון", s, re.I): continue
        for m in re.finditer(r"(\d{1,2})\s*\+?\s*(?:[-–]\s*\d{1,2}\s*)?(?:years?|yrs?|שנות|שנים|שנה)", s, re.I):
            n = int(m.group(1))
            if 1 <= n <= 15:
                kind = "preferred" if NICE.search(s) else "required" if re.search(r"\+|at least|minimum|required|must|לפחות|נדרש", s, re.I) else "stated"
                if best is None or n < best[0]: best = (n, kind)
    return best or (None, None)

def analyze(title, desc):
    sents = re.split(r"[.\n•;·]+", f"{title}. {desc}")
    req, nice = [], []
    for l, p in LANGS.items():
        hit = [s for s in sents if re.search(p, s, re.I)]
        if hit: (nice if all(NICE.search(s) for s in hit) and not re.search(p, title, re.I) else req).append(l)
    low = title.lower()
    lvl = "Junior" if re.search(r"junior|entry|student|סטודנט|ג'וניור", low) else "Senior" if re.search(r"senior|staff|principal|lead|סניור|בכיר", low) else "Mid"
    ym, yk = extract_years(desc)
    work = "Remote" if re.search(r"fully remote|remote-first|100% remote", desc, re.I) else "Hybrid" if re.search(r"hybrid|היברידי", desc, re.I) else "Onsite/Unspecified"
    return dict(categories=categorize(title), languages=req, languagesNice=nice, level=lvl, yearsMin=ym, yearsKind=yk, workMode=work)

def mk(src, company, title, loc, url, published, desc="", direct=True, verified=True):
    url = re.sub(r"[?&]utm_[^&]*", "", url)
    return dict(id=url, source=src, company=company, title=title.strip(), location=loc or "לא צוין", url=url,
                publishedAt=pub(published), direct=direct, verified=verified, **analyze(title, desc))

def job(src, company, title, loc, url, published=None, desc="", direct=True):
    return mk(src, company, title, loc, url, published, desc, direct) if israel_ok(loc) else None

def is_job_link(href, text, base):
    text = re.sub(r"\s+", " ", text or "").strip()
    if not (8 <= len(text) <= 160) or NAV.match(text) or not ROLE.search(text): return False
    if re.match(r"(#|mailto:|javascript:|tel:)", href or ""): return False
    u = urllib.parse.urlparse(urllib.parse.urljoin(base, href))
    if u.path.rstrip("/") == urllib.parse.urlparse(base).path.rstrip("/") and not u.query: return False
    if BAD_PATH.search(u.path) or len([p for p in u.path.split("/") if p]) < 2 and not u.query: return False
    return True

# ---------- sources ----------
def greenhouse(c):
    for j in get(f"https://boards-api.greenhouse.io/v1/boards/{c}/jobs?content=true")["jobs"]:
        yield job("Greenhouse", c, j["title"], j["location"]["name"], j["absolute_url"], j.get("first_published"), strip(j.get("content")))
def lever(c):
    for j in get(f"https://api.lever.co/v0/postings/{c}?mode=json"):
        yield job("Lever", c, j["text"], j["categories"].get("location", ""), j["hostedUrl"], iso(j["createdAt"] / 1000), j.get("descriptionPlain", ""))
def ashby(c):
    for j in get(f"https://api.ashbyhq.com/posting-api/job-board/{c}")["jobs"]:
        yield job("Ashby", c, j["title"], j.get("location", ""), j["jobUrl"], j.get("publishedAt"), j.get("descriptionPlain", ""))
def workday(c):
    base, off = f"https://{c['host']}/wday/cxs/{c['tenant']}/{c['site']}", 0
    while off < 400:
        d = get(base + "/jobs", json.dumps({"appliedFacets": {}, "limit": 20, "offset": off, "searchText": "Israel"}).encode(), json_body=True)
        if not d.get("jobPostings"): break
        for j in d["jobPostings"]:
            p = j.get("postedOn", ""); n = re.search(r"(\d+)(\+?) Days? Ago", p)
            ago = 0 if "Today" in p else 1 if "Yesterday" in p else None if (n and n.group(2)) or not n else int(n.group(1))
            yield job("Workday", c["name"], j["title"], j.get("locationsText") or "", f"https://{c['host']}/en-US/{c['site']}{j['externalPath']}",
                      None if ago is None else (dt.date.today() - dt.timedelta(days=ago)).isoformat())
        off += 20; time.sleep(0.3)
def workable(c):
    for j in get(f"https://apply.workable.com/api/v1/widget/accounts/{c}?details=true")["jobs"]:
        yield job("Workable", c, j["title"], f"{j.get('city','')} {j.get('country','')}", j["url"], j.get("published_on"), strip(j.get("description")))
def recruitee(c):
    for j in get(f"https://{c}.recruitee.com/api/offers/")["offers"]:
        yield job("Recruitee", c, j["title"], j.get("location", ""), j["careers_url"], j.get("published_at"), strip(j.get("description")))
def smartrecruiters(c):
    for j in get(f"https://api.smartrecruiters.com/v1/companies/{c}/postings?country=il&limit=100")["content"]:
        yield job("SmartRecruiters", c, j["name"], (j.get("location") or {}).get("city", "") + ", Israel", f"https://jobs.smartrecruiters.com/{c}/{j['id']}", j.get("releasedDate"))
def amazon(_):
    for j in get("https://www.amazon.jobs/en/search.json?country=ISR&result_limit=100&offset=0")["jobs"]:
        try: p = dt.datetime.strptime(j["posted_date"], "%B %d, %Y").date().isoformat()
        except Exception: p = None
        yield job("Amazon", "Amazon", j["title"], j.get("normalized_location", ""), "https://www.amazon.jobs" + j["job_path"], p, j.get("description", ""))
def remotive_(_=None):
    for j in get("https://remotive.com/api/remote-jobs?category=software-dev")["jobs"]:
        yield job("Remotive", j["company_name"], j["title"], "Remote – " + j["candidate_required_location"], j["url"], j["publication_date"], strip(j["description"]), direct=False)
def arbeitnow(_):
    for j in get("https://www.arbeitnow.com/api/job-board-api")["data"]:
        if j.get("remote"): yield job("Arbeitnow", j["company_name"], j["title"], "Remote – " + j.get("location", ""), j["url"], iso(j["created_at"]), strip(j.get("description")), direct=False)
def remoteok(_):
    for j in get("https://remoteok.com/api")[1:]:
        yield job("RemoteOK", j["company"], j["position"], "Remote – " + (j.get("location") or "Worldwide"), j["url"], j.get("date"), strip(j.get("description")), direct=False)
def wwr(_):
    for feed in ("remote-programming-jobs", "remote-devops-sysadmin-jobs"):
        for it in ET.fromstring(urllib.request.urlopen(urllib.request.Request(f"https://weworkremotely.com/categories/{feed}.rss", headers=UA), timeout=25).read()).iter("item"):
            co, _, ti = (it.findtext("title") or "").partition(": ")
            d = dt.datetime.strptime(it.findtext("pubDate")[5:16], "%d %b %Y").date().isoformat()
            yield job("WeWorkRemotely", co, ti, "Remote – " + (it.findtext("region") or ""), it.findtext("link"), d, strip(it.findtext("description")), direct=False)
def himalayas(_):
    for off in (0, 20, 40, 60):
        for j in get(f"https://himalayas.app/jobs/api?limit=20&offset={off}")["jobs"]:
            lr = ", ".join(j.get("locationRestrictions") or [])
            yield job("Himalayas", j["companyName"], j["title"], "Remote – " + (lr or "Worldwide"), j["applicationLink"], iso(j["pubDate"]), strip(j.get("description")), direct=False)
def jooble(_):
    key = os.environ.get("JOOBLE_KEY")
    if not key: raise RuntimeError("SKIP: JOOBLE_KEY not set")
    for kw in ("software developer", "devops", "QA automation", "data engineer"):
        for j in get(f"https://jooble.org/api/{key}", json.dumps({"keywords": kw, "location": "Israel"}).encode(), json_body=True).get("jobs", []):
            yield job("Jooble", j.get("company", ""), j["title"], j.get("location") or "Israel", j["link"], None, strip(j.get("snippet")), direct=False)
def html_links(c):
    """Best-effort career pages. Respects robots.txt. Nothing here is 'verified' unless the link text names an Israeli place."""
    rp = urllib.robotparser.RobotFileParser(urllib.parse.urljoin(c["url"], "/robots.txt"))
    try: rp.read()
    except Exception: pass
    if not rp.can_fetch(UA["User-Agent"], c["url"]): raise RuntimeError("SKIP: blocked by robots.txt")
    page = urllib.request.urlopen(urllib.request.Request(c["url"], headers=UA), timeout=25).read().decode("utf-8", "ignore")
    seen = set()
    for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', page, re.S):
        href, text = m.group(1), re.sub(r"\s+", " ", strip(m.group(2))).strip()
        url = urllib.parse.urljoin(c["url"], href)
        if url in seen or not is_job_link(href, text, c["url"]): continue
        seen.add(url)
        ok = bool(IL.search(text))
        yield mk("Site: " + c["name"], c["name"], text, text if ok else "", url, None, "", verified=ok)

# ---------- pipeline ----------
def run_sources(cfg):
    keys = (("greenhouse", greenhouse), ("lever", lever), ("ashby", ashby), ("workday", workday), ("html", html_links), ("workable", workable), ("recruitee", recruitee), ("smartrecruiters", smartrecruiters))
    plan = [(f"{k}:{c if isinstance(c, str) else c['name']}", fn, c) for k, fn in keys for c in cfg.get(k, [])]
    plan += [(f.__name__.rstrip("_"), f, None) for f in (remotive_, amazon, arbeitnow, remoteok, wwr, himalayas, jooble)]
    jobs, statuses = [], []
    for name, fn, arg in plan:
        items, err = [], None
        try:
            for j in fn(arg):
                if j: items.append(dict(j, sk=name))
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        st = "ok" if err is None else "skipped" if "SKIP:" in err else "partial" if items else "failed"
        statuses.append({"name": name, "status": st, "count": len(items), "error": err})
        jobs += items; time.sleep(0.4)
    return jobs, statuses

def norm(s): return re.sub(r"[^a-z0-9א-ת]", "", (s or "").lower())
def dedupe(jobs):
    best = {}
    for j in jobs:
        k = (norm(j["company"]), norm(j["title"]), norm(re.split(r"[,–-]", j["location"])[0]))
        o = best.get(k)
        rank = lambda x: (x.get("direct", False), x.get("verified", False), bool(x.get("publishedAt")))
        if o is None: j["alsoOn"] = []; best[k] = j; continue
        keep, drop = (j, o) if rank(j) > rank(o) else (o, j)
        keep["alsoOn"] = sorted(set(keep.get("alsoOn", []) + drop.get("alsoOn", []) + [drop["source"]]) - {keep["source"]})
        if not keep.get("publishedAt"): keep["publishedAt"] = drop.get("publishedAt")
        best[k] = keep
    return list(best.values())

def safety(old, new, statuses):
    """Returns (critical_message_or_None, warnings). Critical => do not write anything."""
    warns, usable = [], [s for s in statuses if s["status"] in ("ok", "partial")]
    prev = len([j for j in old if j.get("status", "active") == "active"])
    bad = [s for s in statuses if s["status"] in ("failed", "partial")]
    if not usable: return "כל מקורות המשרות נכשלו. הנתונים הקודמים נשמרו.", warns
    if not new:
        if prev or bad: return f"הסריקה החזירה אפס משרות (קודם היו {prev}). נחשב כישלון. הנתונים הקודמים נשמרו.", warns
        warns.append("הסריקה הצליחה אך לא נמצאו משרות.")
    elif prev >= 20 and len(new) < MIN_RATIO * prev:
        warns.append(f"ירידה חריגה: נמצאו {len(new)} משרות לעומת {prev} פעילות קודם. נשמר גיבוי.")
    if bad: warns.append(f"{len(bad)} מקורות נכשלו או הצליחו חלקית. משרות קיימות מהם נשמרו.")
    return None, warns

def check_gone(url):
    try:
        urllib.request.urlopen(urllib.request.Request(url, method="HEAD", headers=UA), timeout=15); return False
    except urllib.error.HTTPError as e: return e.code in (404, 410)
    except Exception: return None

def merge(old, new, statuses, now, gone_check=check_gone):
    ok = {s["name"] for s in statuses if s["status"] == "ok"}
    prev, out = {j["id"]: j for j in old}, {}
    for n in new:
        o = prev.get(n["id"], {})
        n.update(firstSeen=o.get("firstSeen", now), lastSeen=now, misses=0, status="active")
        n["publishedAt"] = n.get("publishedAt") or o.get("publishedAt")
        out[n["id"]] = n
    cutoff = (dt.date.fromisoformat(now[:10]) - dt.timedelta(days=KEEP_DAYS)).isoformat()
    for i, o in prev.items():
        if i in out: continue
        if o.get("sk") in ok:
            o["misses"] = o.get("misses", 0) + 1
            if o.get("status") != "unavailable":
                o["status"] = "unknown"
                if o["misses"] >= MISS_LIMIT and gone_check(o["url"]) is True:
                    o["status"], o["unavailableSince"] = "unavailable", now[:10]
            if o["status"] == "unavailable" and o.get("unavailableSince", "9999") < cutoff: continue
        out[i] = o
    return list(out.values())

def migrate(j):
    j.setdefault("publishedAt", None); j.setdefault("status", "active"); j.setdefault("firstSeen", j.get("firstSeen"))
    j.setdefault("lastSeen", j.get("firstSeen")); j.setdefault("verified", not str(j.get("source", "")).startswith("Site:"))
    j.setdefault("languagesNice", []); j.setdefault("yearsMin", None); j.setdefault("yearsKind", None)
    return j

def atomic_write(path, obj):
    data = json.dumps(obj, ensure_ascii=False)
    json.loads(data)
    tmp = pathlib.Path(str(path) + ".tmp"); tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(data, encoding="utf-8"); os.replace(tmp, path)

def load_old():
    if not OUT.exists(): return []
    try:
        d = json.loads(OUT.read_text("utf-8")); assert isinstance(d.get("jobs"), list)
        return [migrate(j) for j in d["jobs"]]
    except Exception:
        shutil.copy(OUT, str(OUT) + ".corrupt"); print("::warning::jobs.json היה פגום, נשמר כ-.corrupt"); return []

def backup():
    if not OUT.exists(): return
    HIST.mkdir(parents=True, exist_ok=True)
    shutil.copy(OUT, HIST / f"jobs-{dt.datetime.utcnow():%Y%m%d%H%M%S}.json")
    for f in sorted(HIST.glob("jobs-*.json"))[:-KEEP_BACKUPS]: f.unlink()

def main():
    cfg = json.loads((ROOT / "companies.json").read_text("utf-8"))
    old, now = load_old(), dt.datetime.utcnow().isoformat(timespec="minutes") + "Z"
    new, statuses = run_sources(cfg)
    new = dedupe(new)
    crit, warns = safety(old, new, statuses)
    for s in statuses:
        if s["status"] != "ok": print(f"[{s['status']}] {s['name']} ({s['count']}): {s['error']}")
    if crit:
        print(f"::error::{crit}"); return 1
    merged = merge(old, new, statuses, now)
    backup()
    atomic_write(OUT, {"schema": 2, "updated": now, "scan": {"status": "ok" if all(s["status"] == "ok" for s in statuses) else "partial", "warnings": warns, "sources": statuses},
                       "jobs": sorted(merged, key=lambda j: j.get("publishedAt") or "", reverse=True)})
    for w in warns: print(f"::warning::{w}")
    print(f"נכתבו {len(merged)} משרות ({len(new)} מהסריקה הנוכחית).")
    return 0

if __name__ == "__main__":
    sys.exit(main())
