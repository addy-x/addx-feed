"""notify.json 또는 digest.json을 디스코드 웹후크로 보낸다.

사용: python3 -I scripts/discord.py notify|digest|fail 파일또는문구
웹후크 주소는 환경 변수 WEBHOOK에서만 읽고, 어디에도 출력하지 않는다.
"""
import json, os, re, sys, time, urllib.request

PATTERN = re.compile(r"https://([a-z]+\.)?discord(app)?\.com/api/(v[0-9]+/)?webhooks/[0-9]+/[A-Za-z0-9_-]+")


def webhook():
    m = PATTERN.search(os.environ.get("WEBHOOK", ""))
    if not m:
        sys.exit("DISCORD_WEBHOOK 시크릿이 없거나 디스코드 웹후크 주소가 아니에요")
    print("::add-mask::" + m.group(0))
    return m.group(0)


def post(url, body):
    data = json.dumps(body, ensure_ascii=False).encode()
    for attempt in range(4):
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "User-Agent": "addx-feed"})
        try:
            urllib.request.urlopen(req, timeout=20).read()
            return
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                time.sleep(2 + attempt * 2)
                continue
            sys.exit(f"디스코드가 {e.code}로 거절했어요: {e.read()[:300].decode(errors='replace')}")
        except urllib.error.URLError:
            time.sleep(2 + attempt * 2)
    sys.exit("디스코드에 보내지 못했어요")


def cut(s, n):
    s = str(s or "")
    return s if len(s) <= n else s[: n - 1] + "…"


def digest_bodies(d):
    embeds = []
    for it in (d.get("items") or [])[:20]:
        e = {
            "title": cut(it.get("title") or "제목 없음", 250),
            "description": cut(it.get("summary"), 700),
            "footer": {"text": cut(" · ".join(str(x) for x in (it.get("source"), it.get("tag")) if x), 200)},
            "color": 15158332 if it.get("tag") == "보안·해킹" else 3447003,
        }
        if re.fullmatch(r"https://\S+", str(it.get("url") or "")):
            e["url"] = it["url"]
        embeds.append(e)
    if not embeds:
        sys.exit("digest.json에 기사가 없어요")
    bodies = []
    for i in range(0, len(embeds), 5):  # 한 메시지에 임베드 10개, 글자 6000자 제한
        b = {"embeds": embeds[i : i + 5], "allowed_mentions": {"parse": []}}
        if i == 0:
            b["content"] = f"📰 오늘의 IT 뉴스 ({d.get('date', '')})"
        bodies.append(b)
    return bodies


def main():
    kind, arg = sys.argv[1], sys.argv[2]
    if kind == "fail":
        bodies = [{"content": cut(arg, 1900), "allowed_mentions": {"parse": []}}]
    else:
        with open(arg, encoding="utf-8") as f:
            d = json.load(f)
        if not d.get("id"):
            sys.exit(f"{arg}에 id가 없어요")
        if kind == "notify":
            bodies = [{"content": cut(d.get("text"), 1900), "allowed_mentions": {"parse": []}}]
        else:
            bodies = digest_bodies(d)
    url = webhook()
    for b in bodies:
        post(url, b)
        time.sleep(1)
    print(f"디스코드로 보냈어요 ({len(bodies)}개 메시지)")


if __name__ == "__main__":
    main()
