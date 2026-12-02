import argparse
import fcntl
import getpass
import json
import logging
import os
import plistlib
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import zipapp
from dataclasses import asdict, dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .bot import Bot, COMMANDS, owner_message
from .services import ServiceError, Ship24, Telegram
from .store import Store


DATA_DIR = Path.home() / "Library" / "Application Support" / "Rastreio Local"
CONFIG = DATA_DIR / "config.json"
ARCHIVE = DATA_DIR / "rastreio.pyz"
LABEL = "local.rastreio.telegram"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
LOG_PATH = DATA_DIR / "rastreio.log"
ERROR_LOG = DATA_DIR / "launchd.log"


@dataclass(frozen=True)
class Config:
    telegram_token: str
    ship24_key: str
    chat_id: int
    bot_id: int


def read_config():
    return Config(**json.loads(CONFIG.read_text(encoding="utf-8")))


def atomic_write(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            out.write(content)
            out.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def launchctl(action, *args):
    return subprocess.run(
        ["/bin/launchctl", action, *map(str, args)], capture_output=True, text=True
    )


def domain():
    return f"gui/{os.getuid()}"


def service_info():
    return launchctl("print", f"{domain()}/{LABEL}")


def check_launchctl(result):
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "O macOS recusou a operação no launchd.")


def start_agent():
    if not (CONFIG.is_file() and ARCHIVE.is_file() and PLIST.is_file()):
        raise RuntimeError("Execute ./rastreio instalar para configurar o serviço.")
    if service_info().returncode:
        check_launchctl(launchctl("bootstrap", domain(), PLIST))


def stop_agent():
    if service_info().returncode == 0:
        check_launchctl(launchctl("bootout", f"{domain()}/{LABEL}"))


def pair_chat(telegram, username):
    nonce = secrets.token_hex(12)
    command = f"/start {nonce}"
    print(f"Abra https://t.me/{username}?start={nonce} no Telegram e toque em Iniciar.")
    print(f"Se o link abrir apenas a conversa, envie {command}")
    deadline = time.monotonic() + 180
    offset = 0
    while time.monotonic() < deadline:
        for update in telegram.updates(offset, timeout=10):
            offset = update["update_id"] + 1
            chat_id = update.get("message", {}).get("chat", {}).get("id")
            if isinstance(chat_id, int) and owner_message(update, chat_id) == command:
                return chat_id
    raise RuntimeError("O pareamento expirou. Execute ./rastreio instalar para tentar novamente.")


def build_archive(directory):
    source = directory / "source"
    shutil.copytree(
        Path(__file__).parent, source / "rastreio_local",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    archive = directory / "rastreio.pyz"
    zipapp.create_archive(source, archive, main="rastreio_local.cli:main")
    return archive


def set_menu(telegram, chat_id):
    telegram.call("setMyCommands", {
        "commands": [{"command": name, "description": text} for name, text in COMMANDS.items()],
        "scope": {"type": "chat", "chat_id": chat_id},
    })


def install():
    old_config = read_config() if CONFIG.is_file() else None
    if old_config:
        print("Pressione Enter para manter uma credencial já configurada.")
    token = getpass.getpass("Token do bot do Telegram > ").strip()
    key = getpass.getpass("Chave da API do Ship24 > ").strip()
    if old_config:
        token = token or old_config.telegram_token
        key = key or old_config.ship24_key
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) or not key:
        raise RuntimeError("Informe um token do BotFather e uma chave da API do Ship24.")

    telegram = Telegram(token)
    bot = telegram.call("getMe")
    Ship24(key).check_key()
    chat_id = old_config.chat_id if old_config and old_config.bot_id == bot["id"] else None
    if chat_id is None:
        chat_id = pair_chat(telegram, bot["username"])
    config = Config(token, key, chat_id, bot["id"])

    DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    DATA_DIR.chmod(0o700)
    python = os.environ.get("RASTREIO_PYTHON_BIN", sys.executable)
    agent = {
        "Label": LABEL,
        "ProgramArguments": [python, str(ARCHIVE), "executar"],
        "WorkingDirectory": str(DATA_DIR),
        "KeepAlive": True,
        "ThrottleInterval": 30,
        "StandardErrorPath": str(ERROR_LOG),
        "StandardOutPath": str(ERROR_LOG),
    }

    with tempfile.TemporaryDirectory(dir=DATA_DIR) as temp:
        archive = build_archive(Path(temp))
        stop_agent()
        archive.replace(ARCHIVE)
        atomic_write(CONFIG, json.dumps(asdict(config)).encode())
        atomic_write(PLIST, plistlib.dumps(agent))
    start_agent()

    try:
        set_menu(telegram, chat_id)
        telegram.send(chat_id, "✅ Rastreio Local ativado. Envie um código de rastreio para começar.")
    except ServiceError as exc:
        print(f"Serviço iniciado. O Telegram não confirmou a mensagem de ativação ({exc}).")
    print(f"Rastreio Local está configurado para iniciar no login. Bot @{bot['username']}.")


def update():
    if not (CONFIG.is_file() and PLIST.is_file()):
        raise RuntimeError("Execute ./rastreio instalar para configurar o serviço.")
    config = read_config()
    with tempfile.TemporaryDirectory(dir=DATA_DIR) as temp:
        build_archive(Path(temp)).replace(ARCHIVE)
    if service_info().returncode == 0:
        check_launchctl(launchctl("kickstart", "-k", f"{domain()}/{LABEL}"))
    try:
        set_menu(Telegram(config.telegram_token), config.chat_id)
    except ServiceError as exc:
        print(f"O Telegram não confirmou a atualização do menu ({exc}).")
    print("Rastreio Local atualizado.")
    show_agent_status()


def execute():
    config = read_config()
    with (DATA_DIR / "process.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Já existe uma instância do Rastreio Local em execução.") from None
        handler = RotatingFileHandler(LOG_PATH, maxBytes=128_000, backupCount=1, encoding="utf-8")
        logging.basicConfig(
            level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(message)s",
        )
        logging.info("Rastreio Local iniciado")
        store = Store(DATA_DIR / "rastreio.sqlite3")
        try:
            Bot(config, store, Telegram(config.telegram_token), Ship24(config.ship24_key)).run()
        finally:
            store.close()


def show_agent_status():
    result = service_info()
    if result.returncode:
        print("Rastreio Local está parado." if PLIST.is_file() else "Rastreio Local ainda não foi instalado.")
    else:
        state = re.search(r"^\s*state = (.+)$", result.stdout, re.MULTILINE)
        if state and state[1] == "running":
            print("Rastreio Local está em execução.")
        else:
            print("Rastreio Local está carregado no macOS e aguarda execução.")
    if LOG_PATH.exists():
        print(f"Registro de atividade em {LOG_PATH}")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog="./rastreio", description="Rastreie encomendas no Mac e receba avisos no Telegram.")
    parser.add_argument("ação", choices=["instalar", "atualizar", "iniciar", "parar", "status", "executar"])
    args = vars(parser.parse_args())
    action = args["ação"]
    try:
        if action == "instalar":
            install()
        elif action == "atualizar":
            update()
        elif action == "iniciar":
            start_agent()
            show_agent_status()
        elif action == "parar":
            stop_agent()
            print("Rastreio Local parado.")
        elif action == "status":
            show_agent_status()
        else:
            execute()
    except (OSError, RuntimeError, ServiceError, EOFError) as exc:
        print(f"Rastreio Local — {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
