import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener


class ServiceError(Exception):
    def __init__(self, service, status=None, code=None, retry_after=0):
        self.status = status
        self.code = code
        self.retry_after = retry_after
        detail = code or (f"HTTP {status}" if status else "conexão indisponível")
        super().__init__(f"{service} ({detail})")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def error_code(value):
    if isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,60}", value):
        return value
    return None


def request_json(service, url, *, payload=None, token=None, timeout=15):
    headers = {"Accept": "application/json"}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        request = Request(url, data=body, headers=headers)
        with build_opener(NoRedirect).open(request, timeout=timeout) as response:
            result = json.load(response)
    except HTTPError as exc:
        with exc:
            try:
                data = json.load(exc)
                if not isinstance(data, dict):
                    data = {}
            except (ValueError, OSError):
                data = {}
        errors = data.get("errors") or [data.get("error")]
        first = errors[0] if isinstance(errors, list) and errors else None
        code = error_code(first.get("code")) if isinstance(first, dict) else None
        parameters = data.get("parameters")
        retry = parameters.get("retry_after") if isinstance(parameters, dict) else None
        raise ServiceError(service, exc.code, code, retry if isinstance(retry, int) else 0) from None
    except (URLError, OSError):
        raise ServiceError(service) from None
    except ValueError:
        raise ServiceError(service, code="resposta_invalida") from None

    if not isinstance(result, dict):
        raise ServiceError(service, code="resposta_invalida")
    return result


class Telegram:
    def __init__(self, token):
        self.base = f"https://api.telegram.org/bot{token}"

    def call(self, method, parameters=None, *, timeout=15):
        response = request_json(
            "Telegram", f"{self.base}/{method}", payload=parameters, timeout=timeout
        )
        if response.get("ok") is not True or "result" not in response:
            raise ServiceError("Telegram", code="resposta_invalida")
        return response["result"]

    def updates(self, offset, timeout=30):
        updates = self.call("getUpdates", {
            "offset": offset,
            "timeout": timeout,
            "allowed_updates": ["message"],
        }, timeout=timeout + 10)
        if not isinstance(updates, list):
            raise ServiceError("Telegram", code="resposta_invalida")
        return updates

    def send(self, chat_id, text):
        self.call("sendMessage", {"chat_id": chat_id, "text": text})


@dataclass(frozen=True)
class TrackingEvent:
    key: str
    description: str
    location: str
    occurred: str

    @classmethod
    def from_ship24(cls, raw):
        description = str(raw.get("status") or "Movimentação registrada").strip()
        location = str(raw.get("location") or "").strip()
        occurred = str(raw.get("occurrenceDatetime") or raw.get("datetime") or "")
        if raw.get("hasNoTime"):
            occurred = occurred[:10]
        key = raw.get("eventId")
        if not key:
            parts = (occurred, description, location, raw.get("courierCode"))
            key = hashlib.sha256(json.dumps(parts).encode()).hexdigest()
        return cls(str(key), description, location, occurred)


@dataclass(frozen=True)
class TrackingSnapshot:
    milestone: str
    events: tuple[TrackingEvent, ...]


class Ship24:
    base = "https://api.ship24.com/public/v1"

    def __init__(self, key):
        self.key = key

    def call(self, path, *, payload=None):
        result = request_json("Ship24", f"{self.base}{path}", payload=payload, token=self.key)
        data = result.get("data")
        if not isinstance(data, dict):
            raise ServiceError("Ship24", code="resposta_invalida")
        return data

    def check_key(self):
        self.call("/trackers?limit=1")

    def register(self, code):
        # Ship24 returns the existing tracker when the payload is identical.
        data = self.call("/trackers", payload={"trackingNumber": code})
        tracker = data.get("tracker")
        if not isinstance(tracker, dict) or not isinstance(tracker.get("trackerId"), str):
            raise ServiceError("Ship24", code="resposta_invalida")
        return tracker["trackerId"]

    def snapshot(self, tracker_id):
        data = self.call(f"/trackers/{quote(tracker_id, safe='')}/results")
        trackings = data.get("trackings")
        if trackings == []:
            return TrackingSnapshot("pending", ())
        try:
            tracking, = trackings
            shipment = tracking.get("shipment") or {}
            milestone = shipment.get("statusMilestone") or "pending"
            events = tracking.get("events") or []
            # Ship24 uses order to break ties between simultaneous events.
            events = sorted(events, key=lambda event: (
                event.get("datetime") or event.get("occurrenceDatetime") or "",
                event.get("order") if isinstance(event.get("order"), int) else -1,
            ))
            return TrackingSnapshot(milestone, tuple(map(TrackingEvent.from_ship24, events)))
        except (AttributeError, TypeError, ValueError):
            raise ServiceError("Ship24", code="resposta_invalida") from None


def format_date(occurred):
    if not occurred:
        return ""
    try:
        if len(occurred) == 10:
            return datetime.strptime(occurred, "%Y-%m-%d").strftime("%d/%m/%Y")
        return datetime.fromisoformat(occurred.replace("Z", "+00:00")).strftime("%d/%m/%Y às %H:%M")
    except ValueError:
        return occurred
