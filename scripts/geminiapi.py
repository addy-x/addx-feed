"""Gemini generateContent 호출을 한곳에 모은다. 모델 이름이 바뀌어도 멈추지 않게 후보를 차례로 시도한다.

시도 순서(같은 이름은 한 번만):
  1. GEMINI_MODEL 변수 값 (설정돼 있으면)
  2. 모델 목록(ListModels)에서 고른 최신 안정판 Flash  예) gemini-3.8-flash
     - 이름이 정확히 gemini-<버전>-flash 인 것만 (lite·tts·image·live·preview·exp·latest 제외)
     - generateContent를 지원하는 것만
  3. 고정 이름 FALLBACK_MODEL
  4. 별칭 LATEST_ALIAS (미리보기 모델로 넘어갈 수 있어 맨 마지막)

모델 없음(404)이나 그 모델만의 거절(400), 재시도해도 안 풀리는 한도·서버 오류면 다음 후보로 넘어간다.
응답이 제한 시간 안에 안 오면(멈춤) 같은 모델을 다시 기다리지 않고 다음 후보로 간다.
API 키가 틀렸거나 막힌 경우(401·403)와 연결 자체가 안 되는 경우는 다른 모델로 바꿔도 소용없어 바로 멈춘다.
전체 시간은 budget 초를 넘지 않는다(워크플로 제한 시간 안에 실패 알림이 가게).
API 키는 어디에도 출력하지 않는다.
"""
import json, re, time, urllib.error, urllib.request

API = "https://generativelanguage.googleapis.com/v1beta"
FALLBACK_MODEL = "gemini-3.8-flash"
LATEST_ALIAS = "gemini-flash-latest"
NAME_OK = re.compile(r"[a-z0-9.\-]+")
STABLE_FLASH = re.compile(r"gemini-(\d+(?:\.\d+)*)-flash")
TRANSIENT = (429, 500, 502, 503, 504)


class GeminiError(Exception):
    pass


def _mask(text, key):
    return text.replace(key, "***") if key else text


def pick_stable_flash(models):
    """ListModels의 models 배열에서 최신 안정판 Flash 이름을 고른다. 없으면 None."""
    best = None
    for m in models or []:
        name = str(m.get("name", "")).removeprefix("models/")
        hit = STABLE_FLASH.fullmatch(name)
        if not hit or "generateContent" not in (m.get("supportedGenerationMethods") or []):
            continue
        ver = tuple(int(x) for x in hit.group(1).split("."))
        if best is None or ver > best[0]:
            best = (ver, name)
    return best[1] if best else None


def list_models(key, timeout=30):
    """generateContent에 쓸 수 있는 모델 목록. 실패하면 빈 목록."""
    out, token = [], ""
    for _ in range(5):
        url = f"{API}/models?pageSize=1000" + (f"&pageToken={token}" if token else "")
        req = urllib.request.Request(url, headers={"x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                res = json.load(r)
        except (urllib.error.URLError, OSError, ValueError) as e:
            print(f"모델 목록을 읽지 못했어요: {type(e).__name__}")
            break
        out += res.get("models", [])
        token = res.get("nextPageToken", "")
        if not token or not re.fullmatch(r"[A-Za-z0-9_\-=]+", token):
            break
    return out


def candidates(env_model, key, lister=list_models):
    order = []
    if env_model:
        if NAME_OK.fullmatch(env_model):
            order.append(env_model)
        else:
            print("GEMINI_MODEL 이름이 이상해서 건너뛰어요")
    auto = pick_stable_flash(lister(key))
    if auto:
        order.append(auto)
    order += [FALLBACK_MODEL, LATEST_ALIAS]
    seen, uniq = set(), []
    for m in order:
        if m not in seen:
            seen.add(m)
            uniq.append(m)
    return uniq


def _is_timeout(e):
    return isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError)


def generate(body, key, env_model="", timeout=240, attempts=4, wait=20, budget=600,
             lister=list_models, sleep=time.sleep, clock=time.monotonic):
    """후보 모델을 차례로 시도해 (응답 JSON, 쓴 모델 이름)을 돌려준다. 모두 실패하면 GeminiError.

    budget: 전체에 쓸 최대 초. 워크플로 제한 시간 안에 끝나 실패 알림이 가게 한다.
    """
    data = json.dumps(body, ensure_ascii=False).encode()
    errors = []
    end = clock() + budget
    for model in candidates(env_model, key, lister):
        url = f"{API}/models/{model}:generateContent"
        last = ""
        for attempt in range(attempts):
            left = end - clock()
            if left < 15:
                errors.append("시간이 다 됐어요")
                raise GeminiError(" / ".join(errors))
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "x-goog-api-key": key})
            try:
                with urllib.request.urlopen(req, timeout=min(timeout, left)) as r:
                    return json.load(r), model
            except urllib.error.HTTPError as e:
                last = _mask(f"{e.code} {e.read()[:300].decode(errors='replace')}", key)
                if e.code in (401, 403):
                    raise GeminiError(f"API 키가 거절됐어요: {last}")
                if e.code in TRANSIENT and attempt < attempts - 1 and end - clock() > wait * (attempt + 1) + 15:
                    sleep(wait * (attempt + 1))
                    continue
                break  # 404·400 등 이 모델만의 문제거나 재시도를 다 썼으면 다음 모델로
            except (urllib.error.URLError, OSError) as e:
                last = _mask(str(getattr(e, "reason", e)), key)
                if _is_timeout(e):
                    last = "응답이 너무 늦어요"
                    break  # 이 모델이 멈춘 것일 수 있어 다음 모델로
                if attempt < attempts - 1:
                    sleep(10)
                    continue
                # 연결 자체가 안 되면 다른 모델로 바꿔도 같으니 여기서 멈춘다
                raise GeminiError(f"Gemini에 연결하지 못했어요: {last}")
            except ValueError:
                last = "답이 JSON이 아니에요"
                break
        print(f"모델 {model} 실패, 다음 후보로: {last[:120]}")
        errors.append(f"{model}: {last[:200]}")
    raise GeminiError(" / ".join(errors) or "시도할 모델이 없어요")


def used_model(res, model):
    """별칭을 썼을 때 실제 모델 이름(modelVersion)을 함께 보여 준다."""
    real = res.get("modelVersion")
    return f"{model} ({real})" if real and real != model else model
