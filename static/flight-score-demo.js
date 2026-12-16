import {comparisonText, endedToday, findScore, fresh, watchScores} from './flight-score.js?v=2';

const stamp = document.querySelector('#stamp');
const rows = document.querySelector('#rows');
const copy = document.querySelector('.copy');
const time = new Intl.DateTimeFormat('ja-JP', {
  timeZone: 'Asia/Tokyo', month:'numeric', day:'numeric', hour:'2-digit', minute:'2-digit', hourCycle:'h23',
});
const dayFormat = new Intl.DateTimeFormat('ja-JP', {
  timeZone: 'Asia/Tokyo', month: 'numeric', day: 'numeric', weekday: 'short',
});
const statusLabels = {cancelled: '欠航発表あり', unavailable: '算出不可', expired: '予測表示終了'};
let lastView;

const themes = document.querySelectorAll('.themes button');
function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  for (const button of themes) button.setAttribute('aria-pressed', button.dataset.theme === theme);
}
setTheme(document.documentElement.dataset.theme || 'dark');
for (const button of themes) {
  button.onclick = () => {
    setTheme(button.dataset.theme);
    try { localStorage.setItem('hac-score-theme', button.dataset.theme); } catch {}
  };
}

copy.onclick = async () => {
  try {
    await navigator.clipboard.writeText(document.querySelector('#api').href);
    copy.textContent = 'コピー済み';
  } catch {
    copy.textContent = 'URLを選択してください';
  }
};

function text(tag, value) {
  const el = document.createElement(tag);
  el.textContent = value;
  return el;
}

function render(data, now) {
  const valid = fresh(data, now);
  const today = new Date(now + 9 * 3600000).toISOString().slice(0, 10);
  const message = Number.isFinite(Date.parse(data?.updated_at)) ? '予報取得 ' + time.format(new Date(data.updated_at)) + '（日本時間）' : '';
  stamp.textContent = valid ? message : data
    ? message + '　更新待ちのためスコアを非表示にしています。'
    : '取得できませんでした。時間をおいて再度ご確認ください。';
  const state = JSON.stringify([data?.artifact_id, today, valid,
    data?.flights.map(r => now < Date.parse(r.display_until))]);
  if (state === lastView) return;
  lastView = state;
  rows.hidden = !valid;
  rows.replaceChildren();
  if (!valid) return;

  const flights = data.flights.filter(r => r.date >= today)
    .sort((a, b) => a.date.localeCompare(b.date) || a.flight.localeCompare(b.flight));
  let day;
  let currentDate;
  for (const flight of flights) {
    const date = flight.date;
    if (date !== currentDate) {
      currentDate = date;
      const offset = (Date.parse(date) - Date.parse(today)) / 86400000;
      const label = ['今日', '明日', '明後日'][offset];
      const heading = document.createElement('h3');
      if (label) heading.append(text('span', label));
      heading.append(dayFormat.format(new Date(date)));
      day = document.createElement('div');
      day.className = 'day';
      day.append(heading);
      rows.append(day);
    }
    const el = document.createElement('div');
    el.className = 'entry';
    el.append(text('strong', flight.flight));
    const row = findScore(data, date, flight.flight, now);
    if (row) {
      const link = text('a', '便の詳細 ›');
      link.setAttribute('aria-label', dayFormat.format(new Date(date)) + ' ' + flight.flight + 'の詳細');
      link.href = row.detail_url;
      const score = document.createElement('b');
      score.classList.toggle('low', row.score < 60);
      const grade = text('span', row.grade ?? '');
      grade.className = row.grade === '△' ? 'grade caution' : 'grade';
      const unit = text('span', '/ 100');
      unit.className = 'unit';
      score.append(grade, row.score.toFixed(1), unit);
      const risk = text('span', row.risk ?? '注意項目なし');
      risk.className = row.risk ? 'risk' : 'risk none';
      el.append(score);
      const models = comparisonText(row);
      if (models) el.append(text('small', models));
      const actions = document.createElement('div');
      actions.className = 'actions';
      actions.append(risk, link);
      el.append(actions);
    } else {
      const label = flight.status === 'available' ? '算出不可' : flight.status_label ?? statusLabels[flight.status];
      const status = text('span', endedToday(flight, now) ? '予測表示終了' : label ?? '算出不可');
      status.className = 'status';
      el.append(status);
    }
    day.append(el);
  }
}
watchScores(render, new URL('forecast.json', location.href));
