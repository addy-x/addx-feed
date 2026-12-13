/**
 * ADDX 예약 실행
 * GitHub Actions의 예약 실행(cron)은 늦어지거나 빠질 수 있어서,
 * 정해진 시각에만 이 스크립트가 깨어나 그 시각의 작업을 workflow_dispatch로 실행합니다.
 * 한 번 돌 때마다 다음 작업 시각에 1회용 트리거를 다시 겁니다(하루 8번 정도).
 *
 * 준비: 프로젝트 설정 > 스크립트 속성에 GITHUB_TOKEN(addx-feed 저장소, Actions 읽기·쓰기 권한)을 넣고
 *       setup()을 한 번 실행합니다.
 */
const REPO = 'addy-x/addx-feed';
const TZ = 'Asia/Seoul';
const GRACE_MIN = 60; // 정해진 시각에서 60분이 넘게 지났으면 보내지 않아요(늦은 알림 방지)
const EARLY_MIN = 2;  // 트리거가 조금 일찍 깨어나도 그 시각의 작업으로 쳐요
const RETRY_MIN = 5;  // 실패하면 5분 뒤에 다시 시도해요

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

/** 정해진 시각에 1회용 트리거가 부르는 함수 */
function tick() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(30 * 1000)) return; // 다른 실행이 돌고 있으면 그쪽이 다음 트리거를 걸어요
  const failed = [];
  let retryAt = null;
  try {
    const props = PropertiesService.getScriptProperties();
    const now = nowSeoul_();
    JOBS.forEach(function (job) {
      if (!isDue_(job, now) || props.getProperty('done:' + job.id) === now.date) return;
      const code = dispatch_(job);
      if (code === 204) {
        props.setProperty('done:' + job.id, now.date);
      } else {
        failed.push(job.id + ' (' + code + ')');
        // 아직 늦지 않았으면 5분 뒤에 다시 시도해요
        if (now.min + RETRY_MIN - toMin_(job.at) <= GRACE_MIN) retryAt = new Date(Date.now() + RETRY_MIN * 60 * 1000);
      }
    });
  } finally {
    // 무슨 일이 있어도 다음 트리거는 걸어요
    try { armNext_(retryAt); } finally { lock.releaseLock(); }
  }
  // 실패하면 오류를 내서 구글이 실패 알림 메일을 보내게 해요
  if (failed.length) throw new Error('실행 요청 실패: ' + failed.join(', '));
}

/** 안전장치: 매일 새벽 5시쯤 한 번 돌며, 혹시 끊긴 트리거를 다시 걸어요 */
function keepAlive() {
  tick();
}

/** 처음 한 번 실행: 트리거를 새로 걸고, 오늘 이미 지난 작업은 보낸 것으로 쳐요 */
function setup() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    const h = t.getHandlerFunction();
    if (h === 'tick' || h === 'keepAlive') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('keepAlive').timeBased().everyDays(1).atHour(5).inTimezone(TZ).create();
  const props = PropertiesService.getScriptProperties();
  const now = nowSeoul_();
  JOBS.forEach(function (job) {
    if (toMin_(job.at) <= now.min) props.setProperty('done:' + job.id, now.date);
  });
  armNext_(null);
}

/** 지금 걸려 있는 다음 실행 시각을 로그로 보여 줘요 */
function showNext() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    Logger.log(t.getHandlerFunction() + ' 트리거가 걸려 있어요');
  });
  Logger.log('다음 작업 시각: ' + fmt_(nextJobTime_(new Date())));
}

function armNext_(retryAt) {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'tick') ScriptApp.deleteTrigger(t);
  });
  let next = nextJobTime_(new Date());
  if (retryAt && retryAt < next) next = retryAt;
  ScriptApp.newTrigger('tick').timeBased().at(next).create();
  Logger.log('다음 실행: ' + fmt_(next));
}

/** 지금보다 뒤에 오는 가장 가까운 작업 시각 */
function nextJobTime_(from) {
  for (let i = 0; i <= 32; i++) {
    const base = new Date(from.getTime() + i * 24 * 60 * 60 * 1000);
    const date = Utilities.formatDate(base, TZ, 'yyyy-MM-dd');
    const day = Number(Utilities.formatDate(base, TZ, 'd'));
    let best = null;
    JOBS.forEach(function (job) {
      if (job.day && job.day !== day) return;
      const t = Utilities.parseDate(date + ' ' + job.at, TZ, 'yyyy-MM-dd HH:mm');
      if (t.getTime() > from.getTime() + 30 * 1000 && (!best || t < best)) best = t;
    });
    if (best) return best;
  }
  throw new Error('다음 작업 시각을 찾지 못했어요');
}

/** 토큰 확인: 메시지는 보내지 않고 워크플로 목록만 읽어요 */
function checkToken() {
  const res = UrlFetchApp.fetch('https://api.github.com/repos/' + REPO + '/actions/workflows', {
    headers: headers_(), muteHttpExceptions: true,
  });
  Logger.log('응답 ' + res.getResponseCode() + (res.getResponseCode() === 200 ? ' — 토큰이 잘 돼요' : ' — 토큰이나 권한을 확인해 주세요'));
}

function dispatch_(job) {
  try {
    return dispatchOnce_(job);
  } catch (e) {
    return String(e.message || e);
  }
}

function dispatchOnce_(job) {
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
  return diff >= -EARLY_MIN && diff <= GRACE_MIN;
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

function fmt_(d) {
  return Utilities.formatDate(d, TZ, 'yyyy-MM-dd HH:mm');
}
