import test from "node:test";
import assert from "node:assert/strict";
import { api, invalidate } from "../src/data";

test("API requests coalesce without dropping zero/false parameters or encoding opaque IDs incorrectly", async (t) => {
  const calls: string[] = [];
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL) => {
    calls.push(String(input));
    return Response.json({ items: [], total: 0, offset: 0, limit: 20 });
  });
  invalidate();
  const params = { batch: "a/b?c=1", offset: 0, unstable: false, search: "" };
  const [first, second] = await Promise.all([
    api("reports", params),
    api("reports", params),
  ]);
  assert.equal(first, second);
  assert.equal(calls.length, 1);
  const query = new URL(calls[0], "http://localhost").searchParams;
  assert.equal(query.get("batch"), "a/b?c=1");
  assert.equal(query.get("offset"), "0");
  assert.equal(query.get("unstable"), "false");
  assert.equal(query.has("search"), false);
  await api("reports", params, true);
  assert.equal(calls.length, 2);
  invalidate();
});

test("failed reads leave the cache retryable and retain the server's safe message", async (t) => {
  let calls = 0;
  t.mock.method(globalThis, "fetch", async () => {
    calls += 1;
    return calls === 1
      ? Response.json(
          { error: { message: "Saved final output is unavailable." } },
          { status: 404 },
        )
      : Response.json({ items: [], total: 0, offset: 0, limit: 20 });
  });
  invalidate();
  await assert.rejects(api("reports"), /Saved final output is unavailable/);
  assert.equal((await api("reports")).total, 0);
  assert.equal(calls, 2);
  invalidate();
});
