import {comparisonText, endedToday, findScore, fresh, watchScores} from './flight-score.js?v=2';

const stamp = document.querySelector('#stamp');
const tabs = document.querySelector('#tabs');
const rows = document.querySelector('#rows');
const copy = document.querySelector('.copy');
const time = new Intl.DateTimeFormat('ja-JP', {
  timeZone: 'Asia/Tokyo', month:'numeric', day:'numeric', hour:'2-digit', minute:'2-digit', hourCycle:'h23',
});
const statusLabels = {cancelled: '欠航発表あり', unavailable: '算出不可', expired: '予測表示終了'};
let selected;
let lastView;
let latest;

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
  latest = data;
  const valid = fresh(data, now);
  const today = new Date(now + 9 * 3600000).toISOString().slice(0, 10);
  const dates = [...new Set((data?.flights ?? []).map(r => r.date))].filter(d => d >= today);
  const active = date => data?.flights.some(r => findScore(data, date, r.flight, now));
  if (!dates.includes(selected)) selected = dates.find(active) ?? dates[0];
  const message = Number.isFinite(Date.parse(data?.updated_at)) ? '予報取得 ' + time.format(new Date(data.updated_at)) + '（日本時間）' : '';
  stamp.textContent = valid ? message : data
    ? message + '　更新待ちのためスコアを非表示にしています。'
    : '取得できませんでした。時間をおいて再度ご確認ください。';
  const state = JSON.stringify([data?.artifact_id, today, selected, valid,
    data?.flights.map(r => now < Date.parse(r.display_until))]);
  if (state === lastView) return;
  lastView = state;
  rows.hidden = !valid;
  rows.replaceChildren();
  if (!valid) {
    tabs.replaceChildren();
    return;
  }
  if (tabs.dataset.dates !== dates.join() || !tabs.children.length) {
    tabs.dataset.dates = dates.join();
    tabs.replaceChildren(...dates.map(date => {
      const button = text('button', date.slice(5).replace('-', '/'));
      button.onclick = () => { selected = date; render(latest, Date.now()); };
      return button;
    }));
  }
  [...tabs.children].forEach((button, i) => button.setAttribute('aria-pressed', dates[i] === selected));
  for (const flight of data.flights.filter(r => r.date === selected)) {
    const el = document.createElement('div');
    el.className = 'entry';
    el.append(text('strong', flight.flight));
    const row = findScore(data, selected, flight.flight, now);
    if (row) {
      const link = text('a', '便の詳細 ›');
      link.setAttribute('aria-label', flight.flight + 'の詳細');
      link.href = row.detail_url;
      el.append(text('b', row.score.toFixed(1) + ' / 100'), text('span', row.risk ?? '注意項目なし'), link);
      const models = comparisonText(row);
      if (models) el.append(text('small', models));
    } else {
      const label = flight.status === 'available' ? '算出不可' : flight.status_label ?? statusLabels[flight.status];
      el.append(text('span', endedToday(flight, now) ? '予測表示終了' : label ?? '算出不可'));
    }
    rows.append(el);
  }
}
watchScores(render, new URL('forecast.json', location.href));
