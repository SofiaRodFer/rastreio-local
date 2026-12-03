import { Bot } from "./bot.js";
import { trackingUpdate } from "./services.js";
import { Store } from "./store.js";

const SHIP24_PATH = "/webhooks/ship24";
const TELEGRAM_PATH = "/webhooks/telegram";

function matchesSecret(value, secret) {
  if (!secret || !value || value.length !== secret.length) return false;
  let mismatch = 0;
  for (let i = 0; i < secret.length; i += 1) mismatch |= value.charCodeAt(i) ^ secret.charCodeAt(i);
  return mismatch === 0;
}

function empty(status) {
  return new Response(null, { status });
}

export async function receive(request, env) {
  const { pathname } = new URL(request.url);
  if (pathname === "/health" && request.method === "GET") {
    await env.DB.prepare("SELECT 1 FROM packages LIMIT 1").first();
    return Response.json({ ok: true });
  }
  if (pathname === SHIP24_PATH && request.method === "HEAD") return empty(200);
  if (pathname !== SHIP24_PATH && pathname !== TELEGRAM_PATH) return empty(404);
  if (request.method !== "POST") return empty(405);
  const isShipment = pathname === SHIP24_PATH;
  const valid = isShipment
    ? matchesSecret(request.headers.get("Authorization"), env.SHIP24_WEBHOOK_SECRET && `Bearer ${env.SHIP24_WEBHOOK_SECRET}`)
    : matchesSecret(request.headers.get("X-Telegram-Bot-Api-Secret-Token"), env.TELEGRAM_WEBHOOK_SECRET);
  if (!valid) return empty(401);

  const data = await request.json().catch(() => null);
  if (!data || typeof data !== "object") return empty(400);
  if (isShipment) {
    if (!Array.isArray(data.trackings)) return empty(400);
    const updates = data.trackings.map((item) => trackingUpdate(item)).filter(Boolean);
    for (const update of updates) {
      // Keep each message comfortably below the Queue message size limit.
      const { events } = update;
      if (!events.length) await env.INBOX.send(update);
      for (let start = 0; start < events.length; start += 25) {
        await env.INBOX.send({ ...update, events: events.slice(start, start + 25) });
      }
    }
  } else {
    const { message, update_id: updateId } = data;
    if (message?.chat?.type === "private" && String(message.chat.id) === env.BOT_CHAT_ID &&
        typeof message.text === "string" && Number.isSafeInteger(updateId)) {
      await env.INBOX.send({ kind: "telegram", updateId, text: message.text });
    }
  }
  return empty(204);
}

export async function processUpdate(update, bot, store) {
  if (update.kind === "telegram") {
    if (await store.processed(update.updateId)) return;
    await bot.handle(update.text);
    await store.markProcessed(update.updateId);
  } else if (update.kind === "ship24") {
    const pkg = await store.byTracker(update.trackerId);
    if (!pkg) return;
    await store.record(pkg, update);
    await bot.deliver(pkg);
  }
}

export default {
  fetch: receive,
  async queue(batch, env) {
    const store = new Store(env.DB);
    const bot = new Bot(env, store);
    for (const message of batch.messages) {
      try {
        await processUpdate(message.body, bot, store);
        message.ack();
      } catch (error) {
        const detail = [error.message || error.name, error.cause?.message].filter(Boolean).join(" | ")
          .replace(/bot[0-9]+:[A-Za-z0-9_-]+|apik_[A-Za-z0-9_-]+/g, "[oculto]")
          .slice(0, 180);
        console.error("Falha ao processar evento", message.body?.kind, detail, error.cause?.name ?? "");
        const delaySeconds = Math.min(3600, Math.max(error.retryAfter || 0, 5 * 2 ** message.attempts));
        message.retry({ delaySeconds });
      }
    }
  },
};
