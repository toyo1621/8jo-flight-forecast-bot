import test from "node:test";
import assert from "node:assert/strict";
import { checkWorker, attach, verify, config, hostname } from "./publish.mjs";

const worker = "8jo-star", host = "star.8jo.app", dev = "8jo-star.test.workers.dev";
const empty = { added: [], updated: [], conflicting: [], removed: [] };

test("the three static Workers are isolated from transport and scheduled Workers", () => {
  for (const name of ["38score","flights","www","../home","8jo.app","publication-watchdog"]) {
    assert.throws(() => config(name));
  }
  for (const site of ["home","star","sunset"]) {
    const c = config(site);
    assert.equal(hostname(site), site === "home" ? "8jo.app" : site + ".8jo.app");
    assert.equal(c.name, "8jo-" + site);
    assert.equal(c.assets.directory, "../sky/dist/" + site);
    assert.equal(c.workers_dev, true);
    assert.equal(c.routes, undefined);
    assert.equal(c.triggers, undefined);
  }
});

test("the home Worker requests only the apex and refuses to replace records", async () => {
  const calls = [];
  await attach(config("home").name, hostname("home"), async (path, method, body) => {
    calls.push(method);
    assert.ok(path.startsWith("scripts/8jo-home/domains/"));
    const origins = [{hostname:"8jo.app", zone_name:"8jo.app"}];
    if (method === "POST") {
      assert.deepEqual(body, origins);
      return {...empty, added: origins};
    }
    assert.deepEqual(body, {
      origins, override_scope:false, override_existing_origin:false, override_existing_dns_record:false,
    });
  });
  assert.deepEqual(calls, ["POST", "PUT"]);
});

test("preflight distinguishes a missing Worker from API failure or a name collision", async () => {
  const error = (status,code) => async () => { throw Object.assign(new Error(), {status,code}); };
  const exists = async path => assert.equal(path, "services/8jo-star");
  await checkWorker(worker, dev, error(404,10007));
  await checkWorker(worker, dev, error(404,10090));
  await assert.rejects(checkWorker(worker, dev, error(403,10000)));
  await assert.rejects(checkWorker(worker, dev, error(404,1234)));
  await assert.rejects(checkWorker(worker, dev, exists, async () => ({worker})));
  await checkWorker(worker, dev, exists, async (url, file) => {
    assert.equal(url, dev);
    assert.equal(file, "sky-owner.json");
    return {worker, repository:"toyo1621/8jo-flight-forecast-bot"};
  });
});

test("rejects unexpected changes or domain transfers before PUT", async () => {
  for (const change of [
    {conflicting: [{}]}, {removed: [{}]}, {updated: [{hostname:host,modified:true}]},
    {added: [{hostname:"flights.8jo.app"}]}, {added: null},
  ]) {
    const calls = [];
    await assert.rejects(attach(worker, host, async (_, method) => {
      calls.push(method);
      return {...empty, ...change};
    }), /conflict/);
    assert.deepEqual(calls, ["POST"]);
  }
  await assert.rejects(attach(worker, host, async () => {throw new Error("HTTP 403");}), /403/);
});

test("binds only a new hostname and never enables Wrangler overwrite options", async () => {
  for (const fresh of [true, false]) {
    const calls = [];
    await attach(worker, host, async (path,method,body) => {
      calls.push(method);
      const origins = [{hostname:host, zone_name:"8jo.app"}];
      if (method === "POST") {
        assert.equal(path,"scripts/8jo-star/domains/changeset?replace_state=true");
        assert.deepEqual(body,origins);
        return fresh ? {...empty,added:origins} : empty;
      }
      assert.equal(path,"scripts/8jo-star/domains/records");
      assert.deepEqual(body, {
        origins, override_scope:false, override_existing_origin:false, override_existing_dns_record:false,
      });
    });
    assert.deepEqual(calls, fresh ? ["POST","PUT"] : ["POST"]);
  }
});

test("only accepts the expected release", async () => {
  const read = async (_, file) => file ? {code_version:"new"} : "<title>八丈島 星空</title>";
  await assert.rejects(verify(host,"new",1,async (_, file) => file ? {code_version:"new"} : "404"), /verify/);
  await verify(host,"new",1,read);
  await assert.rejects(verify(host,"old",1,read), /verify/);
  await assert.rejects(verify(host,"new",1,async () => { throw new Error("offline"); }), /verify/);
});
