"""오늘(한국 시간) addy-x 저장소들의 커밋 메시지를 모아 Gemini가 하루 정리 초안을 쓰게 한다.

사용: python3 -I scripts/daywrap.py  →  /tmp/addx/daywrap.txt 에 디스코드로 보낼 글을 쓴다.
환경 변수: READ_TOKEN(다른 저장소를 읽는 토큰, 없으면 공개 저장소만), GEMINI_API_KEY, GEMINI_MODEL, OWNER
커밋 메시지 첫 줄만 쓰고, 파일 내용이나 바뀐 코드는 읽지 않는다.
"""
import datetime as dt, json, os, re, sys, time, urllib.parse, urllib.request

OWNER = os.environ.get("OWNER", "addy-x")
KST = dt.timezone(dt.timedelta(hours=9))
OUT = "/tmp/addx/daywrap.txt"
MAX_COMMITS = 120

# 커밋 메시지에 섞여 들어간 비밀값처럼 보이는 것은 가린다
SECRET = re.compile(
    r"(?i)(password|passwd|pw|비밀번호|token|secret|api[_ -]?key|otp)\s*[:=]\s*\S+"
    r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AIza[0-9A-Za-z_-]{20,}"
    r"|https://\S*discord\S*/webhooks/\S+|\b[A-Za-z0-9+/_-]{32,}\b"
)


def gh(path, token):
    url = "https://api.github.com" + path
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "addx-feed", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = "Bearer " + token
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (404, 409):  # 없는 저장소, 빈 저장소
                return []
            if e.code >= 500 and attempt < 2:
                time.sleep(3)
                continue
            sys.exit(f"GitHub가 {e.code}로 거절했어요 ({path.split('?')[0]})")
        except urllib.error.URLError:
            time.sleep(3)
    sys.exit("GitHub에 연결하지 못했어요")


def collect(start):
    token = os.environ.get("READ_TOKEN", "").strip()
    since = start.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if token and os.environ.get("READ_TOKEN_IS_PAT") == "1":
        repos = gh("/user/repos?per_page=100&sort=pushed&affiliation=owner", token)
    else:
        repos = gh(f"/users/{OWNER}/repos?per_page=100&sort=pushed", token)
    commits, seen = {}, set()
    for repo in repos:
        if repo.get("owner", {}).get("login") != OWNER or (repo.get("pushed_at") or "") < since:
            continue
        name = repo["name"]
        branches = gh(f"/repos/{OWNER}/{name}/branches?per_page=50", token)
        for b in branches:
            q = urllib.parse.urlencode({"sha": b["name"], "since": since, "per_page": 100})
            for c in gh(f"/repos/{OWNER}/{name}/commits?{q}", token):
                if c["sha"] in seen:
                    continue
                seen.add(c["sha"])
                author = ((c.get("author") or {}).get("login") or c["commit"]["author"].get("name") or "")
                if author.endswith("[bot]") or author == "github-actions":
                    continue  # 자동 갱신 커밋은 빼요
                line = c["commit"]["message"].strip().splitlines()[0] if c["commit"]["message"].strip() else ""
                line = SECRET.sub("(가림)", line)[:150]
                if line:
                    commits.setdefault(name, []).append(line)
    total = 0
    for name in list(commits):
        commits[name] = commits[name][: max(0, MAX_COMMITS - total)]
        total += len(commits[name])
    return {k: v for k, v in commits.items() if v}


RULES = """너는 개인 개발자의 하루 정리를 돕는다. 오늘 저장소별 커밋 메시지 목록을 받는다.
한국어로 짧게 정리한다:
- 첫 줄: 오늘 한 일을 한 문장으로.
- 그다음 저장소(프로젝트)별로 "- 이름: 한 일" 한 줄씩, 많아도 6줄. 비슷한 커밋은 묶는다.
- 마지막 줄: 이어서 할 만해 보이는 일 하나를 "다음:"으로 시작해 쓴다. 근거가 없으면 생략한다.
- 비밀번호, 토큰, 주소(URL), 개인정보처럼 보이는 것은 절대 쓰지 않는다. "(가림)"은 그대로 두지 말고 빼고 쓴다.
- 굵은 글씨나 제목 기호(#, **) 없이 일반 글로 쓴다. 전체 700자 이내."""


def gemini(commits):
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    model = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-3.8-flash"
    if not re.fullmatch(r"[a-z0-9.\-]+", model):
        return None
    body = {
        "systemInstruction": {"parts": [{"text": RULES}]},
        "contents": [{"role": "user", "parts": [{"text": json.dumps(commits, ensure_ascii=False)}]}],
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    data = json.dumps(body, ensure_ascii=False).encode()
    for attempt in range(3):
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                res = json.load(r)
            txt = "".join(p.get("text", "") for p in res["candidates"][0]["content"]["parts"] if not p.get("thought"))
            u = res.get("usageMetadata", {})
            print(f"모델 {model}, 토큰 입력 {u.get('promptTokenCount')} 출력 {u.get('candidatesTokenCount')}")
            return txt.strip() or None
        except urllib.error.HTTPError as e:
            print(f"Gemini 응답 {e.code}")
            if e.code in (429, 500, 503, 504):
                time.sleep(15 * (attempt + 1))
                continue
            return None
        except (urllib.error.URLError, KeyError, IndexError, json.JSONDecodeError):
            time.sleep(5)
    return None


def plain(commits):
    lines = []
    for name, msgs in commits.items():
        shown = " / ".join(msgs[:3]) + (f" 외 {len(msgs) - 3}개" if len(msgs) > 3 else "")
        lines.append(f"- {name} ({len(msgs)}개): {shown}")
    return "\n".join(lines)


def main():
    now = dt.datetime.now(KST)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    label = f"{now.month}월 {now.day}일"
    commits = collect(start)
    if not commits:
        text = f"🌙 {label} 하루 정리\n오늘은 커밋이 없어요. 메모로 남길 게 있으면 Claude에게 \"하루 정리해 줘\"라고 하면 돼요."
    else:
        n = sum(len(v) for v in commits.values())
        print(f"저장소 {len(commits)}개, 커밋 {n}개")
        summary = gemini(commits)
        if summary:
            summary = SECRET.sub("", summary).replace("**", "")
        else:
            summary = "Gemini가 답하지 않아 커밋 목록만 보내요.\n" + plain(commits)
        text = f"🌙 {label} 하루 정리 초안\n{summary}\n\njournal에 남기려면 Claude에게 \"하루 정리해 줘\"라고 하면 돼요."
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(text[:1900])
    print(f"보낼 글 {len(text)}자를 만들었어요")  # 저장소가 공개라 실행 기록에 내용은 남기지 않아요


if __name__ == "__main__":
    main()
