"""뉴스 피드를 모아 Gemini에게 고르고 요약하게 한 뒤 news/terms/notify/digest JSON을 갱신한다.

단계:
  collect  피드와 검색 RSS를 모아 /tmp/addx/candidates.json에 둔다 (키 필요 없음)
  ask      Gemini에게 후보를 보내 /tmp/addx/answer.json을 받는다 (GEMINI_API_KEY 필요)
  apply    answer.json을 저장소 파일에 합치고 /tmp/addx/changes.json을 쓴다

환경 변수: GEMINI_API_KEY, GEMINI_MODEL, DIGEST(1이면 오늘의 뉴스 만들기)
API 키와 웹후크 주소는 어디에도 출력하지 않는다.
"""
import email.utils, json, os, re, sys, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
WORK = "/tmp/addx"
UA = "Mozilla/5.0 (compatible; addx-feed/1.0; +https://github.com)"


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")


def norm_url(u):
    p = urllib.parse.urlsplit(u.strip())
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not k.lower().startswith(("utm_", "ocid", "fbclid", "cmp"))]
    return urllib.parse.urlunsplit(("https", p.netloc.lower(), p.path.rstrip("/") or "/", urllib.parse.urlencode(q), ""))


def tidy_url(u):
    p = urllib.parse.urlsplit(u.strip())
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not k.lower().startswith(("utm_", "ocid", "fbclid", "cmp"))]
    return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, urllib.parse.urlencode(q), ""))


def https(u):
    return isinstance(u, str) and re.fullmatch(r"https://[^\s\"<>]+", u) is not None


def strip_html(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = re.sub(r"&nbsp;|&#160;", " ", s)
    s = re.sub(r"&amp;", "&", s)
    s = re.sub(r"&[a-z#0-9]+;", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def local(tag):
    return tag.rsplit("}", 1)[-1].lower()


def child(el, name):
    for c in el:
        if local(c.tag) == name:
            return c
    return None


def text(el, name):
    c = child(el, name)
    return (c.text or "").strip() if c is not None and c.text else ""


def parse_date(s):
    if not s:
        return None
    try:
        d = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/xml, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read()


def to_root(raw):
    # expat은 EUC-KR 같은 멀티바이트 인코딩을 못 읽으니 직접 풀어서 넘긴다
    m = re.match(rb"\s*<\?xml[^>]*encoding=[\"']([A-Za-z0-9_\-]+)", raw)
    enc = m.group(1).decode() if m else "utf-8"
    try:
        txt = raw.decode(enc, errors="replace")
    except LookupError:
        txt = raw.decode("utf-8", errors="replace")
    txt = re.sub(r"^\s*<\?xml[^>]*\?>", "", txt)
    txt = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", txt)
    return ET.fromstring(txt)


def parse_feed(raw, name, limit, search=False):
    root = to_root(raw)
    out = []
    for el in root.iter():
        t = local(el.tag)
        if t not in ("item", "entry"):
            continue
        link = text(el, "link")
        if not link:
            lk = child(el, "link")
            if lk is not None:
                link = lk.get("href", "")
        # 검색 RSS는 원문 주소를 url 파라미터에 담는다
        if "bing.com" in link and "url=" in link:
            link = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query).get("url", [""])[0]
        if link.startswith("http://"):
            link = "https://" + link[7:]
        link = tidy_url(link)
        if not https(link):
            continue
        # 검색 RSS의 출처는 언론사 이름, 없으면 사이트 주소
        src = text(el, "source") or (urllib.parse.urlsplit(link).netloc.removeprefix("www.") if search else name)
        out.append({
            "title": strip_html(text(el, "title"))[:300],
            "url": link,
            "source": src[:80],
            "date": parse_date(text(el, "pubdate") or text(el, "published") or text(el, "updated") or text(el, "date")),
            "snippet": strip_html(text(el, "description") or text(el, "summary") or text(el, "content"))[:300],
        })
        if len(out) >= limit:
            break
    return out


def collect():
    feeds = load("feeds.json", {})
    kw = load("keywords.json", {})
    news = load("news.json", {"items": []})
    now = datetime.now(timezone.utc)
    max_age = timedelta(hours=feeds.get("max_age_hours", 48))
    limit = feeds.get("per_feed", 15)
    sources = [(f["name"], f["url"], False) for f in feeds.get("feeds", [])]
    if feeds.get("search"):
        for k in kw.get("keywords", []) + kw.get("security", []):
            sources.append((k["name"], feeds["search"] + urllib.parse.quote_plus(k["query"]), True))
    known = {norm_url(i["url"]) for i in news.get("items", []) if https(i.get("url"))}
    seen, cands, report = set(), [], []
    for name, url, search in sources:
        try:
            items = parse_feed(fetch(url), name, limit, search)
        except Exception as e:  # 피드 하나가 실패해도 나머지는 계속한다
            report.append(f"실패 {name}: {type(e).__name__}")
            continue
        n = 0
        for it in items:
            if it["date"] and now - it["date"] > max_age:
                continue
            key = norm_url(it["url"])
            if key in seen:
                continue
            seen.add(key)
            it["known"] = key in known
            it["date"] = (it["date"] or now).astimezone(KST).strftime("%Y-%m-%d")
            cands.append(it)
            n += 1
        report.append(f"{n:3d} {name}")
        time.sleep(0.5)
    for i, c in enumerate(cands):
        c["idx"] = i
    os.makedirs(WORK, exist_ok=True)
    save(f"{WORK}/candidates.json", cands)
    print("\n".join(report))
    print(f"후보 {len(cands)}개 (이미 있는 기사 {sum(c['known'] for c in cands)}개)")


SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "news": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "idx": {"type": "INTEGER"},
            "summary": {"type": "STRING"},
            "keys": {"type": "ARRAY", "items": {"type": "STRING"}},
            "section": {"type": "STRING", "enum": ["main", "security"]},
            "topic": {"type": "STRING"},
        }, "required": ["idx", "summary", "keys", "section", "topic"]}},
        "terms": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "name": {"type": "STRING"},
            "area": {"type": "STRING"},
            "meaning": {"type": "STRING"},
            "why": {"type": "STRING"},
            "source_idx": {"type": "ARRAY", "items": {"type": "INTEGER"}},
        }, "required": ["name", "area", "meaning", "why", "source_idx"]}},
        "alert": {"type": "STRING"},
        "digest": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "idx": {"type": "INTEGER"},
            "title": {"type": "STRING"},
            "summary": {"type": "STRING"},
            "tag": {"type": "STRING"},
        }, "required": ["idx", "title", "summary", "tag"]}},
    },
    "required": ["news", "terms", "alert", "digest"],
}

RULES = """너는 IT 뉴스 편집자야. 아래 후보 기사 목록만 보고 일해. 목록에 없는 기사나 주소는 만들지 마.
기사는 idx 번호로만 가리켜.

관심 키워드: {keywords}
보안 주제(section=security, topic은 이 중 하나): {security}

1. news: known=false인 후보 중 관심 키워드나 보안 주제에 맞는 기사만 골라. 같은 사건을 다룬 기사는 하나만, 이미 있는 뉴스 제목과 같은 사건이면 빼.
   summary는 한국어 한 줄(80자 안팎), 기사 문장을 그대로 옮기지 말고 네 말로. keys는 관심 키워드 이름 중 맞는 것(보안 기사는 빈 배열도 돼). section은 main 또는 security, main이면 topic은 "".
2. terms: 고른 기사에서 새로 알아야 할 IT 용어·제도·제품 이름만. 이미 있는 용어 목록에 있으면 빼. 없으면 빈 배열.
   meaning과 why는 한국어 1~2문장, 누구에게나 맞는 말로. area는 "Microsoft·Power Platform", "AI·에이전트", "보안" 같은 분야. source_idx는 근거 기사 idx.
3. alert: 관심 키워드 제품에 실제 공격에 쓰이는 취약점 긴급 패치처럼 당장 조치할 보안 소식이 있을 때만 한국어 한두 문장. 없으면 "".
4. digest: {digest_rule}

공통: 모두 한국어, 해요체. 제품·회사·기술 이름은 원래 표기 그대로 써(예: Copilot Studio, Anthropic, Gemini). 공격 방법·익스플로잇 세부, 특정 개인 정보는 쓰지 마. JSON으로만 답해."""

DIGEST_ON = "오늘의 주요 뉴스 10개 안팎을 모든 후보(known 포함)에서 중요한 순으로 골라. title은 한국어 제목, summary는 네 말로 쓴 한국어 2~3문장(기사 문장 그대로 번역 금지), tag는 관심 키워드 이름 하나 또는 \"보안·해킹\"."
DIGEST_OFF = "이번에는 만들지 않아. 빈 배열."


def ask():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        sys.exit("GEMINI_API_KEY가 없어요")
    model = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-3.8-flash"
    if not re.fullmatch(r"[a-z0-9.\-]+", model):
        sys.exit("GEMINI_MODEL 이름이 이상해요")
    cands = load(f"{WORK}/candidates.json", [])
    kw = load("keywords.json", {})
    news = load("news.json", {"items": []})
    terms = load("terms.json", {"items": []})
    digest = os.environ.get("DIGEST") == "1"
    rules = RULES.format(
        keywords=", ".join(k["name"] for k in kw.get("keywords", [])),
        security=", ".join(k["name"] for k in kw.get("security", [])),
        digest_rule=DIGEST_ON if digest else DIGEST_OFF,
    )
    payload = {
        "이미 있는 뉴스 제목": [i.get("title") for i in news.get("items", [])][:80],
        "이미 있는 용어": [t.get("name") for t in terms.get("items", [])],
        "후보": [{k: c[k] for k in ("idx", "title", "source", "date", "snippet", "known")} for c in cands],
    }
    body = {
        "systemInstruction": {"parts": [{"text": rules}]},
        "contents": [{"role": "user", "parts": [{"text": json.dumps(payload, ensure_ascii=False)}]}],
        "generationConfig": {"responseMimeType": "application/json", "responseSchema": SCHEMA},
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    data = json.dumps(body, ensure_ascii=False).encode()
    last = ""
    for attempt in range(4):
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=240) as r:
                res = json.load(r)
            break
        except urllib.error.HTTPError as e:
            last = f"{e.code} {e.read()[:400].decode(errors='replace')}".replace(key, "***")
            if e.code in (429, 500, 503, 504):
                time.sleep(20 * (attempt + 1))
                continue
            sys.exit(f"Gemini가 거절했어요: {last}")
        except urllib.error.URLError as e:
            last = str(e.reason)
            time.sleep(10)
    else:
        sys.exit(f"Gemini에 연결하지 못했어요: {last}")
    try:
        txt = "".join(p.get("text", "") for p in res["candidates"][0]["content"]["parts"] if not p.get("thought"))
        answer = json.loads(txt)
    except (KeyError, IndexError, json.JSONDecodeError) as e:
        sys.exit(f"Gemini 답을 읽지 못했어요: {type(e).__name__}")
    save(f"{WORK}/answer.json", answer)
    u = res.get("usageMetadata", {})
    print(f"모델 {model}, 토큰 입력 {u.get('promptTokenCount')} 출력 {u.get('candidatesTokenCount')}")


def clean(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s[:n]


def apply():
    cands = {c["idx"]: c for c in load(f"{WORK}/candidates.json", [])}
    ans = load(f"{WORK}/answer.json", {})
    kw = load("keywords.json", {})
    sec_names = [k["name"] for k in kw.get("security", [])]
    key_names = {k["name"] for k in kw.get("keywords", [])}
    now = datetime.now(KST)
    today = now.strftime("%Y-%m-%d")
    changes = {"news": 0, "terms": [], "notify": False, "digest": False}

    # news.json: 새 기사 추가, 주소로 중복 제거, 7일 지난 것 삭제
    news = load("news.json", {"items": []})
    have = {norm_url(i["url"]) for i in news["items"] if https(i.get("url"))}
    for a in ans.get("news", []):
        c = cands.get(a.get("idx"))
        if not c or not https(c["url"]) or norm_url(c["url"]) in have or not clean(a.get("summary"), 300):
            continue
        section = "security" if a.get("section") == "security" else "main"
        topic = a.get("topic") if section == "security" and a.get("topic") in sec_names else ""
        news["items"].append({
            "date": c["date"], "title": clean(c["title"], 300), "source": clean(c["source"], 80), "url": c["url"],
            "summary": clean(a["summary"], 300), "keys": [k for k in a.get("keys", []) if k in key_names][:5],
            "section": section, "topic": topic,
        })
        have.add(norm_url(c["url"]))
        changes["news"] += 1
    cutoff = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    before = len(news["items"])
    news["items"] = sorted((i for i in news["items"] if str(i.get("date", "")) >= cutoff), key=lambda i: i.get("date", ""), reverse=True)
    if changes["news"] or len(news["items"]) != before:
        news["updated"] = today
        save("news.json", news)

    # terms.json: 이미 있는 이름은 빼고 새 용어만 추가
    terms = load("terms.json", {"items": []})
    names = {t["name"].strip().lower() for t in terms["items"]}
    for t in ans.get("terms", []):
        name = clean(t.get("name"), 80)
        srcs = [{"title": clean(cands[i]["title"], 200), "url": cands[i]["url"]} for i in t.get("source_idx", []) if i in cands and https(cands[i]["url"])][:3]
        if not name or name.lower() in names or not srcs or not clean(t.get("meaning"), 10):
            continue
        terms["items"].append({"name": name, "area": clean(t.get("area"), 40), "meaning": clean(t.get("meaning"), 400),
                               "why": clean(t.get("why"), 400), "added": today, "sources": srcs})
        names.add(name.lower())
        changes["terms"].append(name)
    if changes["terms"]:
        terms["updated"] = today
        save("terms.json", terms)

    # notify.json: 새 용어나 긴급 보안 소식이 있을 때만
    lines = []
    alert = clean(ans.get("alert"), 600)
    if alert:
        lines.append("🚨 " + alert)
    if changes["terms"]:
        lines.append(f"📘 새 IT 용어 {len(changes['terms'])}개: " + ", ".join(changes["terms"][:10]))
    if lines:
        save("notify.json", {"id": now.strftime("%Y-%m-%d-%H%M"), "text": "\n".join(lines)[:1900]})
        changes["notify"] = True

    # digest.json: 아침 실행에서만
    items = []
    for d in ans.get("digest", []):
        c = cands.get(d.get("idx"))
        if not c or not https(c["url"]) or any(i["url"] == c["url"] for i in items):
            continue
        tag = d.get("tag") if d.get("tag") in key_names or d.get("tag") == "보안·해킹" else ""
        items.append({"title": clean(d.get("title"), 200) or clean(c["title"], 200), "summary": clean(d.get("summary"), 600),
                      "source": clean(c["source"], 80), "url": c["url"], "tag": tag})
    if os.environ.get("DIGEST") == "1" and items:
        did = f"{today}-digest"
        if load("digest.json", {}).get("id") != did:
            save("digest.json", {"id": did, "date": today, "items": items[:12]})
            changes["digest"] = True

    save(f"{WORK}/changes.json", changes)
    msg = []
    if changes["news"]:
        msg.append(f"뉴스 {changes['news']}개")
    if changes["terms"]:
        msg.append(f"용어 {len(changes['terms'])}개")
    if changes["digest"]:
        msg.append("오늘의 뉴스")
    print(("Gemini가 " + "·".join(msg) + " 추가") if msg else "새로 추가할 것이 없어요")


if __name__ == "__main__":
    {"collect": collect, "ask": ask, "apply": apply}[sys.argv[1]]()
