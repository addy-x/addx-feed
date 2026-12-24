"""오늘(한국 시간) addy-x 저장소들의 커밋 메시지를 모아 Gemini가 하루 정리 초안을 쓰게 한다.

사용: python3 -I scripts/daywrap.py  →  /tmp/addx/daywrap.txt 에 디스코드로 보낼 글을 쓴다.
환경 변수: READ_TOKEN(다른 저장소를 읽는 토큰, 없으면 공개 저장소만), GEMINI_API_KEY, GEMINI_MODEL, OWNER,
          DAYWRAP_REPOS(하루 정리에 넣을 저장소 이름, 쉼표나 줄바꿈으로 나눈다)
커밋 메시지 첫 줄만 쓰고, 파일 내용이나 바뀐 코드는 읽지 않는다.

업무 저장소의 커밋 제목이 밖으로 나가지 않게, DAYWRAP_REPOS에 적힌 저장소만 읽는다.
잠금 표시(.claude/gemini-off)는 보통 PC의 폴더에만 있고 GitHub에는 없어서, 표시가 없다고 안 잠긴 것으로 볼 수 없다.
목록에 있어도 GitHub에 잠금 표시가 있거나 확인하지 못하면 뺀다. 이 저장소는 공개라 저장소 이름은 어디에도 출력하지 않는다.
"""
import datetime as dt, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # -I로 실행해도 같은 폴더의 geminiapi를 읽게
import geminiapi

OWNER = os.environ.get("OWNER", "addy-x")
KST = dt.timezone(dt.timedelta(hours=9))
OUT = "/tmp/addx/daywrap.txt"
MAX_COMMITS = 120
MAX_BRANCHES = 100  # 한 번에 받는 가지 수. 이만큼 차면 다 봤는지 알 수 없다
LOCK = ".claude/gemini-off"

# 커밋 메시지에 섞여 들어간 비밀값처럼 보이는 것은 가린다
SECRET = re.compile(
    r"(?i)(password|passwd|pw|비밀번호|token|secret|api[_ -]?key|otp)\s*[:=]\s*\S+"
    r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AIza[0-9A-Za-z_-]{20,}"
    r"|https://\S*discord\S*/webhooks/\S+|\b[A-Za-z0-9+/_-]{32,}\b"
)


class GitHubError(Exception):
    """GitHub에서 읽지 못했다. 실행 기록이 공개라 글에 저장소 이름이나 주소를 넣지 않는다."""

    def __init__(self, text, code=0):
        super().__init__(text)
        self.code = code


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
            if e.code >= 500 and attempt < 2:
                time.sleep(3)
                continue
            raise GitHubError(f"GitHub가 {e.code}로 거절했어요", e.code) from None
        except (OSError, ValueError):  # 연결 실패, 시간 초과, 깨진 답
            time.sleep(3)
    raise GitHubError("GitHub에 연결하지 못했어요")


def allowed():
    """하루 정리에 넣어도 되는 저장소 이름(소문자)"""
    return {n.strip().lower() for n in re.split(r"[,\n]", os.environ.get("DAYWRAP_REPOS", "")) if n.strip()}


def open_branches(name, token):
    """잠기지 않은 것을 확인한 저장소의 가지 이름들. 잠겼거나 확인하지 못했으면 None."""
    try:
        branches = [b["name"] for b in gh(f"/repos/{OWNER}/{name}/branches?per_page={MAX_BRANCHES}", token)]
        if not branches or len(branches) >= MAX_BRANCHES:
            return None
        for b in branches:
            tree = gh(f"/repos/{OWNER}/{name}/git/trees/{urllib.parse.quote(b, safe='')}?recursive=1", token)
            if tree["truncated"] or any(("/" + f["path"]).lower().endswith("/" + LOCK) for f in tree["tree"]):
                return None
        return branches
    except (GitHubError, KeyError, TypeError, AttributeError):
        return None


def collect(start):
    """(저장소별 커밋 제목, 오늘 바뀌었지만 뺀 저장소 수)"""
    ok = allowed()
    token = os.environ.get("READ_TOKEN", "").strip()
    since = start.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if token and os.environ.get("READ_TOKEN_IS_PAT") == "1":
        repos = gh("/user/repos?per_page=100&sort=pushed&affiliation=owner", token)
    else:
        repos = gh(f"/users/{OWNER}/repos?per_page=100&sort=pushed", token)
    commits, seen, left_out = {}, set(), 0
    for repo in repos:
        if repo.get("owner", {}).get("login") != OWNER or (repo.get("pushed_at") or "") < since:
            continue
        name = repo["name"]
        branches = open_branches(name, token) if name.lower() in ok else None
        if branches is None:
            left_out += 1
            continue
        for b in branches:
            q = urllib.parse.urlencode({"sha": b, "since": since, "per_page": 100})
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
    return {k: v for k, v in commits.items() if v}, left_out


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
    body = {
        "systemInstruction": {"parts": [{"text": RULES}]},
        "contents": [{"role": "user", "parts": [{"text": json.dumps(commits, ensure_ascii=False)}]}],
    }
    try:
        res, model = geminiapi.generate(body, key, os.environ.get("GEMINI_MODEL", "").strip(), timeout=120, attempts=3, wait=15, budget=300)
        txt = "".join(p.get("text", "") for p in res["candidates"][0]["content"]["parts"] if not p.get("thought"))
    except geminiapi.GeminiError as e:
        print(f"Gemini가 답하지 않았어요: {str(e)[:300]}")
        return None
    except (KeyError, IndexError, TypeError):
        print("Gemini 답을 읽지 못했어요")
        return None
    u = res.get("usageMetadata", {})
    print(f"모델 {geminiapi.used_model(res, model)}, 토큰 입력 {u.get('promptTokenCount')} 출력 {u.get('candidatesTokenCount')}")
    return txt.strip() or None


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
    try:
        commits, left_out = collect(start)
    except GitHubError as e:
        sys.exit(str(e))
    note = f"\n(업무용이거나 잠금을 확인하지 못한 저장소 {left_out}개는 뺐어요.)" if left_out else ""
    if not allowed():
        text = f"🌙 {label} 하루 정리\n하루 정리에 넣을 저장소를 아직 정하지 않아서 커밋을 읽지 않았어요. addx-feed의 DAYWRAP_REPOS 시크릿에 저장소 이름을 적어 주세요."
    elif not commits:
        text = f"🌙 {label} 하루 정리\n오늘은 정리할 커밋이 없어요.{note} 메모로 남길 게 있으면 Claude에게 \"하루 정리해 줘\"라고 하면 돼요."
    else:
        n = sum(len(v) for v in commits.values())
        print(f"저장소 {len(commits)}개, 커밋 {n}개")
        summary = gemini(commits)
        if summary:
            summary = SECRET.sub("", summary).replace("**", "")
        else:
            summary = "Gemini가 답하지 않아 커밋 목록만 보내요.\n" + plain(commits)
        text = f"🌙 {label} 하루 정리 초안\n{summary[:1700]}\n{note}\njournal에 남기려면 Claude에게 \"하루 정리해 줘\"라고 하면 돼요."
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(text[:1900])
    print(f"보낼 글 {len(text)}자를 만들었어요")  # 저장소가 공개라 실행 기록에 내용은 남기지 않아요


if __name__ == "__main__":
    main()
