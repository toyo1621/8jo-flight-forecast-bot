(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const icons = {
    stars:
      '<path d="M9 5Q9.7 13 17 13Q9.7 13.5 9 21Q8.2 13.5 1.5 13Q8.4 12.4 9 5Z"/><path d="M18 1v8m-4-4h8m-3 12v5m-2.5-2.5h5"/>',
    sunset: '<path d="M2 16h20M5 20h14M7 16a5 5 0 0 1 10 0M12 8V2m-3 3 3 3 3-3M3 8l2 2m16-2-2 2"/>',
    left: '<path d="m14 6-6 6 6 6"/>',
    right: '<path d="m9 6 6 6-6 6"/>',
    down: '<path d="m6 9 6 6 6-6"/>',
    close: '<path d="m6 6 12 12M6 18 18 6"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
    refresh: '<path d="M20 10a8.3 8.3 0 1 0-.4 5M20 4v6h-6"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10v.4"/>',
    moon: '<path d="M20.9 14.2A9 9 0 0 1 9.7 3a9.1 9.1 0 1 0 11.2 11.2Z"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2"/>',
    sunrise:
      '<path d="M2 16h20M5 20h14M7 16a5 5 0 0 1 10 0M12 8V2m-3 3 3-3 3 3M3 8l2 2m16-2-2 2"/>',
    compass: '<circle cx="12" cy="12" r="9.5"/><path d="m16 8-3 5-5 3 3-5Z"/>',
    calendar:
      '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 10h18M8 15h2m4 0h2"/>',
    waves: '<path d="M2 7q2-3 5 0t5 0t5 0t5 0M2 12q2-3 5 0t5 0t5 0t5 0M2 17q2-3 5 0t5 0t5 0t5 0"/>',
    cloud: '<path d="M6 19a4 4 0 1 1 0-8 6 6 0 0 1 11.8-1.4A4.8 4.8 0 0 1 18 19Z"/>',
    chart: '<path d="M3 3v17h18M8 16v-5m5 5V4m5 12V8"/>',
    location:
      '<path d="M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0Z"/><circle cx="12" cy="10" r="2.5"/>',
  };
  const ic = (k) =>
    `<svg viewBox="0 0 24 24" aria-hidden="true" class="ico" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${icons[k]}</svg>`;
  const seed = JSON.parse($("#seed").textContent);
  const astro = seed.astro;
  for (const a of Object.values(astro))
    a.hours = a.hours.map(([sun, moon, illum]) => ({ sun, moon, illum }));
  const mode = document.body.dataset.mode,
    star = mode === "star";
  document.querySelectorAll("[data-icon]").forEach((el) => (el.outerHTML = ic(el.dataset.icon)));
  $("[data-nav=" + mode + "]").setAttribute("aria-current", "page");
  if (/^8jo-(star|sunset)\.[a-z0-9-]+\.workers\.dev$/.test(location.hostname)) {
    for (const a of document.querySelectorAll("a[data-nav],a.identity")) {
      a.href =
        "https://8jo-" +
        (a.dataset.nav || "star") +
        "." +
        location.hostname.split(".").slice(1).join(".") +
        "/";
    }
  }
  const storeKey = "8jo-sky-forecast-v2";
  const { hour, date, epoch, time, plus } = Sky;
  const num = (n, d = 0) => (Number.isFinite(n) ? n.toFixed(d) : "—");
  const score = (n) => num(n, 1),
    pct = (n) => num(n) + "%";
  const md = (s) => Number(s.slice(5, 7)) + "/" + s.slice(8, 10);
  const jp = (s) => md(s) + "（" + "日月火水木金土"[new Date(s + "T12:00:00Z").getUTCDay()] + "）";
  const nextAt = (s, cut = 12) => (!s ? "—" : (parseInt(s) < cut ? "翌" : "") + s);
  const tone = (n) => (n == null ? "muted" : n >= 60 ? "good" : "fair");
  const rating = (n) =>
    n == null
      ? "データ不足"
      : n >= 85
        ? "とても良い"
        : n >= 70
          ? "良い"
          : n >= 55
            ? "まずまず"
            : n >= 35
              ? "やや厳しい"
              : "厳しい";
  const title = star ? "星空" : "夕焼け";
  let raw = seed.raw,
    az = seed.az,
    start = seed.start,
    days = [],
    idx = 0,
    hidx = 0,
    metric = 0,
    loading = false,
    warning = "",
    lastAttempt = 0;
  function cacheRead() {
    try {
      const c = JSON.parse(localStorage.getItem(storeKey));
      if (
        c &&
        c.raw?.retrieved &&
        (!raw || new Date(c.raw.retrieved) > new Date(raw.retrieved)) &&
        astro[c.start] &&
        astro[plus(c.start, 7)] &&
        Number.isFinite(c.az) &&
        Sky.models.every((m) => c.raw.models[m].length === 4)
      ) {
        ({ raw, start, az } = c);
      }
    } catch {}
  }
  function nowStart() {
    const now = Date.now(),
      today = date(now),
      prior = plus(today, -1);
    if (astro[prior] && time(now) < astro[prior].dawn) return prior;
    return today;
  }
  const stale = () =>
    !raw || Date.now() - Date.parse(raw.retrieved) > 2 * hour || start !== nowStart();
  function discardExpired() {
    if (!raw) return;
    const age = Date.now() - Date.parse(raw.retrieved);
    if (!Number.isFinite(age) || age > 12 * hour || age < -5 * 60000 || start !== nowStart()) {
      raw = null;
      days = [];
      lastAttempt = 0;
    }
  }
  function status() {
    const ts = Date.parse(raw?.retrieved);
    $("#stamp").textContent = loading
      ? "取得中…"
      : raw
        ? md(date(ts)) + " " + time(ts) + " 取得"
        : "再取得";
    $("#refresh").disabled = loading;
    if (!raw) {
      $("#notice").hidden = true;
      $("#main").innerHTML =
        '<section class="hero"><div class="wrap scene"><h1>八丈島の' +
        title +
        'スコア</h1><p class="when" role="status">' +
        (loading ? "気象予報を取得しています…" : warning) +
        "</p>" +
        (loading ? "" : '<button class="textbutton" data-retry>もう一度取得する</button>') +
        "</div></section>";
      return;
    }
    $("#notice").hidden = !warning && !stale();
    $("#notice").textContent =
      warning || (stale() ? "保存した予報を表示中です。新しいデータを確認しています。" : "");
  }
  async function refresh(force = false) {
    if (loading) return;
    discardExpired();
    const first = nowStart();
    if (!force && Date.now() - lastAttempt < 5 * 60000) return;
    if (!force && raw && Date.now() - Date.parse(raw.retrieved) < 30 * 60000 && start === first)
      return;
    lastAttempt = Date.now();
    loading = true;
    warning = "";
    status();
    try {
      if (!astro[plus(first, 7)] || !astro[first]) throw Error("almanac");
      const angle = Math.round(astro[plus(first, 3)].sunsetAz);
      let fresh = await loadSky(first, angle);
      const keep = idx > 0 ? days[idx]?.day : null;
      ({ raw, start, az } = { raw: fresh, start: first, az: angle });
      try {
        localStorage.setItem(storeKey, JSON.stringify({ raw, start, az }));
      } catch {}
      draw(keep);
    } catch (e) {
      warning =
        (e.message === "almanac" ? "天文データの更新待ちです。" : "予報を取得できませんでした。") +
        (raw ? "保存した予報を表示しています。" : "");
    } finally {
      loading = false;
      status();
    }
  }
  function headline(d) {
    const current = date(Date.now());
    const isToday = d.day === current,
      next = d.day === plus(current, 1);
    if (d.expired || stale()) return jp(d.day);
    return isToday
      ? star
        ? "今夜"
        : "今日"
      : next
        ? "明日"
        : star && d.day === plus(current, -1)
          ? "今夜"
          : jp(d.day);
  }
  function span(d) {
    if (star) {
      const r = d.peak;
      if (!r) return "見通しを計算できません";
      const best = d.rows.filter(
        (x) =>
          Number.isFinite(x.score) &&
          x.score >= r.score - 6 &&
          Math.abs(x.ms - r.ms) <= hour &&
          x.ms + hour > Date.now(),
      );
      return best.length > 1
        ? nextAt(best[0].at) + "〜" + nextAt(best.at(-1).at)
        : nextAt(r.at) + "ごろ";
    }
    return time(d.ms - 15 * 60000) + "〜" + time(d.ms + 25 * 60000);
  }
  function diagnosis(d) {
    if (!Number.isFinite(d.score)) return "予報データが不足しています。";
    if (star) {
      const p = d.peak,
        w = p.weather;
      if (d.score < 42) {
        if (w.rain >= 0.5) return "雨雲が広がり、星を探すのは難しそうです。";
        if (p.f.moon < 0.79 && p.f.cloud > 0.55) return "月明かりで、暗い星は見つけにくい夜です。";
        return "雲が広がる予報です。晴れ間が出たら空を見上げてみてください。";
      }
      if (p.score > 74 && p.sky.moon <= 0)
        return "月明かりのない時間に、広い星空を期待できそうです。";
      if (w.high > 50 && w.low < 40) return "上空に薄雲の可能性。明るい星から探してみましょう。";
      if (p.f.moon < 0.9) return "月と反対側の空に、明るい星を探してみましょう。";
      return "雲の切れ間から、星を楽しめそうです。";
    }
    if (d.weather.rain > 0.3) return "日没前後は雨の予報。空が広く染まるのは難しそうです。";
    if (d.f.horizon < 0.39) return "日没方向の沖に雲が多く、光が届きにくい予報です。";
    if (d.sun > d.score + 10) return "雲が少なめ。空の染まりより、沈む夕日に期待できそうです。";
    if (d.score >= 62) return "沖の晴れ間から差す光が、上空の雲を染めそうです。";
    return "日没後も、雲の切れ間に色が残るか注目です。";
  }
  function hero(d) {
    const label = headline(d),
      a = d.a;
    const keyval = (ico, k, v) =>
      `<div class="stat">${ic(ico)}<div><dt>${k}</dt><dd>${v}</dd></div></div>`;
    return `<section class="hero"><div class="wrap scene">
   <div class="datebar"><button data-move="-1" aria-label="前の日" ${idx === 0 ? "disabled" : ""}>${ic("left")}</button>
   <span>${jp(d.day)}</span><button data-move="1" aria-label="次の日" ${idx === 6 ? "disabled" : ""}>${ic("right")}</button>
   <a href="#weekly">7日間${ic("down")}</a></div>
   <h1>${label.startsWith(jp(d.day)) ? "" : label + "の"}${title}スコア<button class="how" data-guide="score" aria-label="スコアについて">${ic("info")}</button></h1>
   <div class="number"><b>${score(d.score)}</b><small>/ 100</small><span>${rating(d.score)}</span></div>
   <p class="when">${ic("clock")}${star ? (d.score >= 55 ? "ねらい目" : "比較的良い時間") : "観察時間の目安"} <strong>${span(d)}</strong></p>
   <p class="outlook">${diagnosis(d)}</p>
   <div class="place">${ic("location")}東京都 八丈島</div>
   </div></section>
   <div class="strip"><dl class="wrap stats">${
     star
       ? keyval("moon", "月齢（21時）", num(a.age, 1)) +
         keyval("sunrise", "月の出", nextAt(a.rise)) +
         keyval("stars", "空が暗くなる時刻", a.dusk) +
         keyval("sunrise", "薄明の始まり", "翌" + a.dawn)
       : keyval("sunset", "日没", a.sunset) +
         keyval("compass", "日没方位", num(a.sunsetAz) + "° " + bearing(a.sunsetAz)) +
         keyval("sun", "夕日スコア", score(d.sun) + " <small>/ 100</small>") +
         keyval("cloud", "島の上空の雲量", pct(d.weather.cover))
   }</dl></div>`;
  }
  function bearing(deg) {
    return [
      "北",
      "北北東",
      "北東",
      "東北東",
      "東",
      "東南東",
      "南東",
      "南南東",
      "南",
      "南南西",
      "南西",
      "西南西",
      "西",
      "西北西",
      "北西",
      "北北西",
    ][Math.round(deg / 22.5) % 16];
  }
  function segment(labels) {
    return `<div class="seg">${labels.map((s, i) => `<button data-metric="${i}" aria-pressed="${i === metric}">${s}</button>`).join("")}</div>`;
  }
  function chart(d) {
    const r = d.rows[hidx],
      series = d.rows;
    const data = series.map((x) =>
      metric === 0 ? x.score : metric === 1 ? x.weather.cover : Math.max(0, x.sky.moon),
    );
    const unit = metric === 0 ? "点" : metric === 1 ? "%" : "°",
      max = metric === 2 ? 90 : 100;
    return `<div class="ct"><div class="paneltop"><h2>${ic("chart")}時間別の予報</h2>${segment(["スコア", "雲量", "月高度"])}</div>
 <div class="graph" style="--cols:${series.length}">${series
   .map((p, i) => {
     const x = data[i],
       past = p.ms + hour <= Date.now(),
       c = i === hidx ? " sel" : "";
     const below = metric === 2 && p.sky.moon < 0;
     return `<button class="column${c}${past ? " past" : ""}" data-hour="${i}" aria-pressed="${i === hidx}" aria-label="${nextAt(p.at)} ${below ? "月は地平線下" : num(x) + unit}" style="--h:${num(x == null ? 0 : (x / max) * 100, 2)}%">
   <span class="bar"><span>${below ? "–" : num(x)}</span></span>
   <small>${Number(p.at.slice(0, 2))}時</small></button>`;
   })
   .join("")}</div>
 <div class="read"><div class="read-title"><b>${nextAt(r.at)}</b><strong>${score(r.score)}<small> 点</small></strong><button class="textbutton" data-guide="factors">根拠を見る${ic("right")}</button></div>
 <div class="measure">${measure("雲量", pct(r.weather.cover))}${measure("月高度", r.sky.moon < 0 ? "地平線下" : num(r.sky.moon) + "°")}${measure("視程", num(r.vis, 1) + " km")}${measure("降水量", num(r.weather.rain, 1) + " mm")}</div></div></div>`;
  }
  function measure(k, v) {
    return `<div><span>${k}</span><b>${v}</b></div>`;
  }
  function offshore(d) {
    const labels = ["八丈島", "20km沖", "50km沖", "100km沖"];
    const sites = metric ? d.source[metric - 1] : d.sites;
    return `<div class="paneltop"><h2>${ic("cloud")}日没方向の雲量</h2>${segment(["平均", "JMA", "GFS", "ECMWF"])}</div>
 <p class="direction">${ic("compass")}${bearing(az)}（${az}°）の沖合を比較 <small>単位　%</small></p>
 <table class="heat"><thead><tr><th>高さ</th>${labels.map((l) => "<th>" + l + "</th>").join("")}</tr></thead><tbody>
 ${["high", "mid", "low"].map((k, i) => `<tr><th>${["高層", "中層", "低層"][i]}雲</th>${sites.map((w) => `<td style="--o:${Number.isFinite(w?.[k]) ? 0.06 + (0.45 * w[k]) / 100 : 0}">${num(w?.[k])}</td>`).join("")}</tr>`).join("")}</tbody></table>
 <div class="heatfoot"><span>少ない <i></i> 多い</span><button class="textbutton" data-guide="factors">根拠を見る${ic("right")}</button></div>`;
  }
  function grade(g) {
    return `<b class="grade ${g === "D" || g === "E" ? "spread" : ""}">${g}</b>`;
  }
  function comparison(r) {
    return `<div class="paneltop"><h2>${ic("waves")}モデル別スコア</h2><span class="meta">${star ? nextAt(r.at) : "日没時"}</span></div>
 <div class="m-list">${Sky.models.map((m, i) => `<div class="model"><span class="flag f${i}" aria-hidden="true"></span><b>${m}</b><div class="track"><i style="width:${num(r.values[i] || 0, 1)}%"></i></div><strong>${score(r.values[i])}</strong></div>`).join("")}</div>
 <button class="trust" data-guide="trust">天候信頼度 ${ic("info")} ${grade(r.grade)}<span>${{ A: "差が小さい", B: "おおむね一致", C: "やや差あり", D: "差が大きい", E: "差が非常に大きい" }[r.grade] || "比較データ不足"}</span></button>`;
  }
  function grid(d) {
    return `<div class="split"><article class="panel chart">${star ? chart(d) : offshore(d)}</article><article class="panel compare">${comparison(star ? d.rows[hidx] : d)}</article></div>`;
  }
  function week() {
    return `<section id="weekly" class="weekly"><div class="paneltop"><h2>${ic("calendar")}7日間の早見表</h2><span class="meta">${star ? "各夜の最高スコア" : "日没前後の予報"}</span></div>
 <div class="tablebox"><table class="week"><thead><tr><th>日付</th><th>${title}</th><th>${star ? "ねらい目" : "日没"}</th><th class="wide">${star ? "月齢" : "夕日"}</th><th class="wide">${star ? "月の出" : "方位"}</th><th>信頼度</th><th></th></tr></thead><tbody>
 ${days.map((d, i) => `<tr data-day="${i}" class="${idx === i ? "current" : ""}"><td><button aria-label="${jp(d.day)}の予報を見る">${jp(d.day)}</button></td><td><strong class="${tone(d.score)}">${score(d.score)}</strong></td><td>${star ? (d.peak ? nextAt(d.peak.at) : "—") : d.a.sunset}</td><td class="wide">${star ? num(d.a.age, 1) : score(d.sun)}</td><td class="wide">${star ? nextAt(d.a.rise) : num(d.a.sunsetAz) + "°"}</td><td>${grade(d.grade)}</td><td>${ic("right")}</td></tr>`).join("")}
 </tbody></table></div><p class="note">日付を選ぶと詳しい予報が開きます。${star ? "深夜から明け方は前日から続く一晩として表示します。" : ""}先の日ほど予報が変わりやすくなります。</p></section>`;
  }

  function factorList(d) {
    const r = star ? d.rows[hidx] : d,
      w = r.weather;
    const factors = star
      ? [
          ["雲の影響", r.f.cloud],
          ["月明かり", r.f.moon],
          ["視程・雨・露点差", r.f.air],
          ["空の暗さ", r.f.dark],
        ]
      : [
          ["沖の晴れ間", r.f.horizon],
          ["島の低い雲の少なさ", r.f.local],
          ["中・高層雲の量の適度さ", r.f.canvas],
          ["視程", r.f.air],
          ["雨の少なさ", r.f.rain],
        ];
    const names = star ? ["低い雲", "中層雲", "高い雲"] : ["夕日", "夕焼け", "沖の低層雲"];
    const col = star
      ? r.source.map((p) => ["low", "mid", "high"].map((k) => pct(p?.[k])))
      : r.source.map((s, i) => [
          score(r.suns[i]),
          score(r.values[i]),
          pct(Sky.mean(s.slice(1).map((x) => x?.low))),
        ]);
    return `<h3>${jp(d.day)} ${star ? nextAt(r.at) : d.a.sunset} の予報</h3>
 <p>${star ? "暗さ・月・雲・空気の透明度を各モデルで計算します。" : "島から日没方向へ20・50・100km離れた海上の雲と、島の上空の雲を比較します。"}下の数値は各条件の評価をモデル間で平均した目安です。</p>
 ${factors.map(([k, n]) => `<div class="factor"><span>${k}</span><div class="track"><i style="width:${num(100 * n) || 0}%"></i></div><b>${num(n * 100)}</b></div>`).join("")}
 <h3>予報モデルの比較</h3>
 <table class="mini"><thead><tr><th></th>${names.map((s) => "<th>" + s + "</th>").join("")}</tr></thead><tbody>
 ${col.map((fields, i) => `<tr><th>${Sky.models[i]}</th>${fields.map((s) => "<td>" + s + "</td>").join("")}</tr>`).join("")}
 </tbody></table><p>島付近の視程 ${num(r.vis, 1)} km（GFS共通）・湿度 ${pct(w.rh)}・風速 ${num(w.wind, 1)} m/s・降水量 ${num(w.rain, 1)} mm</p>
 ${star ? `<p>月の輝面率 ${pct(r.sky.illum)} ・月高度 ${num(r.sky.moon)}° ・太陽高度 ${num(r.sky.sun)}°</p>` : ""}
 <button class="textbutton" data-guide="score">計算の仕組み${ic("right")}</button>`;
  }
  function how() {
    return star
      ? `<p>八丈島で肉眼でどれだけ星を見つけやすいか、1時間ごとに見積もります。各夜の代表値は、観察時間帯で一番高いスコアです。今夜は経過した時間を除きます。</p>
 <h3>100点から4つの条件で調整</h3><p>雲の高さに応じて、低層・中層・高層の順に強く減点します。空気の透明度は、視程・降水量・気温と露点の差から見積もります。</p>
 <h3>半月でも、暗い空を探せます</h3><p>月が地平線の下にある間は月明かりによる減点はありません。月が明るく高いほど暗い星が見えにくくなります。太陽高度が−6°から−18°に下がるにつれ、空が暗くなる効果を加えます。</p>
 <p>月の出は正午から翌日正午までの時刻です。雲量は3モデルの全雲量の平均です。月高度の「–」は地平線より下を表します。</p>`
      : `<h3>空の染まりと夕日の見え方</h3><p>夕焼けスコアは、夕日が中層・高層の雲を照らして空が広く染まる条件を評価します。雲がほどよく広がり、太陽の方向に光の通り道があると高くなります。</p><p>夕日スコアは、沈む太陽そのものの見えやすさを表します。雲の少ない日は、こちらの点数が高くなりやすいです。</p>
 <h3>島から100km先までの雲</h3><p>日没方向の20・50・100km沖の低層雲と中層雲、島の雲量、視程と雨を使います。日没時刻の前後の毎時予報を補間し、雨は日没を含む1時間の予報を使います。観察時間は日没15分前から25分後の目安です。</p><p>沖合の計算は週間の中央付近の方位（${az}°）で代表しています。雲の厚さや地形によって実際の景色は変わります。</p>`;
  }
  const guide =
    () => `<p>同じ時間に気象庁（JMA）、米国（GFS）、欧州（ECMWF）が予想した気象データから、それぞれスコアを計算します。モデル間の最大差が小さいほど高い評価です。</p>
 <table class="mini"><tbody>${["10点以内", "10点超〜20点", "20点超〜30点", "30点超〜45点", "45点超"].map((s, i) => `<tr><td>${grade("ABCDE"[i])}</td><td>${s}</td></tr>`).join("")}</tbody></table>
 <p>スコアは利用できる2モデル以上の平均です。3モデルがそろわない場合、信頼度は「—」です。どのモデルも視程にはGFSの予報を使います。</p><p>一致しても晴れるとは限りません。予報の変化と実際の空もご確認ください。</p>`;
  function openDialog(k) {
    const d = days[idx];
    $("#dialogTitle").textContent = {
      trust: "天候信頼度",
      factors: "スコアの根拠",
      score: title + "スコアの仕組み",
    }[k];
    $("#explain").innerHTML = k === "trust" ? guide() : k === "score" ? how() : factorList(d);
    if (!$("#dialog").open) $("#dialog").showModal();
    $("#dialog").scrollTop = 0;
  }
  function draw(keep) {
    if (!raw) return;
    days = Sky.week(mode, raw, astro, Date.now());
    idx = keep
      ? Math.max(
          0,
          days.findIndex((d) => d.day === keep),
        )
      : 0;
    const d = days[idx];
    hidx = star ? Math.max(0, d.rows.indexOf(d.peak)) : 0;
    $("#main").innerHTML =
      hero(d) +
      `<div class="wrap content"><section id="detail">${grid(d)}</section>
 ${week()}<section class="faq">
 <details><summary>${title}スコアの仕組み${ic("down")}</summary>${how()}</details>
 <details><summary>天候信頼度について${ic("down")}</summary>${guide()}</details>
 <p>過去の観察実績による検証前の参考指標です。見える確率を表すものではありません。八丈島空港付近を代表地点とし、山や建物、街灯の影響は含みません。</p>
 <p>観察は安全な場所で行い、${star ? "暗い海岸や崖には近づかないでください。" : "太陽は直接見つめないでください。"}</p>
 </section></div>`;
    status();
  }
  function move(i, button) {
    if (i < 0 || i >= days.length) return;
    draw(days[i].day);
    if (button) $(button)?.focus({ preventScroll: true });
    if (!button) window.scrollTo({ top: 0, behavior: "instant" });
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("button,[data-day]");
    if (e.target.closest("[data-day]")) return move(+e.target.closest("[data-day]").dataset.day);
    if (!b) return;
    const p = b.dataset;
    if (b.id === "refresh" || "retry" in p) return refresh(true);
    if (b.id === "close") return $("#dialog").close();
    if ("guide" in p) return openDialog(p.guide);
    if ("move" in p) return move(idx + Number(p.move), `[data-move="${p.move}"]`);
    if ("hour" in p || "metric" in p) {
      let focus;
      if ("hour" in p) {
        hidx = +p.hour;
        focus = '[data-hour="' + hidx + '"]';
      }
      if ("metric" in p) {
        metric = +p.metric;
        focus = '[data-metric="' + metric + '"]';
      }
      $("#detail").innerHTML = grid(days[idx]);
      $(focus)?.focus({ preventScroll: true });
    }
  });
  $("#dialog").addEventListener("click", (e) => {
    if (e.target !== $("#dialog")) return;
    const b = e.target.getBoundingClientRect();
    if (e.clientX < b.left || e.clientX > b.right || e.clientY < b.top || e.clientY > b.bottom)
      e.target.close();
  });
  cacheRead();
  discardExpired();
  draw();
  refresh();
  function check() {
    if (document.hidden || loading || $("#dialog").open) return;
    discardExpired();
    if (raw && days.length && Sky.week(mode, raw, astro, Date.now())[0].day !== days[0].day) draw();
    if (raw && star && days[0]?.peak?.ms + hour <= Date.now() && !days[0].expired)
      draw(days[idx].day);
    refresh();
  }
  document.addEventListener("visibilitychange", check);
  setInterval(check, 60000);
})();
