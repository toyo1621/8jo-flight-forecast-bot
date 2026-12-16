const FEED_URL = "https://toyo1621.github.io/8jo-flight-forecast-bot/api/v1/forecast.json";
const WORKFLOW = "https://api.github.com/repos/toyo1621/8jo-flight-forecast-bot/actions/workflows/pages.yml";
const MINUTE = 60_000;
const JST = 9 * 60 * MINUTE;
const DAY = 1440 * MINUTE;

// HND departures in the published winter schedule through 2027-03-27.
// Keep checking the same times until the next timetable has been verified.
const DEPARTURES = [7 * 60 + 25, 12 * 60 + 30, 15 * 60 + 55];
const POST_TIMES = [...DEPARTURES.map(time => time - 60), 22 * 60];
const LEAD_MINUTES = 15;

export function publicationSlot(now) {
  const midnight = Math.floor((now.getTime() + JST) / DAY) * DAY - JST;
  const minute = Math.floor((now - midnight) / MINUTE);
  const period = minute >= 6 * 60 && minute < 22 * 60 ? 30 : 60;
  const regular = minute - minute % period;
  // After a delayed invocation, catch up only the latest window.
  const post = POST_TIMES.find(time => time - LEAD_MINUTES > regular && time - LEAD_MINUTES <= minute);
  return {
    start: midnight + (post ? post - LEAD_MINUTES : regular) * MINUTE,
    deadline: post ? midnight + post * MINUTE : null,
  };
}

async function getJson(fetcher, url, headers = {}) {
  const response = await fetcher(url, {
    headers, cache: "no-store", signal: AbortSignal.timeout(8000),
  });
  if (!response.ok) throw new Error(`GET ${new URL(url).pathname} returned HTTP ${response.status}`);
  return response.json();
}

function timestamp(value) {
  return typeof value === "string" && /(Z|[+-]\d{2}:\d{2})$/.test(value) ? Date.parse(value) : NaN;
}

// Shared with the scheduled GitHub fallback. A successful rebuild using
// cached forecasts cannot satisfy a new publication window.
export async function publicationDue(now = new Date(), fetcher = fetch) {
  const slot = publicationSlot(now);
  try {
    const feed = await getJson(fetcher, FEED_URL + "?check=" + Math.floor(now / (5 * MINUTE)));
    const updated = timestamp(feed?.updated_at);
    const generated = timestamp(feed?.generated_at);
    if (feed?.version !== 1 || feed.route !== "HND-HAC" ||
        !(updated <= generated && generated <= now.getTime() + MINUTE && updated <= now.getTime() + MINUTE)) {
      throw new Error("Invalid public forecast timestamps or route");
    }
    const fresh = updated >= slot.start && timestamp(feed.expires_at) > now;
    return { ...slot, due: !fresh, updatedAt: feed.updated_at };
  } catch (error) {
    // A down or malformed feed must not disable recovery. The dispatch
    // limits below still apply, even when the whole site is unavailable.
    return { ...slot, due: true, feedError: error.message };
  }
}

export async function checkPublication(env, { now = new Date(), fetcher = fetch } = {}) {
  const check = await publicationDue(now, fetcher);
  if (!check.due) return { ...check, status: "fresh" };
  if (!env.GITHUB_ACTIONS_TOKEN) throw new Error("GITHUB_ACTIONS_TOKEN is not configured");

  const headers = {
    Accept: "application/vnd.github+json",
    "User-Agent": "8jo-flight-publication-watchdog",
    Authorization: "Bearer " + env.GITHUB_ACTIONS_TOKEN,
  };
  const runs = await getJson(fetcher, WORKFLOW + "/runs?branch=main&per_page=10", headers);
  if (!Array.isArray(runs?.workflow_runs)) throw new Error("Invalid workflow runs response");
  const main = runs.workflow_runs.filter(run => run.head_branch === "main");
  if (main.some(run => run.status !== "completed")) return { ...check, status: "running" };

  const attempts = main.filter(run => run.event === "workflow_dispatch" &&
    timestamp(run.created_at) >= check.start);
  if (attempts.length >= 2) return { ...check, status: "exhausted" };
  // Allow for a few seconds of dispatch latency around each 5-minute tick.
  // Do not let a previous slot suppress a pre-post refresh.
  if (attempts.some(run => now - timestamp(run.created_at) < 9 * MINUTE)) {
    return { ...check, status: "cooldown" };
  }

  const response = await fetcher(WORKFLOW + "/dispatches", {
    method: "POST",
    headers: { ...headers, "Content-Type": "application/json" },
    body: JSON.stringify({ ref: "main", inputs: { full_quality_checks: false } }),
    signal: AbortSignal.timeout(8000),
  });
  if (![200, 204].includes(response.status)) {
    throw new Error(`GitHub workflow dispatch returned HTTP ${response.status}`);
  }
  const dispatch = response.status === 200 ? await response.json() : null;
  return { ...check, status: "dispatched", attempt: attempts.length + 1,
    dispatchedRunId: dispatch?.workflow_run_id ?? null };
}

export default {
  async scheduled(controller, env) {
    // Scheduled recovery is bounded by our own next checks, not platform retries.
    controller.noRetry();
    const result = await checkPublication(env);
    if (result.status === "exhausted" || result.feedError) console.error(JSON.stringify(result));
    else console.log(JSON.stringify(result));
  },
};
