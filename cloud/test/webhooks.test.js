import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import { Bot } from "../src/bot.js";
import { processUpdate, receive } from "../src/index.js";
import { trackingUpdate } from "../src/services.js";
import { Store } from "../src/store.js";

function fixture(t) {
  const db = new DatabaseSync(":memory:");
  db.exec(readFileSync(new URL("../migrations/0001_initial.sql", import.meta.url), "utf8"));
  t.after(() => db.close());
  const wrapped = {
    prepare(sql) {
      const statement = db.prepare(sql);
      return {
        bind: (...values) => ({
          all: () => ({ results: statement.all(...values) }),
          run: () => statement.run(...values),
          first: () => statement.get(...values),
        }),
      };
    },
    async batch(statements) {
      db.exec("BEGIN");
      try {
        for (const statement of statements) await statement.run();
        db.exec("COMMIT");
      } catch (error) {
        db.exec("ROLLBACK");
        throw error;
      }
    },
  };
  const queued = [];
  return {
    env: {
      DB: wrapped, INBOX: { send: async (entry) => queued.push(entry) },
      SHIP24_WEBHOOK_SECRET: "ship24-fixture", TELEGRAM_WEBHOOK_SECRET: "telegram-fixture",
      BOT_CHAT_ID: "123",
    },
    store: new Store(wrapped),
    queued,
  };
}

function origin(path, headers, body) {
  return new Request(`https://worker.example/webhooks/${path}`, {
    method: "POST", headers, body: JSON.stringify(body),
  });
}

const tracker = { trackerId: "sample-tracker" };
const code = "AB123456789BR";
const posted = {
  eventId: "posted", status: "Objeto postado", location: "Natal (RN)",
  occurrenceDatetime: "2026-12-01T08:00:00",
};
const moved = { ...posted, eventId: "moved", status: "Objeto em transferência", occurrenceDatetime: "2026-12-02T08:00:00" };

function webhook(events, milestone = "in_transit", generatedAt = "2026-12-02T09:00:00.000Z") {
  return { trackings: [{ tracker, events, shipment: { statusMilestone: milestone }, metadata: { generatedAt } }] };
}

test("webhooks validate the sender and restrict commands to the paired chat", async (t) => {
  const { env, queued } = fixture(t);
  const shipPath = "https://worker.example/webhooks/ship24";
  assert.equal((await receive(new Request(shipPath, { method: "HEAD" }), env)).status, 200);
  assert.equal((await receive(origin("ship24", {}, webhook([posted])), env)).status, 401);
  assert.equal((await receive(origin("ship24", { Authorization: "Bearer ship24-fixture" }, webhook([posted])), env)).status, 204);
  assert.equal(queued[0].trackerId, tracker.trackerId);
  for (const id of [999, 123]) {
    const message = { chat: { type: "private", id }, text: "/lista" };
    const response = await receive(origin("telegram", { "X-Telegram-Bot-Api-Secret-Token": "telegram-fixture" },
      { message, update_id: id }), env);
    assert.equal(response.status, 204);
  }
  assert.deepEqual(queued.slice(1), [{ kind: "telegram", text: "/lista", updateId: 123 }]);
});

test("new webhook events notify once and existing names and locations are searchable", async (t) => {
  const { env, store } = fixture(t);
  const bot = new Bot(env, store);
  const replies = [];
  bot.say = async (text) => replies.push(text);
  await store.add(code, "Presente Júlia", tracker.trackerId);
  const update = trackingUpdate(webhook([moved, posted]).trackings[0]);
  await processUpdate(update, bot, store);
  await processUpdate(update, bot, store);
  assert.equal(replies.length, 1);
  assert.match(replies[0], /Objeto em transferência/);
  await processUpdate({ kind: "telegram", updateId: 42, text: "/status presente julia" }, bot, store);
  await processUpdate({ kind: "telegram", updateId: 42, text: "/status presente julia" }, bot, store);
  assert.equal(replies.length, 2);
  assert.match(replies[1], /Natal \(RN\)/);
  await bot.handle("/lista");
  assert.match(replies[2], /📍 Natal/);
});

test("pause keeps updates in history and resume sends pending alerts", async (t) => {
  const { env, store } = fixture(t);
  const bot = new Bot(env, store);
  const replies = [];
  bot.say = async (text) => replies.push(text);
  await store.add(code, "Presente", tracker.trackerId);
  await bot.handle("/pausar Presente");
  await processUpdate(trackingUpdate(webhook([moved]).trackings[0]), bot, store);
  assert.equal(replies.length, 1);
  assert.equal((await store.history(code)).length, 1);
  await bot.handle("/retomar Presente");
  assert.equal(replies.length, 3);
  assert.match(replies[2], /Objeto em transferência/);
});

test("failed sends survive a retry and stale webhook status cannot revert delivery", async (t) => {
  const { env, store } = fixture(t);
  const bot = new Bot(env, store);
  await store.add(code, "Presente", tracker.trackerId);
  const delivered = { ...moved, eventId: "delivered", status: "Objeto entregue" };
  const update = trackingUpdate(webhook([delivered], "delivered").trackings[0]);
  bot.say = async () => { throw new Error("Telegram indisponível"); };
  await assert.rejects(processUpdate(update, bot, store), /indisponível/);
  assert.equal((await store.pending(code)).length, 1);
  const replies = [];
  bot.say = async (text) => replies.push(text);
  await processUpdate(update, bot, store);
  await processUpdate(trackingUpdate(webhook([posted], "info_received", "2026-12-01T09:00:00.000Z").trackings[0]), bot, store);
  assert.equal((await store.package(code)).milestone, "delivered");
  assert.equal((await store.pending(code)).length, 0);
  assert.match(replies[0], /Objeto entregue/);
});
