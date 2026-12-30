// Indicative scores. These heuristic factors are not fitted probabilities.
const Sky = (() => {
  const models = ["JMA", "GFS", "ECMWF"];
  const hour = 3600000,
    jst = 9 * hour;
  const date = (ms) => new Date(ms + jst).toISOString().slice(0, 10);
  const epoch = (day) => Date.parse(day + "T00:00:00+09:00");
  const plus = (day, n) => date(epoch(day) + 24 * n * hour);
  const time = (ms) => new Date(ms + jst).toISOString().slice(11, 16);
  const key = (ms) => date(ms) + "T" + time(ms);
  const clamp = (x) => Math.min(1, Math.max(0, x));
  const round = (x) => Math.round(x * 10) / 10;
  function mean(list, min = 1) {
    const v = list.filter(Number.isFinite);
    return v.length >= min ? v.reduce((a, b) => a + b, 0) / v.length : null;
  }
  function avgFields(list) {
    const rows = list.filter(Boolean);
    return Object.fromEntries(
      Object.keys(rows[0] || {}).map((k) => [k, mean(rows.map((r) => r[k]))]),
    );
  }
  function agreement(values) {
    const a = values.filter(Number.isFinite);
    if (a.length < 3) return "—";
    const gap = Math.max(...a) - Math.min(...a);
    return gap <= 10 ? "A" : gap <= 20 ? "B" : gap <= 30 ? "C" : gap <= 45 ? "D" : "E";
  }
  function starFactor(w, sky, vis) {
    if (
      !w ||
      ![w.low, w.mid, w.high, w.rain, w.dew, w.temp, vis, sky.moon, sky.sun, sky.illum].every(
        Number.isFinite,
      )
    )
      return null;
    const cloud =
      (1 - (0.94 * w.low) / 100) * (1 - (0.79 * w.mid) / 100) * (1 - (0.42 * w.high) / 100);
    const moon =
      1 -
      0.6 *
        (sky.illum / 100) ** 1.35 *
        Math.sqrt(Math.max(0, Math.sin((sky.moon * Math.PI) / 180)));
    const air =
      (0.38 + 0.62 * clamp(vis / 20)) *
      (0.82 + 0.18 * clamp((w.temp - w.dew) / 3)) *
      Math.exp(-0.85 * w.rain);
    const dark = clamp((-sky.sun - 6) / 12);
    return { score: 100 * cloud * moon * air * dark, cloud, moon, air, dark };
  }
  function night(day, raw, astro, now) {
    const a = astro[day],
      rows = [];
    for (let h = 16; h <= 31; h++) {
      const sky = a.hours[h - 16],
        ms = epoch(day) + h * hour,
        stamp = key(ms);
      if (sky.sun >= -6) continue;
      const vis = raw.models.GFS[0][stamp]?.vis;
      const source = models.map((k) => raw.models[k][0][stamp]);
      const predictions = source.map((w) => starFactor(w, sky, vis));
      const values = predictions.map((x) => x?.score ?? null);
      rows.push({
        ms,
        at: time(ms),
        sky,
        vis,
        source,
        values,
        grade: agreement(values),
        weather: avgFields(source),
        f: avgFields(predictions),
        score: mean(values, 2),
      });
    }
    const valid = rows.filter((r) => r.score != null);
    const future = valid.filter((r) => r.ms + hour > now);
    const peak = (future.length ? future : valid).reduce(
      (a, r) => (!a || r.score > a.score ? r : a),
      null,
    );
    return {
      day,
      a,
      rows,
      peak,
      score: peak?.score ?? null,
      grade: peak?.grade || "—",
      expired: !future.length,
    };
  }
  function between(a, b, f) {
    if (!a || !b) return null;
    return Object.fromEntries(
      Object.keys(a).map((k) => [
        k,
        k === "rain"
          ? b[k]
          : Number.isFinite(a[k]) && Number.isFinite(b[k])
            ? a[k] * (1 - f) + b[k] * f
            : null,
      ]),
    );
  }
  function at(site, ms) {
    const lo = Math.floor(ms / hour) * hour;
    if (lo === ms) return site[key(lo)] ?? null;
    return between(site[key(lo)], site[key(lo + hour)], (ms - lo) / hour);
  }
  function sunsetFactor(sites, vis) {
    if (
      !Number.isFinite(vis) ||
      sites.length !== 4 ||
      sites.some((w) => !w || ![w.low, w.mid, w.high, w.rain].every(Number.isFinite))
    )
      return null;
    const w = sites[0];
    const blocks = sites.slice(1).map((s) => 1 - (1 - s.low / 100) * (1 - (0.55 * s.mid) / 100));
    const horizon = clamp(1 - (0.55 * Math.max(...blocks) + 0.45 * mean(blocks)));
    const local = 1 - w.low / 100;
    const air = 0.48 + 0.52 * clamp(vis / 20);
    const rain = Math.exp(-0.46 * w.rain - 0.24 * mean(sites.slice(1).map((s) => s.rain)));
    const screen = 1 - (1 - w.mid / 100) * (1 - w.high / 100);
    // Thin scattered cloud is a promising screen, not a guarantee of red light.
    const canvas = 0.45 + 0.55 * Math.exp(-(((screen - 0.45) / 0.32) ** 2));
    const sun =
      100 *
      horizon ** 0.85 *
      (0.46 + 0.54 * local) *
      (1 - (0.36 * w.mid) / 100) *
      (1 - (0.12 * w.high) / 100) *
      air *
      rain;
    const color = 100 * (0.2 + 0.8 * horizon ** 0.8) * (0.26 + 0.74 * local) * canvas * air * rain;
    return { score: color, sun, horizon, local, canvas, air, rain };
  }
  function evening(day, raw, astro, now) {
    const a = astro[day],
      ms = Date.parse(day + "T" + a.sunset + ":00+09:00");
    const source = models.map((k) => raw.models[k].map((site) => at(site, ms)));
    const vis = source[1][0]?.vis;
    const pred = source.map((ss) => sunsetFactor(ss, vis));
    const values = pred.map((p) => p?.score ?? null),
      suns = pred.map((p) => p?.sun ?? null);
    const sites = [0, 1, 2, 3].map((i) => avgFields(source.map((ss) => ss[i])));
    return {
      day,
      a,
      ms,
      source,
      sites,
      vis,
      weather: sites[0],
      values,
      suns,
      f: avgFields(pred),
      score: mean(values, 2),
      sun: mean(suns, 2),
      grade: agreement(values),
      expired: now > ms + 25 * 60000,
    };
  }
  function week(kind, raw, astro, now) {
    const start = Object.keys(raw.models.JMA[0])[0].slice(0, 10);
    let shift = 0;
    if (
      kind === "sunset" &&
      now > Date.parse(start + "T" + astro[start].sunset + ":00+09:00") + 25 * 60000
    )
      shift = 1;
    return Array.from({ length: 7 }, (_, i) =>
      (kind === "star" ? night : evening)(plus(start, shift + i), raw, astro, now),
    );
  }
  return {
    models,
    hour,
    jst,
    date,
    epoch,
    plus,
    time,
    key,
    round,
    mean,
    agreement,
    night,
    evening,
    week,
    starFactor,
    sunsetFactor,
  };
})();
if (typeof module !== "undefined") module.exports = Sky;
