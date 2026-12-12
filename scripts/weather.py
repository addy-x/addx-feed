"""오늘(DAY=0) 또는 내일(DAY=1) 날씨를 Open-Meteo에서 받아 디스코드 알림 JSON(/tmp/addx/weather.json)을 만든다.

위치는 시크릿 WEATHER_LOCATIONS(JSON: [{"label": "집", "lat": 0.00, "lon": 0.00}, ...])에서만 읽는다.
저장소가 공개라서 좌표와 요청 주소는 화면·파일·로그 어디에도 남기지 않는다.
"""
import json, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
API = "https://api.open-meteo.com/v1/forecast"
RAIN_PROB = 30    # 이 확률 이상인 시간은 비·눈 소식으로 본다
UMBRELLA = 50     # 어느 곳이든 이 확률 이상이면 우산을 챙긴다
COMMUTE = {"출근길(7~9시)": range(7, 10), "퇴근길(18~20시)": range(18, 21)}
SNOW_CODES = {71, 73, 75, 77, 85, 86}
WEEK = "월화수목금토일"
DAY = 1 if os.environ.get("DAY") == "1" else 0  # 0이면 오늘, 1이면 내일


def locations():
    try:
        locs = json.loads(os.environ.get("WEATHER_LOCATIONS", ""))
        out = [{"label": str(l["label"])[:20], "lat": round(float(l["lat"]), 2), "lon": round(float(l["lon"]), 2)} for l in locs]
    except (ValueError, KeyError, TypeError):
        sys.exit("WEATHER_LOCATIONS 시크릿이 없거나 형식이 달라요")
    if not out:
        sys.exit("WEATHER_LOCATIONS에 위치가 없어요")
    return out


def forecast(locs):
    q = {
        "latitude": ",".join(str(l["lat"]) for l in locs),
        "longitude": ",".join(str(l["lon"]) for l in locs),
        "hourly": "temperature_2m,precipitation_probability,precipitation,snowfall,weather_code",
        "daily": "temperature_2m_max,temperature_2m_min",
        "timezone": "Asia/Seoul",
        "forecast_days": DAY + 1,
    }
    url = API + "?" + urllib.parse.urlencode(q)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "addx-feed"}), timeout=30) as r:
                data = json.load(r)
            return data if isinstance(data, list) else [data]
        except urllib.error.HTTPError as e:  # 주소에 좌표가 있으니 상태 코드만 남긴다
            last = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError):
            last = "연결 실패"
        time.sleep(10 * (attempt + 1))
    sys.exit(f"날씨를 받지 못했어요 ({last})")


def spans(hours):
    """[7, 8, 9, 15] -> ["7~9시", "15시"]"""
    out, start = [], None
    for i, h in enumerate(hours):
        if start is None:
            start = h
        if i + 1 == len(hours) or hours[i + 1] != h + 1:
            out.append(f"{start}~{h}시" if h != start else f"{h}시")
            start = None
    return out


def summarize(loc, d):
    hourly = d["hourly"]
    rows = []
    for i in range(DAY * 24, DAY * 24 + 24):
        t = hourly["time"][i]
        h = int(t[11:13])
        prob = hourly["precipitation_probability"][i] or 0
        mm = hourly["precipitation"][i] or 0
        snow = (hourly["snowfall"][i] or 0) > 0 or hourly["weather_code"][i] in SNOW_CODES
        rows.append({"h": h, "prob": prob, "mm": mm, "snow": snow})
    wet = [r for r in rows if r["prob"] >= RAIN_PROB or r["mm"] >= 0.1]
    daily = d["daily"]
    tmin, tmax = round(daily["temperature_2m_min"][DAY]), round(daily["temperature_2m_max"][DAY])
    kind = lambda rs: "비·눈" if any(r["snow"] for r in rs) and not all(r["snow"] for r in rs) else ("눈" if any(r["snow"] for r in rs) else "비")
    if wet:
        top = max(r["prob"] for r in wet)
        total = sum(r["mm"] for r in wet)
        amount = f", {total:.1f}mm" if total >= 0.1 else ""
        rain = f"{', '.join(spans([r['h'] for r in wet]))} {kind(wet)} (최대 {top}%{amount})"
    else:
        rain = "비·눈 소식 없어요"
    commute = {}
    for name, hrs in COMMUTE.items():
        rs = [r for r in wet if r["h"] in hrs]
        if rs:
            commute[name] = f"{loc['label']} {kind(rs)} {max(r['prob'] for r in rs)}%"
    need = any(r["prob"] >= UMBRELLA for r in rows if 6 <= r["h"] <= 22) or sum(r["mm"] for r in rows if 6 <= r["h"] <= 22) >= 1
    return f"**{loc['label']}** {tmin}° / {tmax}° · {rain}", commute, need


def main():
    locs = locations()
    data = forecast(locs)
    if len(data) != len(locs):
        sys.exit("날씨 응답 개수가 위치 수와 달라요")
    now = datetime.now(KST)
    day = now + timedelta(days=DAY)
    title = "🌙 내일 날씨" if DAY else "🌤 오늘 날씨"
    lines = [f"{title} ({day.month}월 {day.day}일 {WEEK[day.weekday()]})"]
    commute = {k: [] for k in COMMUTE}
    umbrella = False
    for loc, d in zip(locs, data):
        line, c, need = summarize(loc, d)
        lines.append(line)
        for k, v in c.items():
            commute[k].append(v)
        umbrella = umbrella or need
    for k, v in commute.items():
        lines.append(f"{k}: " + (", ".join(v) if v else "비·눈 소식 없어요"))
    lines.append("☂️ 우산: " + ("챙기세요" if umbrella else "필요 없어요"))
    os.makedirs("/tmp/addx", exist_ok=True)
    with open("/tmp/addx/weather.json", "w", encoding="utf-8") as f:
        json.dump({"id": now.strftime("weather-%Y-%m-%d-%H%M"), "text": "\n".join(lines)}, f, ensure_ascii=False)
    print(f"{len(locs)}곳 날씨를 정리했어요 (우산 {'챙기기' if umbrella else '필요 없음'})")


if __name__ == "__main__":
    main()
