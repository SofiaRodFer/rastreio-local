import assert from "node:assert/strict";
import { test } from "node:test";
import { telegram } from "../src/services.js";

test("the Worker can call Telegram without forwarding redirects", async (t) => {
  let count = 0;
  const calls = t.mock.method(globalThis, "fetch", async (_url, options) => {
    assert.equal(options.redirect, "manual");
    if (++count === 1) {
      return Response.json({ ok: true, result: { id: 321 } });
    }
    return new Response(null, { status: 302, headers: { Location: "https://example.org" } });
  });
  const env = { TELEGRAM_BOT_TOKEN: "123:fixture" };
  assert.deepEqual(await telegram(env, "getMe", {}), { id: 321 });
  await assert.rejects(telegram(env, "getMe", {}), { status: 302 });
  assert.equal(calls.mock.callCount(), 2);
});
