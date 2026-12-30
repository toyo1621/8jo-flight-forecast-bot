// Offline checks for the same scoring code used in both browser previews.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const Sky = require("../web/model.js");

const first = "2026-12-31";
const midnight = Date.parse("2026-12-31T00:00:00+09:00");
const hour = 3_600_000;
const clear = { low: 0, mid: 0, high: 0, cover: 0, temp: 12, dew: 6, rain: 0, vis: 20 };
const dark = { sun: -18, moon: -1, illum: 100 };

function near(value, expected) {
  assert.ok(
    Number.isFinite(value) && Math.abs(value - expected) < 1e-8,
    "expected " + expected + ", got " + value,
  );
}

// All weather and astronomy here are synthetic. Eight JST days cover the
// morning after night seven and a seven-day view after the first sunset.
function fixture() {
  const models = {};
  for (const name of ["JMA", "GFS", "ECMWF"]) {
    models[name] = Array.from({ length: 4 }, () => {
      const site = {};
      for (let h = 0; h < 8 * 24; h++) {
        const key = new Date(midnight + (h + 9) * hour).toISOString().slice(0, 16);
        site[key] = { ...clear, vis: name === "GFS" ? 20 : null };
      }
      return site;
    });
  }
  const astro = {};
  for (let n = 0; n < 8; n++) {
    const day = new Date(midnight + (n * 24 + 9) * hour).toISOString().slice(0, 10);
    astro[day] = {
      sunset: "16:45",
      hours: Array.from({ length: 16 }, (_, i) => ({
        ...dark,
        sun: i >= 2 && i < 14 ? -18 : -6,
      })),
    };
  }
  return { raw: { models }, astro };
}

test("JST midnight and leap days do not depend on the host time zone", () => {
  assert.equal(Sky.epoch(first), midnight);
  assert.equal(Sky.key(midnight - 1), "2026-12-30T23:59");
  assert.equal(Sky.key(midnight + 24 * hour), "2027-01-01T00:00");
  assert.equal(Sky.plus("2028-03-01", -1), "2028-02-29");
});

test("a bright moon has no penalty before rising, while twilight reduces the score", () => {
  const score = (sky) => Sky.starFactor(clear, { ...dark, ...sky }, 20).score;
  near(score({}), 100);
  near(score({ moon: 0 }), 100);
  near(score({ moon: 90, illum: 0 }), 100);
  near(score({ moon: 90 }), 40);
  assert.ok(score({ moon: 10 }) > score({ moon: 75 }));
  near(score({ sun: -6 }), 0);
  near(score({ sun: -12 }), 50);
  near(score({ sun: -25 }), 100);
});

test("low clouds obscure more stars than high clouds; rain, mist and dew penalize", () => {
  const score = (change, vis = 20) => Sky.starFactor({ ...clear, ...change }, dark, vis).score;
  assert.ok(score({ low: 60 }) < score({ mid: 60 }));
  assert.ok(score({ mid: 60 }) < score({ high: 60 }));
  assert.ok(score({ high: 60 }) < score({}));
  assert.ok(score({ rain: 1 }) < score({ rain: 0 }));
  assert.ok(score({ dew: 12 }) < score({ dew: 6 }));
  assert.ok(score({}, 5) < score({}, 20));
  near(score({}, 100), 100);
  assert.equal(Sky.starFactor({ ...clear, low: null }, dark, 20), null);
  assert.equal(Sky.starFactor(clear, { ...dark, illum: NaN }, 20), null);
});

test("a night spans New Year and selects the best remaining hour, excluding twilight", () => {
  const { raw, astro } = fixture();
  for (const [island] of Object.values(raw.models)) {
    island["2027-01-01T00:00"].low = 80;
    island["2027-01-01T01:00"].low = 40;
  }
  const night = Sky.night(first, raw, astro, midnight + 24.5 * hour);
  assert.equal(night.rows.length, 12);
  assert.equal(night.rows[0].at, "18:00");
  assert.equal(night.rows.at(-1).at, "05:00");
  assert.equal(night.peak.at, "02:00");
  assert.equal(night.peak.ms, midnight + 26 * hour);
  near(night.score, 100);
  assert.equal(night.expired, false);
  assert.equal(Sky.night(first, raw, astro, midnight + 30 * hour).expired, true);
});

test("stars use the common GFS visibility and at least two valid models", () => {
  const { raw, astro } = fixture();
  const at = first + "T18:00";
  const row = () => Sky.night(first, raw, astro, midnight).rows[0];
  raw.models.JMA[0][at].low = 50;
  raw.models.ECMWF[0][at].rain = null;
  const two = row();
  assert.equal(two.values[2], null);
  near(two.score, (53 + 100) / 2);
  assert.equal(two.grade, "—");
  raw.models.JMA[0][at].high = null;
  assert.equal(row().score, null);
  for (const value of Object.values(raw.models.GFS[0])) value.vis = null;
  const missing = Sky.night(first, raw, astro, midnight);
  assert.equal(missing.score, null);
  assert.equal(missing.peak, null);
  assert.deepEqual(missing.rows[1].values, [null, null, null]);
});

test("agreement uses model spread, with inclusive limits and all three required", () => {
  for (const [gap, grade] of [
    [0, "A"],
    [10, "A"],
    [10.01, "B"],
    [20, "B"],
    [20.01, "C"],
    [30, "C"],
    [30.01, "D"],
    [45, "D"],
    [45.01, "E"],
  ]) {
    assert.equal(Sky.agreement([15 + gap, 15 + gap / 3, 15]), grade);
  }
  assert.equal(Sky.agreement([30, null, 32]), "—");
  assert.equal(Sky.agreement([30, 32, NaN]), "—");
});

test("a clear horizon favours seeing the solar disc; scattered high clouds favour colour", () => {
  const evening = (w) => Sky.sunsetFactor([w, clear, clear, clear], 20);
  const blue = evening(clear);
  const scattered = evening({ ...clear, high: 45 });
  near(blue.sun, 100);
  near(scattered.score, 100);
  assert.ok(scattered.sun < blue.sun);
  assert.ok(scattered.score > blue.score);
  assert.ok(scattered.score > evening({ ...clear, high: 100 }).score);
  assert.ok(blue.score > evening({ ...clear, rain: 1 }).score);
});

test("a cloud bank at any seaward point obstructs the sunset despite a clear island", () => {
  const sites = [clear, clear, clear, clear];
  const baseline = Sky.sunsetFactor(sites, 20);
  for (const index of [1, 2, 3]) {
    const bank = [...sites];
    bank[index] = { ...clear, low: 100 };
    const blocked = Sky.sunsetFactor(bank, 20);
    assert.ok(blocked.score < baseline.score && blocked.sun < baseline.sun);
    assert.ok(blocked.horizon < baseline.horizon);
    near(blocked.local, 1);
    bank[index] = { ...clear, mid: 100 };
    const mid = Sky.sunsetFactor(bank, 20);
    assert.ok(blocked.horizon < mid.horizon && mid.horizon < baseline.horizon);
  }
  assert.equal(Sky.sunsetFactor(sites.slice(0, 3), 20), null);
  assert.equal(Sky.sunsetFactor(sites, null), null);
});

test("sunset interpolates cloud and visibility but uses rain in the hour containing sunset", () => {
  const { raw, astro } = fixture();
  const site = raw.models.GFS[0];
  Object.assign(site[first + "T16:00"], { low: 20, vis: 10, rain: 5 });
  Object.assign(site[first + "T17:00"], { low: 60, vis: 18, rain: 0.2 });
  const dusk = Sky.evening(first, raw, astro, midnight);
  assert.equal(dusk.ms, midnight + 16.75 * hour);
  near(dusk.source[1][0].low, 50);
  near(dusk.vis, 16);
  near(dusk.source[1][0].rain, 0.2);
  near(dusk.sites[0].low, 50 / 3);
  assert.ok(dusk.values[1] < dusk.values[0]);
  near(dusk.score, dusk.values.reduce((a, b) => a + b) / 3);
});

test("missing offshore data cannot be silently scored as clear", () => {
  const { raw, astro } = fixture();
  const evening = () => Sky.evening(first, raw, astro, midnight);
  const label = first + "T17:00";
  raw.models.ECMWF[2][label].rain = null;
  const two = evening();
  assert.equal(two.values[2], null);
  assert.equal(two.suns[2], null);
  near(two.sun, 100);
  assert.equal(two.grade, "—");
  delete raw.models.JMA[1][label];
  assert.equal(evening().score, null);
  assert.equal(evening().sun, null);
  raw.models.GFS[0][label].vis = null;
  assert.deepEqual(evening().values, [null, null, null]);
});

test("both seven-day views cross New Year; sunset advances only after its +25 min window", () => {
  const { raw, astro } = fixture();
  const end = midnight + (17 * 60 + 10) * 60000;
  const stars = Sky.week("star", raw, astro, end + 1);
  const before = Sky.week("sunset", raw, astro, end);
  const after = Sky.week("sunset", raw, astro, end + 1);
  for (const week of [stars, before, after]) {
    assert.equal(week.length, 7);
    assert.equal(new Set(week.map((d) => d.day)).size, 7);
    assert.ok(week.every((d) => d.grade === "A" && d.score > 0 && d.score <= 100));
  }
  assert.equal(stars[0].day, first);
  assert.equal(stars.at(-1).rows.at(-1).ms, Date.parse("2027-01-07T05:00:00+09:00"));
  assert.equal(before[0].day, first);
  assert.equal(before.at(-1).day, "2027-01-06");
  assert.equal(after[0].day, "2027-01-01");
  assert.equal(after.at(-1).day, "2027-01-07");
});

test("exact sunset hour uses that row even when the following hour is missing", () => {
  const { raw, astro } = fixture();
  astro[first].sunset = "17:00";
  for (const sites of Object.values(raw.models)) {
    for (const site of sites) delete site[first + "T18:00"];
  }
  const result = Sky.evening(first, raw, astro, midnight);
  near(result.sun, 100);
  near(result.weather.rain, 0);
});
