import test from "node:test";
import assert from "node:assert/strict";
import { Harness } from "../src/index.ts";

test("read session with an encoded identifier", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () =>
    Response.json({ messages: [] }),
  );
  const client = new Harness("http://localhost:8787");
  assert.deepEqual(await client.session("one/two"), { messages: [] });
  assert.equal(
    fetch.mock.calls[0].arguments[0],
    "http://localhost:8787/api/workspace/one%2Ftwo",
  );
});
test("workspace writes carry a token and surface Python errors", async (t) => {
  t.mock.method(globalThis, "fetch", async (path, init) => {
    assert.equal(init.headers["X-Watch-Token"], "watch");
    assert.equal(init.method, "POST");
    assert.deepEqual(JSON.parse(init.body), { title: "test" });
    return Response.json({ error: "choose a folder" }, { status: 400 });
  });
  const client = new Harness();
  await assert.rejects(
    client.request("/api/workspace", { title: "test" }, "watch"),
    /choose a folder/,
  );
  await assert.rejects(
    client.request("//example.org", {}, "watch"),
    /API path/,
  );
});
