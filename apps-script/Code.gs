/**
 * ADDX 예약 실행
 * GitHub Actions의 예약 실행(cron)은 늦어지거나 빠질 수 있어서,
 * 5분마다 이 스크립트가 돌며 정해진 시각이 된 작업을 workflow_dispatch로 실행합니다.
 *
 * 준비: 프로젝트 설정 > 스크립트 속성에 GITHUB_TOKEN(addx-feed 저장소, Actions 읽기·쓰기 권한)을 넣고
 *       setup()을 한 번 실행합니다.
 */
const REPO = 'addy-x/addx-feed';
const TZ = 'Asia/Seoul';
const GRACE_MIN = 60; // 정해진 시각에서 60분이 넘게 지났으면 보내지 않아요(늦은 알림 방지)

// 시각은 한국 시간. day가 있으면 그날(매달 며칠)에만 실행해요.
const JOBS = [
  { id: 'weather-today',    at: '06:15', workflow: 'weather.yml',   inputs: { tomorrow: 'false' } },
  { id: 'news-digest',      at: '06:50', workflow: 'feed.yml',      inputs: { digest: 'true' } },
  { id: 'plugin-monthly',   at: '10:00', workflow: 'reminders.yml', inputs: { which: 'monthly' }, day: 1 },
  { id: 'news-1150',        at: '11:50', workflow: 'feed.yml',      inputs: { digest: 'false' } },
  { id: 'news-1750',        at: '17:50', workflow: 'feed.yml',      inputs: { digest: 'false' } },
  { id: 'weather-tomorrow', at: '20:45', workflow: 'weather.yml',   inputs: { tomorrow: 'true' } },
  { id: 'news-2050',        at: '20:50', workflow: 'feed.yml',      inputs: { digest: 'false' } },
  { id: 'day-wrap',         at: '21:30', workflow: 'reminders.yml', inputs: { which: 'daily' } },
];

/** 5분마다 트리거가 부르는 함수 */
function tick() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(10 * 1000)) return;
  try {
    const props = PropertiesService.getScriptProperties();
    const now = nowSeoul_();
    const failed = [];
    JOBS.forEach(function (job) {
      if (!isDue_(job, now) || props.getProperty('done:' + job.id) === now.date) return;
      const code = dispatch_(job);
      if (code === 204) {
        props.setProperty('done:' + job.id, now.date);
      } else {
        failed.push(job.id + ' (' + code + ')');
      }
    });
    // 실패하면 오류를 내서 구글이 실패 알림 메일을 보내게 해요. 다음 5분에 다시 시도해요.
    if (failed.length) throw new Error('실행 요청 실패: ' + failed.join(', '));
  } finally {
    lock.releaseLock();
  }
}

/** 처음 한 번 실행: 5분 트리거를 만들고, 오늘 이미 지난 작업은 보낸 것으로 쳐요 */
function setup() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'tick') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('tick').timeBased().everyMinutes(5).create();
  const props = PropertiesService.getScriptProperties();
  const now = nowSeoul_();
  JOBS.forEach(function (job) {
    if (toMin_(job.at) <= now.min) props.setProperty('done:' + job.id, now.date);
  });
  Logger.log('5분 트리거를 만들었어요. 다음 작업부터 실행돼요.');
}

/** 토큰 확인: 메시지는 보내지 않고 워크플로 목록만 읽어요 */
function checkToken() {
  const res = UrlFetchApp.fetch('https://api.github.com/repos/' + REPO + '/actions/workflows', {
    headers: headers_(), muteHttpExceptions: true,
  });
  Logger.log('응답 ' + res.getResponseCode() + (res.getResponseCode() === 200 ? ' — 토큰이 잘 돼요' : ' — 토큰이나 권한을 확인해 주세요'));
}

function dispatch_(job) {
  const res = UrlFetchApp.fetch(
    'https://api.github.com/repos/' + REPO + '/actions/workflows/' + job.workflow + '/dispatches', {
      method: 'post',
      contentType: 'application/json',
      headers: headers_(),
      payload: JSON.stringify({ ref: 'main', inputs: job.inputs }),
      muteHttpExceptions: true,
    });
  return res.getResponseCode();
}

function headers_() {
  const token = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  if (!token) throw new Error('스크립트 속성에 GITHUB_TOKEN이 없어요');
  return {
    Authorization: 'Bearer ' + token,
    Accept: 'application/vnd.github+json',
    'X-GitHub-Api-Version': '2022-11-28',
  };
}

function isDue_(job, now) {
  if (job.day && job.day !== now.day) return false;
  const diff = now.min - toMin_(job.at);
  return diff >= 0 && diff <= GRACE_MIN;
}

function nowSeoul_() {
  const d = new Date();
  return {
    date: Utilities.formatDate(d, TZ, 'yyyy-MM-dd'),
    day: Number(Utilities.formatDate(d, TZ, 'd')),
    min: toMin_(Utilities.formatDate(d, TZ, 'HH:mm')),
  };
}

function toMin_(hhmm) {
  const p = hhmm.split(':');
  return Number(p[0]) * 60 + Number(p[1]);
}
