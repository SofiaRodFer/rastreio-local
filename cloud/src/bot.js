import { registerTracker, ServiceError, telegram, trackerSnapshot } from "./services.js";

const CODE = /^[A-Z0-9_./-]{5,50}$/;
const LIMIT = 1900;
export const commands = [
  { command: "acompanhar", description: "Cadastrar um código de rastreio" },
  { command: "lista", description: "Ver suas encomendas" },
  { command: "status", description: "Ver o histórico por nome ou código" },
  { command: "checar", description: "Consultar o Ship24 por nome ou código" },
  { command: "pausar", description: "Pausar avisos de uma encomenda" },
  { command: "retomar", description: "Retomar avisos de uma encomenda" },
  { command: "ajuda", description: "Ver como usar o bot" },
];
const help = `📦 Rastreio Local

Envie só o código ou use /acompanhar CÓDIGO Nome opcional.
/lista — ver encomendas e últimos locais
/status NOME ou CÓDIGO — ver o histórico
/checar NOME ou CÓDIGO — consultar os dados disponíveis agora
/pausar NOME ou CÓDIGO — pausar avisos
/retomar NOME ou CÓDIGO — voltar a receber avisos

O Ship24 envia as novas movimentações quando elas ficam disponíveis.`;
const statuses = {
  pending: "Aguardando movimentação", info_received: "Informações recebidas",
  in_transit: "Em trânsito", out_for_delivery: "Saiu para entrega",
  available_for_pickup: "Disponível para retirada", failed_attempt: "Tentativa de entrega",
  exception: "Ocorrência no transporte", delivered: "Entregue",
};

function nameKey(name) {
  return name.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().trim().replace(/\s+/g, " ");
}

const displayName = ({ code, label }) => label ? `${label} · ${code}` : code;
const displayStatus = (pkg) =>
  pkg.state === "paused" ? "Pausado" : (statuses[pkg.milestone] || "Em acompanhamento");

function formatDate(occurred) {
  const date = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}:\d{2}))?/.exec(occurred);
  if (!date) return occurred;
  return `${date[3]}/${date[2]}/${date[1]}${date[4] ? ` às ${date[4]}` : ""}`;
}

function formatEvent(event) {
  const detail = [formatDate(event.occurred), event.location.slice(0, 240)].filter(Boolean).join(" · ");
  const description = event.description.replace(/\s+/g, " ").slice(0, 560);
  return `• ${description}${detail ? "\n  " + detail : ""}`;
}

function* messages(header, entries) {
  let text = header;
  let ids = [];
  for (const { id, line } of entries) {
    if (text.length + line.length + 2 > LIMIT && ids.length) {
      yield { text, ids };
      text = header;
      ids = [];
    }
    text += `\n\n${line}`;
    ids.push(id);
  }
  if (ids.length) yield { text, ids };
}

function registrationError(error) {
  if (error.code === "quota_limit_reached") return "A cota de novos envios do Ship24 acabou.";
  if (error.status === 401 || error.status === 403) return "O Ship24 recusou o acesso. Confira a chave e o plano da API.";
  if (error.status === 400 || error.status === 422) return "O Ship24 recusou esse código. Confira o número de rastreio.";
  return "O Ship24 está indisponível agora. Tente cadastrar novamente em instantes.";
}

export class Bot {
  constructor(env, store) {
    this.env = env;
    this.store = store;
  }

  say(text) {
    return telegram(this.env, "sendMessage", { chat_id: this.env.BOT_CHAT_ID, text });
  }

  async deliver(pkg) {
    const events = await this.store.pending(pkg.code);
    const entries = events.map((event) => ({ id: event.id, line: formatEvent(event) }));
    for (const { text, ids } of messages(`📦 ${displayName(pkg)}\nMovimentações de rastreio`, entries)) {
      await this.say(text);
      await this.store.markSent(ids);
    }
  }

  async check(pkg, initialHistory = false) {
    let snapshot;
    try {
      snapshot = await trackerSnapshot(this.env, pkg.tracker_id);
    } catch (error) {
      if (!(error instanceof ServiceError)) throw error;
      await this.store.setError(pkg.code, error.message);
      return false;
    }
    await this.store.record(pkg, snapshot, initialHistory);
    return true;
  }

  async register(code, label) {
    if (await this.store.package(code)) {
      await this.say(`${code} já está na sua lista. Use /status ${code} para ver os detalhes.`);
      return;
    }
    let trackerId;
    try {
      trackerId = await registerTracker(this.env, code);
    } catch (error) {
      if (!(error instanceof ServiceError)) throw error;
      await this.say(registrationError(error));
      return;
    }
    await this.store.add(code, label, trackerId);
    const pkg = await this.store.package(code);
    await this.say(`✅ Acompanhando ${displayName(pkg)}.`);
    if (await this.check(pkg, true)) await this.deliver(pkg);
  }

  async showList() {
    const packages = await this.store.packages();
    if (!packages.length) {
      await this.say("Sua lista está vazia. Envie um código de rastreio para começar.");
      return;
    }
    const entries = packages.map((pkg) => {
      const lines = [displayName(pkg), displayStatus(pkg)];
      if (pkg.location) {
        const date = formatDate(pkg.location_date);
        lines.push(`📍 ${pkg.location.slice(0, 240)}${date ? ` · ${date}` : ""}`);
      }
      return { line: lines.join("\n") };
    });
    for (const { text } of messages("📦 Suas encomendas", entries)) await this.say(text);
  }

  async showStatus(pkg) {
    const header = [`📦 ${displayName(pkg)}`, displayStatus(pkg)];
    if (pkg.last_error) header.push(`Falha na última consulta (${pkg.last_error}).`);
    const history = await this.store.history(pkg.code);
    const entries = history.length ? history.map((event) => ({ line: formatEvent(event) }))
      : [{ line: "Ainda não há movimentações registradas." }];
    for (const { text } of messages(header.join("\n"), entries)) await this.say(text);
  }

  async findPackage(query) {
    const pkg = await this.store.package(query.toUpperCase());
    if (pkg) return pkg;
    const name = nameKey(query);
    const matches = (await this.store.packages()).filter((item) => name && nameKey(item.label) === name);
    if (matches.length === 1) return matches[0];
    await this.say(matches.length
      ? "Encontrei mais de uma encomenda com esse nome. Use o código que aparece em /lista."
      : "Encomenda não encontrada. Confira o nome cadastrado ou o código em /lista.");
  }

  async handle(text) {
    const parts = /^(\S+)(?:\s+([\s\S]*))?$/.exec(text.trim());
    if (!parts) return;
    const [, first, query = ""] = parts;
    if (!first.startsWith("/")) {
      const code = first.toUpperCase();
      if (!query && CODE.test(code) && /\d/.test(code)) await this.register(code, "");
      else await this.say(help);
      return;
    }

    const command = first.slice(1).split("@", 1)[0].toLowerCase();
    if (command === "lista") return this.showList();
    if (command === "acompanhar") {
      const [, rawCode = "", label = ""] = /^(\S+)(?:\s+([\s\S]*))?$/.exec(query) || [];
      const code = rawCode.toUpperCase();
      if (CODE.test(code)) return this.register(code, label.trim().replace(/\s+/g, " ").slice(0, 70));
      return this.say("Use /acompanhar CÓDIGO Nome opcional para cadastrar a encomenda.");
    }
    if (!["status", "checar", "pausar", "retomar"].includes(command)) return this.say(help);
    if (!query) return this.say(`Use /${command} com o nome cadastrado ou o código de rastreio.`);
    const pkg = await this.findPackage(query);
    if (!pkg) return;
    if (command === "status") return this.showStatus(pkg);
    if (pkg.state === "delivered") {
      return this.say(`${pkg.code} já consta como entregue. Use /status ${pkg.code} para ver o histórico.`);
    }
    if (command === "pausar") {
      await this.store.setState(pkg.code, "paused");
      return this.say(`⏸ Acompanhamento pausado para ${pkg.code}.`);
    }
    if (command === "retomar") {
      await this.store.setState(pkg.code, pkg.milestone === "delivered" ? "delivered" : "active");
      await this.say(`▶️ Acompanhamento retomado para ${pkg.code}.`);
      await this.deliver(pkg);
      return;
    }
    if (pkg.state === "paused") {
      return this.say(`${pkg.code} está pausado. Use /retomar ${pkg.code} para voltar a acompanhar.`);
    }
    if (!await this.check(pkg)) return this.showStatus(await this.store.package(pkg.code));
    await this.showStatus(await this.store.package(pkg.code));
    await this.deliver(pkg);
  }
}
