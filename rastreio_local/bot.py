import logging
import re
import time
from itertools import groupby
from unicodedata import combining, normalize

from .services import ServiceError, format_date


LOG = logging.getLogger(__name__)
POLL_TIMEOUT = 30
CHECK_INTERVAL = 3600
CHECK_RETRY_INTERVAL = 300
MESSAGE_LIMIT = 3900
CODE_PATTERN = re.compile(r"[A-Z0-9-]{5,50}", re.ASCII)
COMMANDS = {
    "acompanhar": "Cadastrar um código de rastreio",
    "lista": "Ver suas encomendas",
    "status": "Ver o histórico por nome ou código",
    "checar": "Consultar agora por nome ou código",
    "pausar": "Pausar avisos de uma encomenda",
    "retomar": "Retomar avisos de uma encomenda",
    "ajuda": "Ver como usar o bot",
}
HELP = """📦 Rastreio Local

Envie o código de rastreio sozinho ou use /acompanhar CÓDIGO Nome opcional.
/lista — ver suas encomendas e os últimos locais informados
/status NOME ou CÓDIGO — ver as últimas movimentações
/checar NOME ou CÓDIGO — consultar os dados disponíveis agora
/pausar NOME ou CÓDIGO — pausar as consultas e avisos
/retomar NOME ou CÓDIGO — voltar a acompanhar

O Mac consulta o Ship24 a cada hora enquanto estiver acordado."""
STATUSES = {
    "pending": "Aguardando movimentação",
    "info_received": "Informações recebidas",
    "in_transit": "Em trânsito",
    "out_for_delivery": "Saiu para entrega",
    "available_for_pickup": "Disponível para retirada",
    "failed_attempt": "Tentativa de entrega",
    "exception": "Ocorrência no transporte",
    "delivered": "Entregue",
}


def normalize_name(name):
    decomposed = normalize("NFD", name.casefold())
    return " ".join("".join(character for character in decomposed if not combining(character)).split())


def display_name(package):
    return f'{package["label"]} · {package["code"]}' if package["label"] else package["code"]


def display_status(package):
    if package["state"] == "paused":
        return "Pausado"
    return STATUSES.get(package["milestone"], "Em acompanhamento")


def format_event(event):
    date = format_date(event["occurred"])[:80]
    context = " · ".join(part for part in (date, event["location"][:240]) if part)
    description = " ".join(event["description"].split())[:600]
    return f"• {description}" + (f"\n  {context}" if context else "")


def message_batches(header, entries):
    text = header
    batch = []
    for entry in entries:
        identifier, line = entry
        if len(text) + len(line) + 2 > MESSAGE_LIMIT and batch:
            yield text, batch
            text, batch = header, []
        text += f"\n\n{line}"
        batch.append(identifier)
    yield text, batch


def owner_message(update, chat_id):
    message = update.get("message", {})
    chat = message.get("chat", {})
    if chat.get("type") == "private" and chat.get("id") == chat_id:
        return message.get("text")
    return None


def describe_registration_error(exc):
    if exc.code == "quota_limit_reached":
        return "A cota de novos envios do Ship24 acabou. Tente quando ela renovar."
    if exc.status in (401, 403):
        return "O Ship24 recusou o acesso. Confira a chave e o plano da API."
    if exc.status in (400, 422):
        return "O Ship24 recusou esse código. Confira o número de rastreio."
    return "O Ship24 está indisponível agora. Tente cadastrar novamente em instantes."


class Bot:
    def __init__(self, config, store, telegram, ship24):
        self.config = config
        self.store = store
        self.telegram = telegram
        self.ship24 = ship24
        self.notification_retry_at = 0

    def say(self, text):
        self.telegram.send(self.config.chat_id, text)

    def check(self, package):
        try:
            snapshot = self.ship24.snapshot(package["tracker_id"])
        except ServiceError as exc:
            self.store.set_error(package["code"], str(exc))
            LOG.warning("Falha na consulta de %s: %s", package["code"], exc)
            return False
        self.store.record(package, snapshot)
        return True

    def deliver(self):
        if time.time() < self.notification_retry_at:
            return
        for _, events in groupby(self.store.pending(), key=lambda row: row["code"]):
            events = list(events)
            header = f"📦 {display_name(events[0])}\nMovimentações de rastreio"
            entries = ((event["id"], format_event(event)) for event in events)
            for text, ids in message_batches(header, entries):
                try:
                    self.say(text)
                except ServiceError as exc:
                    self.notification_retry_at = time.time() + max(60, exc.retry_after)
                    LOG.warning("Avisos pendentes; nova tentativa agendada: %s", exc)
                    return
                self.store.mark_sent(ids)

    def register(self, code, label):
        if self.store.package(code):
            self.say(f"{code} já está na sua lista. Use /status {code} para ver os detalhes.")
            return
        try:
            tracker_id = self.ship24.register(code)
        except ServiceError as exc:
            LOG.warning("Falha ao cadastrar %s: %s", code, exc)
            self.say(describe_registration_error(exc))
            return
        self.store.add(code, label, tracker_id)
        package = self.store.package(code)
        self.say(f"✅ Acompanhando {display_name(package)}.")
        self.check(package)

    def show_list(self):
        packages = self.store.packages()
        if not packages:
            self.say("Sua lista está vazia. Envie um código de rastreio para começar.")
            return
        entries = ((None, self.list_entry(package)) for package in packages)
        for text, _ in message_batches("📦 Suas encomendas", entries):
            self.say(text)

    def list_entry(self, package):
        lines = [display_name(package), display_status(package)]
        latest = self.store.latest_location(package["code"])
        if latest:
            location = " ".join(latest["location"].split())[:240]
            date = format_date(latest["occurred"])[:80]
            lines.append(f"📍 {location}" + (f" · {date}" if date else ""))
        return "\n".join(lines)

    def show_status(self, package):
        lines = [f"📦 {display_name(package)}", display_status(package)]
        if package["last_error"]:
            lines.append(f"Falha na última consulta ({package['last_error']}).")
        history = self.store.history(package["code"])
        if history:
            lines.extend(format_event(event) for event in history)
        else:
            lines.append("Ainda não há movimentações registradas.")
        self.say("\n\n".join(lines)[:MESSAGE_LIMIT])

    def handle(self, text):
        parts = text.strip().split(maxsplit=1)
        if not parts:
            return
        if not parts[0].startswith("/"):
            code = parts[0].upper()
            if len(parts) == 1 and CODE_PATTERN.fullmatch(code) and any(c.isdigit() for c in code):
                self.register(code, "")
            else:
                self.say(HELP)
            return

        command = parts[0][1:].split("@", 1)[0].lower()
        query = parts[1] if len(parts) > 1 else ""

        if command in ("start", "ajuda"):
            self.say(HELP)
            return
        if command == "lista":
            self.show_list()
            return
        if command not in COMMANDS:
            self.say(HELP)
            return
        if command == "acompanhar":
            registration = query.split(maxsplit=1)
            if not registration or not CODE_PATTERN.fullmatch(registration[0].upper()):
                self.say("Use /acompanhar CÓDIGO Nome opcional para cadastrar a encomenda.")
                return
            label = " ".join(registration[1].split())[:70] if len(registration) > 1 else ""
            self.register(registration[0].upper(), label)
            return

        if not query:
            self.say(f"Use /{command} com o nome cadastrado ou o código de rastreio.")
            return
        package = self.store.package(query.upper())
        if not package:
            name = normalize_name(query)
            matches = [item for item in self.store.packages() if name and normalize_name(item["label"]) == name]
            if len(matches) != 1:
                if matches:
                    self.say("Encontrei mais de uma encomenda com esse nome. Use o código que aparece em /lista.")
                else:
                    self.say("Encomenda não encontrada. Confira o nome cadastrado ou o código em /lista.")
                return
            package = matches[0]
        code = package["code"]
        if command == "status":
            self.show_status(package)
            return
        if package["state"] == "delivered":
            self.say(f"{code} já consta como entregue. Use /status {code} para ver o histórico.")
            return
        if command == "pausar":
            self.store.set_state(code, "paused")
            self.say(f"⏸ Acompanhamento pausado para {code}.")
            return
        if command == "retomar":
            self.store.set_state(code, "active")
            self.say(f"▶️ Acompanhamento retomado para {code}.")
            self.check(self.store.package(code))
            return
        if package["state"] == "paused":
            self.say(f"{code} está pausado. Use /retomar {code} para voltar a consultar.")
            return
        if self.check(package):
            self.show_status(self.store.package(code))
        else:
            self.say("O Ship24 está indisponível agora. Tente novamente em instantes.")

    def run(self):
        next_check = 0
        next_retry = 0
        failed_checks = set()
        poll_retry = 0
        while True:
            now = time.time()
            if now >= next_check or (failed_checks and now >= next_retry):
                packages = self.store.packages(active_only=True)
                if now >= next_check:
                    next_check = now + CHECK_INTERVAL
                else:
                    packages = [package for package in packages if package["code"] in failed_checks]
                failed_checks = {package["code"] for package in packages if not self.check(package)}
                next_retry = time.time() + CHECK_RETRY_INTERVAL
            self.deliver()

            try:
                offset = self.store.offset(self.config.bot_id)
                updates = self.telegram.updates(offset, POLL_TIMEOUT)
            except ServiceError as exc:
                poll_retry = max(exc.retry_after, min(60, max(5, poll_retry * 2)))
                LOG.warning("Falha ao ler comandos; nova tentativa em %ss: %s", poll_retry, exc)
                time.sleep(poll_retry)
                continue

            poll_retry = 0
            for update in updates:
                message = owner_message(update, self.config.chat_id)
                if message:
                    try:
                        self.handle(message)
                    except ServiceError as exc:
                        LOG.warning("Falha ao responder a um comando: %s", exc)
                self.store.save_offset(self.config.bot_id, update["update_id"] + 1)
