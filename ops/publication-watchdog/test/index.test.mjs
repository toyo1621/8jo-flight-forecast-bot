import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { checkPublication, publicationDue, publicationSlot } from "../src/index.mjs";

const MINUTE = 60000;
const env = { GITHUB_ACTIONS_TOKEN: "test" };
const at = time => new Date("2026-12-16T" + time + ":00+09:00");
const now = at("11:15");
const feed = (updated, generated = updated) => ({
  version: 1, route: "HND-HAC", updated_at: updated.toISOString(),
  generated_at: generated.toISOString(), expires_at: new Date(+updated + 150 * MINUTE).toISOString(),
});
const run = (time, extra) => ({
  head_branch: "main", status: "completed", event: "workflow_dispatch",
  created_at: at(time).toISOString(), ...extra,
});

function fake({ data = feed(at("10:31")), runs = [], dispatchStatus = 204,
                feedStatus = 200, runsStatus = 200 } = {}) {
  const calls = [];
  const fetcher = async (url, options) => {
    calls.push({ url, options });
    if (new URL(url).hostname === "toyo1621.github.io") {
      assert.equal(options.headers.Authorization, undefined);
      assert.equal(options.cache, "no-store");
      return Response.json(data, { status: feedStatus });
    }
    assert.equal(new URL(url).hostname, "api.github.com");
    assert.equal(options.headers.Authorization, "Bearer test");
    if (url.includes("/runs?")) return Response.json({ workflow_runs: runs }, { status: runsStatus });
    assert.ok(url.endsWith("/pages.yml/dispatches"));
    return dispatchStatus === 200 ? Response.json({ workflow_run_id: 987 })
      : new Response(null, { status: dispatchStatus });
  };
  return { calls, fetcher };
}

test("one cron polls every five minutes and a healthy day has exactly 40 regular slots", async () => {
  const config = JSON.parse(readFileSync(new URL("../wrangler.jsonc", import.meta.url)));
  assert.deepEqual(config.triggers.crons, ["*/5 * * * *"]);
  let data = feed(new Date(at("00:00") - 30 * MINUTE));
  const dispatched = [];
  for (let minute = 0; minute < 1440; minute += 5) {
    const tick = new Date(+at("00:00") + minute * MINUTE);
    const { fetcher } = fake({ data });
    const result = await checkPublication(env, { now: tick, fetcher });
    if (result.status === "dispatched") {
      dispatched.push(minute);
      data = feed(new Date(+tick + MINUTE), new Date(+tick + 2 * MINUTE));
    } else assert.equal(result.status, "fresh");
  }
  const regular = Array.from({ length: 24 }, (_, h) =>
    h >= 6 && h < 22 ? [h * 60, h * 60 + 30] : [h * 60]).flat();
  assert.deepEqual(dispatched, regular);
});

test("former pre-post windows only recover missing regular forecasts", async () => {
  for (const [slot, time] of [
    ["06:00", "06:10"], ["11:00", "11:15"], ["14:30", "14:40"], ["21:30", "21:45"],
  ]) {
    const start = at(slot);
    for (const offset of [0, 5, 10]) {
      const tick = new Date(+at(time) + offset * MINUTE);
      assert.equal(publicationSlot(tick).start, +start);
      const stale = fake({ data: feed(new Date(start - 1), start) });
      assert.equal((await publicationDue(tick, stale.fetcher)).due, true);
      const fresh = fake({ data: feed(start) });
      assert.equal((await checkPublication({}, { now: tick, ...fresh })).status, "fresh");
      assert.equal(fresh.calls.length, 1);
    }
  }
});

test("a newly generated cached forecast is still stale", async () => {
  const { fetcher, calls } = fake({ data: feed(at("10:31"), now) });
  const result = await checkPublication(env, { now, fetcher });
  assert.equal(result.status, "dispatched");
  assert.equal(calls.length, 3);
  assert.equal(calls[2].options.method, "POST");
  assert.deepEqual(JSON.parse(calls[2].options.body), {
    ref: "main", inputs: { full_quality_checks: false },
  });
});

test("missing, malformed, future, expired or unavailable feeds allow guarded recovery", async () => {
  for (const options of [
    { data: null }, { data: { ...feed(now), updated_at: "2026-12-16T11:15:00" } },
    { data: feed(at("11:18")) }, { data: { ...feed(now), expires_at: now.toISOString() } },
    { data: { ...feed(now), updated_at: null } }, { feedStatus: 503 },
  ]) {
    const { fetcher } = fake(options);
    assert.equal((await checkPublication(env, { now, fetcher })).status, "dispatched");
  }
});

test("active main runs block duplicates, including collection, schedule and push runs", async () => {
  for (const status of ["queued", "in_progress", "waiting", "pending", "requested"]) {
    const { calls, fetcher } = fake({ runs: [run("11:00", { status, event: "schedule" })] });
    assert.equal((await checkPublication(env, { now, fetcher })).status, "running");
    assert.equal(calls.length, 2);
  }
});

test("another branch or previous slot cannot suppress a regular refresh", async () => {
  const { fetcher } = fake({ runs: [run("10:59"), run("11:14", { head_branch: "feature", status: "queued" })] });
  assert.equal((await checkPublication(env, { now, fetcher })).status, "dispatched");
});

test("waits for propagation, retries once and bounds dispatch even during an outage", async () => {
  for (const [time, attempts, status] of [
    ["11:20", ["11:15"], "cooldown"],
    ["11:25", ["11:15"], "dispatched"],
    ["11:29", ["11:15", "11:25"], "exhausted"],
    ["11:30", ["11:15", "11:25"], "dispatched"],
  ]) {
    const { fetcher, calls } = fake({ runs: attempts.map(t => run(t)), feedStatus: 503 });
    assert.equal((await checkPublication(env, { now: at(time), fetcher })).status, status);
    assert.equal(calls.length, status === "dispatched" ? 3 : 2);
  }
});

test("no dispatch on missing secret or unverified GitHub run state", async () => {
  const missing = fake();
  await assert.rejects(checkPublication({}, { now, ...missing }), /GITHUB_ACTIONS_TOKEN/);
  assert.equal(missing.calls.length, 1);
  for (const options of [{ runs: null }, { runsStatus: 403 }]) {
    const bad = fake(options);
    await assert.rejects(checkPublication(env, { now, ...bad }), /Invalid workflow|HTTP 403/);
    assert.equal(bad.calls.length, 2);
  }
});

test("reports token/rate errors and supports dispatch responses with an ID", async () => {
  for (const status of [401, 403, 429]) {
    await assert.rejects(checkPublication(env, { now, ...fake({ dispatchStatus: status }) }), /HTTP 4/);
  }
  const result = await checkPublication(env, { now, ...fake({ dispatchStatus: 200 }) });
  assert.equal(result.dispatchedRunId, 987);
});

test("scheduled backup retries a marine outage only on the matching live build", async () => {
  for (const [manifest, due] of [
    [{ artifact_id: "live", ferry_refresh_needed: true }, true],
    [{ artifact_id: "old", ferry_refresh_needed: true }, false],
    [{ artifact_id: "live", ferry_refresh_needed: false }, false],
    [{ artifact_id: "live" }, false],
    [null, false],
  ]) {
    const paths = [];
    const get = async (url, options) => {
      paths.push(new URL(url).pathname);
      assert.equal(options.headers.Authorization, undefined);
      if (paths.length === 1) return Response.json({ ...feed(now), artifact_id: "live" });
      if (!manifest) throw new Error("CDN timeout");
      return Response.json(manifest);
    };
    const result = await publicationDue(now, get, "", { checkFerry: true });
    assert.equal(result.due, due);
    assert.equal(Boolean(result.ferryRetry), due);
    assert.deepEqual(paths, [
      "/8jo-flight-forecast-bot/api/v1/forecast.json", "/8jo-flight-forecast-bot/build-manifest.json",
    ]);
    paths.length = 0;
    assert.equal((await publicationDue(now, get)).due, false);
    assert.equal(paths.length, 1);
  }
});

test("migration checks the paired ferry publication without GitHub credentials", async () => {
  for (const phase of ["ferry", "both"]) {
    for (const id of ["same", "old"]) {
      const hosts = [];
      const get = async (url, options) => {
        hosts.push(new URL(url).hostname);
        assert.equal(options.headers.Authorization, undefined);
        return Response.json(hosts.length === 1
          ? { ...feed(now), artifact_id: "same" } : { artifact_id: id });
      };
      assert.equal((await publicationDue(now, get, phase)).due, id !== "same");
      assert.deepEqual(hosts, [
        phase === "both" ? "flightscore.8jo.app" : "toyo1621.github.io", "38score.8jo.app",
      ]);
    }
  }
});
