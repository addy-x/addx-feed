# addx-feed

IT 용어와 IT 뉴스 데이터입니다. 하루 네 번(06:50, 11:50, 17:50, 20:50 KST) GitHub Actions가 Gemini로 갱신합니다. 정해진 시각의 실행은 GitHub 예약 실행 대신 구글 Apps Script(`apps-script/Code.gs`)가 그 시각에 깨어나 workflow_dispatch로 부릅니다.

- `terms.json`: `{updated, items: [{name, area, meaning, why, added, sources: [{title, url}]}]}`
- `news.json`: `{updated, items: [{date, title, source, url, summary, keys, section: "main" | "security", topic}]}`, 최근 7일
- `notify.json`: `{id, text}`. 올리면 GitHub Actions가 `text`를 디스코드로 보냅니다. `id`가 바로 앞 알림과 같으면 보내지 않으니, 알릴 때마다 새 `id`를 씁니다(예: `2026-12-12-1200`).
- `digest.json`: `{id, date, items: [{title, summary, source, url, tag}]}`. 매일 아침 그날 주요 뉴스 10개 정도를 한국어로 올리면 GitHub Actions가 디스코드로 보냅니다. `title`은 한국어 제목, `summary`는 한국어 요약 2~3문장, `source`는 출처, `url`은 원문 링크(`https://`), `tag`는 키워드 또는 `보안·해킹`입니다. 기사마다 카드(임베드) 하나로, 5개씩 나눠 보냅니다. `id`는 `YYYY-MM-DD-digest`처럼 날마다 새로 쓰고, 바로 앞과 같으면 보내지 않습니다.
- `keywords.json`: `{keywords: [{name, query}], security: [{name, query}]}`. 관심 키워드와 보안 주제. `query`는 뉴스 검색어입니다.
- `feeds.json`: `{per_feed, max_age_hours, search, feeds: [{name, url}]}`. 기사 후보를 모을 RSS 피드와 키워드 검색 RSS.

## 자동 갱신
- `.github/workflows/feed.yml`이 피드와 검색 RSS에서 최근 48시간 기사를 모으고, Gemini(`GEMINI_API_KEY` 시크릿, 모델은 아래 "Gemini 모델 고르기")가 키워드에 맞는 기사를 골라 한국어로 요약합니다. Gemini는 후보 번호로만 기사를 가리키므로 없는 주소는 들어가지 않습니다.
- 새 기사는 `news.json`에, 새 용어는 `terms.json`에 더합니다. 새 용어나 긴급 보안 소식이 있으면 `notify.json`을, 06:50 실행에서는 `digest.json`을 쓰고 디스코드로 보냅니다. 실패하면 디스코드에 한 줄로 알립니다.
- `GEMINI_API_KEY`가 없으면 피드만 모으고 끝냅니다. 손으로 돌릴 때는 Actions에서 `Gemini 뉴스·용어 갱신`을 실행합니다(`dry_run`은 피드만 확인).

## 날씨 알림
- `.github/workflows/weather.yml`이 매일 06:15 KST에는 오늘, 20:45 KST에는 내일 예보를 Open-Meteo(키 없음)에서 받아 디스코드로 보냅니다. 곳마다 최저·최고 기온, 비·눈 오는 시간대와 확률, 출근길(7~9시)·퇴근길(18~20시) 비 소식, 우산을 챙길지 알려 줍니다.
- 위치는 `WEATHER_LOCATIONS` 시크릿(`[{"label": "집", "lat": 0.00, "lon": 0.00}, ...]`)에서만 읽고, 파일·커밋·로그에 남기지 않습니다.
- 날씨는 `DISCORD_WEATHER_WEBHOOK` 시크릿의 채널로 보냅니다. 이 시크릿이 없으면 `DISCORD_WEBHOOK`으로 보냅니다.

## 지킬 것
- 공개된 기사와 문서에서 나온 내용만 씁니다. 요약은 직접 쓰고, 주소는 `https://`만 씁니다.
- 개인 이야기(경력, 쓰는 도구, 일하는 곳), 고객사, 업무 내부 정보는 적지 않습니다. `why`는 누구에게나 맞는 말로 씁니다.

## 예약 실행(Apps Script)

GitHub Actions의 예약 실행은 늦어지거나 빠질 때가 있어서 워크플로에서 cron을 뺐습니다. 대신 `apps-script/Code.gs`가 작업 시각에만 1회용 트리거로 깨어나 그 시각의 작업(날씨 06:15·20:45, 오늘의 뉴스 06:50, 뉴스 갱신 11:50·17:50·20:50, 하루 정리 21:30, 매달 1일 10:00 플러그인 정리)을 한 번씩 실행하고, 다음 작업 시각에 트리거를 다시 겁니다. 실패하면 5분 뒤에 다시 시도하고, 시각에서 60분이 넘게 지났으면 보내지 않습니다. 뉴스 갱신은 실행을 요청하고 45분 뒤에 결과를 보고, 실패했으면 한 번만 더 실행합니다(Gemini 하루 한도 초과, 취소는 빼고). 매일 새벽 5시쯤 도는 안전장치 트리거가 끊긴 트리거를 다시 겁니다.

1. GitHub에서 fine-grained 토큰을 만듭니다. 저장소는 `addx-feed` 하나만, 권한은 Actions 읽기·쓰기만 줍니다.
2. script.google.com에서 새 프로젝트를 만들고 `Code.gs` 내용을 붙여 넣습니다.
3. 프로젝트 설정의 스크립트 속성에 `GITHUB_TOKEN`으로 토큰을 넣습니다.
4. `checkToken`을 실행해 응답 200을 확인하고, `setup`을 한 번 실행합니다.

## 하루 정리 초안(21:30)

`.github/workflows/reminders.yml`의 하루 정리는 `scripts/daywrap.py`가 오늘(한국 시간) addy-x 저장소들의 커밋 메시지 첫 줄을 모아 Gemini에게 짧은 초안을 쓰게 하고 디스코드로 보냅니다. 파일 내용이나 바뀐 코드는 읽지 않고, 자동 갱신 커밋은 빼며, 비밀값처럼 보이는 글자는 가립니다. 이 저장소는 공개라 실행 기록에는 개수만 남깁니다.

비공개 저장소까지 보려면 fine-grained 토큰(저장소 전체, Contents 읽기 전용)을 `ADDX_READ_TOKEN` 시크릿으로 넣습니다. 없으면 공개 저장소만 봅니다.

업무 저장소의 커밋 제목이 Gemini나 디스코드로 가지 않게, `DAYWRAP_REPOS` 시크릿에 적은 저장소만 읽습니다(이름을 쉼표나 줄바꿈으로 나눕니다). 비어 있으면 아무 저장소도 읽지 않습니다. 새 저장소는 여기에 적어야 하루 정리에 들어가고, 나중에 업무용으로 잠근 저장소는 여기서 지워야 합니다. 잠금 표시(`.claude/gemini-off`)는 PC에만 있어 GitHub에서는 보이지 않기 때문입니다. 목록에 있어도 GitHub에 잠금 표시가 있거나 확인하지 못하면 뺍니다. 뺀 저장소는 디스코드에 개수만 적고, 이름은 실행 기록에도 남기지 않습니다. 이 저장소는 공개이니 코드·README·시험에 업무 저장소 이름을 적지 않습니다.

## Gemini 모델 고르기

새 모델이 나오거나 이름이 바뀌어도 멈추지 않게 `scripts/geminiapi.py`가 아래 순서로 시도합니다. 같은 이름은 한 번만 시도합니다.

1. `GEMINI_MODEL` 변수 값(설정했을 때만)
2. 기본: Gemini 모델 목록에서 고른 최신 안정판 Flash-Lite(이름이 정확히 `gemini-<버전>-flash-lite`인 것, tts·preview·latest 등 제외). 목록에서 못 찾으면 `gemini-3.5-flash-lite`
3. 예비: 같은 방법으로 고른 최신 안정판 Flash(`gemini-<버전>-flash`). 못 찾으면 `gemini-3.8-flash`

뉴스 갱신과 하루 정리가 같은 순서를 씁니다.

별칭 `gemini-flash-latest`는 Flash와 같은 모델을 가리켜 예비가 되지 않으니 쓰지 않습니다. 응답을 빨리 받으려고 `thinkingLevel`은 `low`로 부릅니다.

모델 없음(404)이나 재시도해도 안 풀리는 분당 한도·서버 오류면 다음 후보로 넘어가고, 응답이 제한 시간 안에 안 오면 다음 모델로 넘어가며, API 키 거절(401·403)이나 연결 실패면 바로 멈춥니다. 하루 한도는 모델마다 따로라서, 한 모델이 걸리면 그 모델은 다시 부르지 않고 다음 모델을 한 번만 불러 봅니다. 모두 하루 한도면 바로 멈춥니다. 걸린 한도의 이름과 값은 실행 기록에 `걸린 한도: …`로 남습니다. 전체 시도는 뉴스 10분·하루 정리 5분 안에 끝나 워크플로 제한 시간 전에 실패 알림이 갑니다. 실제로 쓴 모델은 실행 기록에 `모델 …`으로 남습니다. 시험은 `python3 -I -m unittest discover -s tests`(키·네트워크 필요 없음).
