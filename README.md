# addx-feed

IT 용어와 IT 뉴스 데이터입니다. 하루 네 번 자동으로 갱신합니다.

- `terms.json`: `{updated, items: [{name, area, meaning, why, added, sources: [{title, url}]}]}`
- `news.json`: `{updated, items: [{date, title, source, url, summary, keys, section: "main" | "security", topic}]}`, 최근 7일
- `notify.json`: `{id, text}`. 올리면 GitHub Actions가 `text`를 디스코드로 보냅니다. `id`가 바로 앞 알림과 같으면 보내지 않으니, 알릴 때마다 새 `id`를 씁니다(예: `2026-12-12-1200`).

## 지킬 것
- 공개된 기사와 문서에서 나온 내용만 씁니다. 요약은 직접 쓰고, 주소는 `https://`만 씁니다.
- 개인 이야기(경력, 쓰는 도구, 일하는 곳), 고객사, 업무 내부 정보는 적지 않습니다. `why`는 누구에게나 맞는 말로 씁니다.
