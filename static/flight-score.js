// Use the same source URL when this module is served by another site.
const site = 'https://toyo1621.github.io/8jo-flight-forecast-bot/';
const endpoint = site + 'api/v1/forecast.json';
const jstDate = now => new Date(now + 9 * 3600000).toISOString().slice(0, 10);
const validScore = score => Number.isFinite(score) && score >= 0 && score <= 97;

export function comparisonText(row) {
  if (row?.status !== 'available' || !row.model_scores) return '';
  return ['GFS', 'ECMWF'].map(model => {
    const value = row.model_scores[model];
    return model + ' ' + (validScore(value) ? value.toFixed(1) : '—');
  }).join('　');
}

export function endedToday(row, now = Date.now()) {
  return row?.date === jstDate(now) && (row.status === 'expired'
    || (row.status === 'available' && now >= Date.parse(row.display_until)));
}

export function fresh(data, now = Date.now()) {
  return data?.version === 1 && data.route === 'HND-HAC' && Array.isArray(data.flights)
    && Date.parse(data.updated_at) <= Date.parse(data.generated_at)
    && Date.parse(data.generated_at) <= now && now < Date.parse(data.expires_at);
}

export function findScore(data, date, flight, now = Date.now()) {
  if (!fresh(data, now) || !/^ANA189[135]$/.test(flight) ||
      !/^\d{4}-\d\d-\d\d$/.test(date) || date < jstDate(now)) return null;
  const row = data.flights.find(r => r?.date === date && r.flight === flight);
  if (row?.status !== 'available' || !validScore(row.score)
      || !(now < Date.parse(row.display_until))
      || row.detail_url !== site + 'forecast/' + date + '/#flight-' + date + '-' + flight) return null;
  return row;
}

// Discard a stale response even if the network or the publishing job stops.
export function watchScores(render, url = endpoint) {
  let data = null;
  let loading = false;
  let timer;
  function refresh() {
    clearTimeout(timer);
    const now = Date.now();
    const boundary = render(data, now);
    const next = (data?.flights ?? []).map(r => Date.parse(r?.display_until))
      .concat(Date.parse(data?.expires_at), boundary).filter(t => t > now);
    timer = setTimeout(refresh, Math.min(60000, ...next.map(t => t - now)));
  }
  async function load() {
    if (loading || document.hidden) return;
    loading = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch(url, {signal: controller.signal, credentials: 'omit', cache: 'no-cache'});
      if (!response.ok) throw new Error('Score feed unavailable');
      const value = await response.json();
      data = Array.isArray(value?.flights) && value.flights.every(r => typeof r?.date === 'string')
        ? value : null;
    } catch {
      data = null;
    } finally {
      clearTimeout(timeout);
      loading = false;
      refresh();
    }
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { refresh(); load(); } });
  window.addEventListener('pageshow', refresh);
  setInterval(load, 10 * 60 * 1000);
  load();
}

// Add markers only to scheduled HND departures. The host owns operational status.
export function mountScores() {
  const clock = new Intl.DateTimeFormat('ja-JP', {timeZone:'Asia/Tokyo', month:'numeric',
    day:'numeric', hour:'2-digit', minute:'2-digit', hourCycle:'h23'});
  watchScores((data, now) => {
    let nextDeparture = Infinity;
    for (const slot of document.querySelectorAll('[data-hac-flight]')) {
      const {hacFlight, date, departure} = slot.dataset;
      const row = findScore(data, date, hacFlight, now);
      const departureTime = Date.parse(date + 'T' + departure + ':00+09:00');
      const beforeDeparture = /^([01]\d|2[0-3]):[0-5]\d$/.test(departure)
        && now < departureTime;
      if (!row || !beforeDeparture) {
        const entry = fresh(data, now) && data.flights.find(r => r.date === date && r.flight === hacFlight);
        const ended = endedToday(entry, now);
        slot.textContent = ended ? '予測表示終了' : '';
        slot.hidden = !ended;
        continue;
      }
      nextDeparture = Math.min(nextDeparture, departureTime);
      if (slot.dataset.version === data.artifact_id && slot.firstChild?.href === row.detail_url) continue;
      slot.dataset.version = data.artifact_id;
      const link = document.createElement('a');
      link.href = row.detail_url;
      link.textContent = '運航参考スコア ' + row.score.toFixed(1) + ' / 100';
      const models = comparisonText(row);
      slot.replaceChildren(link, models ? '　' + models : '', '　予報取得 ' + clock.format(new Date(data.updated_at)));
      slot.hidden = false;
    }
    return nextDeparture;
  });
}
