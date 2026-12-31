// Deploy static assets only. Never let noninteractive Wrangler replace DNS records.
import { execFileSync } from "node:child_process";
import { appendFileSync, readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const repo = "toyo1621/8jo-flight-forecast-bot";

function summary(line) {
  console.log(line);
  if (process.env.GITHUB_STEP_SUMMARY) appendFileSync(process.env.GITHUB_STEP_SUMMARY, line + "\n\n");
}

async function cloudflare(path, method = "GET", body) {
  const { CLOUDFLARE_ACCOUNT_ID: id, CLOUDFLARE_API_TOKEN: token } = process.env;
  if (!token || !/^[0-9a-f]{32}$/.test(id)) throw new Error("Cloudflare credentials missing");
  const response = await fetch(`https://api.cloudflare.com/client/v4/accounts/${id}/workers/${path}`, {
    method, headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    redirect: "error", signal: AbortSignal.timeout(20000),
    body: body && JSON.stringify(body),
  });
  const json = await response.json().catch(() => null);
  if (!response.ok || !json?.success) {
    const code = Number(json?.errors?.[0]?.code);
    // Do not copy response bodies, request headers or binding values into build logs.
    throw Object.assign(new Error(`Cloudflare ${method} ${path}: HTTP ${response.status} (${code})`),
      { code, status: response.status });
  }
  return json.result;
}

async function readPublic(host, file) {
  const response = await fetch(`https://${host}/${file}?v=${Date.now()}`, {
    redirect: "error", signal: AbortSignal.timeout(6000), cache: "no-store",
  });
  if (!response.ok) throw new Error(`HTTPS ${host}/${file}: HTTP ${response.status}`);
  return file ? response.json() : response.text();
}

export async function checkWorker(worker, dev, api = cloudflare, read = readPublic) {
  try {
    await api(`services/${worker}`);
  } catch (error) {
    // Same nonexistent-worker responses as the pinned Wrangler version.
    if (error.status === 404 && [10007, 10090].includes(error.code)) return;
    throw error;
  }
  const marker = await read(dev, "sky-owner.json");
  if (marker.repository !== repo || marker.worker !== worker) {
    throw new Error(`Existing Worker ${worker} is not managed by this project`);
  }
}

export async function attach(worker, host, api = cloudflare) {
  // Use Wrangler's changeset/records protocol with all overwrite switches off.
  // Wrangler deploy with custom_domain enables the two destructive flags in CI.
  const path = `scripts/${worker}/domains`;
  const origins = [{ hostname: host, zone_name: "8jo.app" }];
  const changes = await api(`${path}/changeset?replace_state=true`, "POST", origins);
  if (!["added","removed","updated","conflicting"].every(k => Array.isArray(changes?.[k])) ||
      changes.removed.length || changes.conflicting.length ||
      changes.updated.some(item => item.modified || item.hostname !== host ||
        (item.service && item.service !== worker)) ||
      changes.added.some(item => item.hostname !== host) || changes.added.length > 1) {
    throw new Error(`Domain conflict or unexpected changeset for ${host}. No records changed.`);
  }
  if (!changes.added.length) return;
  await api(`${path}/records`, "PUT", {
    origins, override_scope: false, override_existing_origin: false, override_existing_dns_record: false,
  });
}

export async function verify(host, sha, attempts, read = readPublic) {
  for (let i = 0; i < attempts; i++) {
    if (i) await sleep(8000);
    try {
      const version = await read(host, "version.json");
      if (version.code_version === sha) {
        const html = await read(host, "");
        if (html.includes("<title>") && html.includes("八丈島")) return;
      }
    } catch {
      // HTTPS, DNS and static assets can become available at different times.
    }
  }
  throw new Error(`Could not verify the deployed revision over HTTPS at ${host}`);
}

export function hostname(site) {
  if (site === "home") return "8jo.app";
  if (site === "star" || site === "sunset") return `${site}.8jo.app`;
  throw new Error("Unknown site");
}

export function config(site) {
  hostname(site); // Validate the allowlist before deriving a worker or asset path.
  return {
    name: `8jo-${site}`, compatibility_date: "2026-01-01",
    workers_dev: true, preview_urls: false, keep_vars: true,
    assets: { directory: `../sky/dist/${site}` },
  };
}

async function main(site) {
  const settings = config(site);
  const worker = settings.name, host = hostname(site);
  const dir = import.meta.dirname, assets = resolve(dir, settings.assets.directory);
  const sha = process.env.GITHUB_SHA;
  if (process.env.GITHUB_REPOSITORY !== repo || process.env.GITHUB_REF !== "refs/heads/main" ||
      !/^[0-9a-f]{40}$/.test(sha) ||
      JSON.parse(readFileSync(join(assets, "version.json"))).code_version !== sha ||
      !readFileSync(join(assets, "index.html"), "utf8").includes(`rel="canonical" href="https://${host}/"`) ||
      !readFileSync(join(assets, "sitemap.xml"), "utf8").includes(`<loc>https://${host}/</loc>`) ||
      !readFileSync(join(assets, "robots.txt"), "utf8").includes(`Sitemap: https://${host}/sitemap.xml`)) {
    throw new Error(`Unverified build for ${host}`);
  }
  const { subdomain } = await cloudflare("subdomain");
  if (typeof subdomain !== "string" || !/^[a-z0-9-]{1,63}$/.test(subdomain)) throw new Error("Missing workers.dev subdomain");
  const dev = `${worker}.${subdomain}.workers.dev`;
  await checkWorker(worker, dev);
  writeFileSync(join(assets, "sky-owner.json"), JSON.stringify({ repository: repo, worker }));
  const file = join(dir, "wrangler.json");
  writeFileSync(file, JSON.stringify(settings));
  execFileSync(resolve(dir, "../publication-watchdog/node_modules/.bin/wrangler"),
    ["deploy", "--config", file], { stdio: "inherit" });
  await verify(dev, sha, 10);
  summary(`静的ページを確認しました。https://${dev}/`);
  try {
    await attach(worker, host);
    await verify(host, sha, 18);
    summary(`独自ドメインで公開を確認しました。https://${host}/`);
  } catch (error) {
    summary(`独自ドメイン未確認。Cloudflare の Workers & Pages → ${worker} → Settings → Domains & Routes で ${host} を確認してください。未使用なら Add → Custom Domain から追加し、既存の DNS や別 Worker は上書きしないでください。`);
    throw error;
  }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  main(process.argv[2]).catch(error => {
    console.error(error.message);
    process.exitCode = 1;
  });
}
