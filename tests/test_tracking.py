import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from rastreio_local.bot import Bot, owner_message
from rastreio_local.services import ServiceError, Ship24, TrackingEvent, TrackingSnapshot, format_date
from rastreio_local.store import Store


CODE = "AB123456789BR"
POSTED = TrackingEvent("first", "Objeto postado", "São Paulo", "2026-11-01T12:00:00")
MOVING = TrackingEvent("second", "Objeto em transferência", "", "2026-11-02T08:00:00")
DELIVERED = TrackingEvent("third", "Objeto entregue", "", "2026-11-03T15:00:00")


class TrackingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "rastreio.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(lambda: self.store.close())
        self.telegram = Mock()
        self.ship24 = Mock()
        self.ship24.register.return_value = "tracker-id"
        self.config = SimpleNamespace(chat_id=123, bot_id=456)
        self.bot = Bot(self.config, self.store, self.telegram, self.ship24)

    def check(self, milestone, *events):
        self.ship24.snapshot.return_value = TrackingSnapshot(milestone, events)
        self.bot.check(self.store.package(CODE))

    def messages(self):
        return [call.args[1] for call in self.telegram.send.call_args_list]

    def test_register_lowercase_and_do_not_register_twice(self):
        self.ship24.snapshot.return_value = TrackingSnapshot("pending", ())
        self.bot.handle(f"/acompanhar {CODE.lower()} Presente de aniversário")
        self.bot.handle(CODE)
        self.ship24.register.assert_called_once_with(CODE)
        self.assertEqual(self.store.package(CODE)["label"], "Presente de aniversário")

    def test_check_accepts_a_multiword_name_already_saved_in_sqlite(self):
        self.store.add(CODE, "Livro da Lía", "tracker-id")
        self.ship24.snapshot.return_value = TrackingSnapshot("info_received", (POSTED,))
        self.bot.handle("/checar livro  DA lia")
        self.ship24.snapshot.assert_called_once_with("tracker-id")
        self.assertIn("Livro da Lía", self.messages()[0])
        self.assertIn("São Paulo", self.messages()[0])

    def test_duplicate_name_asks_for_the_tracking_code(self):
        self.store.add(CODE, "Livro de Exemplo", "tracker-id")
        self.store.add("BR987654321XX", "Livro de Exemplo", "other-id")
        self.bot.handle("/checar Livro de Exemplo")
        self.assertIn("mais de uma encomenda", self.messages()[0])
        self.ship24.snapshot.assert_not_called()

    def test_list_shows_the_most_recent_event_with_a_location(self):
        self.store.add(CODE, "Livro de Exemplo", "tracker-id")
        self.check("in_transit", POSTED, MOVING)
        self.bot.handle("/lista")
        self.assertIn("📍 São Paulo · 01/11/2026 às 12:00", self.messages()[0])

    def test_initial_history_sends_only_latest_then_reports_new_event(self):
        self.store.add(CODE, "", "tracker-id")
        self.check("in_transit", POSTED, MOVING)
        self.bot.deliver()
        self.assertEqual(len(self.messages()), 1)
        self.assertIn(MOVING.description, self.messages()[0])
        self.assertNotIn(POSTED.description, self.messages()[0])
        self.assertEqual(len(self.store.history(CODE)), 2)

        self.check("delivered", POSTED, MOVING, DELIVERED)
        self.bot.deliver()
        self.bot.deliver()
        self.assertEqual(len(self.messages()), 2)
        self.assertIn(DELIVERED.description, self.messages()[1])
        self.assertEqual(self.store.packages(active_only=True), [])

    def test_pending_notification_survives_telegram_failure_and_restart(self):
        self.store.add(CODE, "", "tracker-id")
        self.check("pending")
        self.check("in_transit", POSTED, MOVING)
        self.telegram.send.side_effect = ServiceError("Telegram", 503)
        with self.assertLogs("rastreio_local.bot", level="WARNING"):
            self.bot.deliver()
        self.assertEqual(len(self.store.pending()), 2)
        self.store.close()

        self.store = Store(self.path)
        self.telegram.reset_mock(side_effect=True)
        restarted = Bot(self.config, self.store, self.telegram, self.ship24)
        restarted.deliver()
        self.assertEqual(len(self.messages()), 1)
        self.assertIn(POSTED.description, self.messages()[0])
        self.assertIn(MOVING.description, self.messages()[0])
        self.assertFalse(self.store.pending())

    def test_paused_notifications_resume(self):
        self.store.add(CODE, "Presente", "tracker-id")
        self.check("info_received", POSTED)
        self.bot.handle(f"/pausar {CODE}")
        self.telegram.reset_mock()
        self.bot.deliver()
        self.telegram.send.assert_not_called()

        self.ship24.snapshot.return_value = TrackingSnapshot("in_transit", (POSTED, MOVING))
        self.bot.handle(f"/retomar {CODE}")
        self.bot.deliver()
        self.assertIn(MOVING.description, self.messages()[-1])
        self.assertEqual(len(self.store.pending()), 0)

    def test_snapshot_failure_keeps_previous_tracking_data(self):
        self.store.add(CODE, "", "tracker-id")
        self.check("info_received", POSTED)
        self.ship24.snapshot.side_effect = ServiceError("Ship24", 503)
        with self.assertLogs("rastreio_local.bot", level="WARNING"):
            self.assertFalse(self.bot.check(self.store.package(CODE)))
        package = self.store.package(CODE)
        self.assertEqual(package["milestone"], "info_received")
        self.assertEqual(package["last_error"], "Ship24 (HTTP 503)")

    def test_only_the_paired_private_chat_can_send_commands(self):
        message = {"message": {"chat": {"type": "private", "id": 123}, "text": "/lista"}}
        self.assertEqual(owner_message(message, 123), "/lista")
        self.assertIsNone(owner_message(message, 789))
        message["message"]["chat"]["type"] = "group"
        self.assertIsNone(owner_message(message, 123))

    def test_offset_survives_restart_and_expires_after_inactivity(self):
        self.store.save_offset(self.config.bot_id, 500)
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.offset(self.config.bot_id), 500)
        with patch("rastreio_local.store.time.time", return_value=4_000_000_000):
            self.assertEqual(self.store.offset(self.config.bot_id), 0)


class Ship24Tests(unittest.TestCase):
    @patch("rastreio_local.services.request_json")
    def test_uses_registered_tracker_and_sorts_documented_events(self, request):
        request.side_effect = [
            {"data": {"tracker": {"trackerId": "tracker-id"}}},
            {"data": {"trackings": [{
                "shipment": {"statusMilestone": "delivered"},
                "events": [
                    {"eventId": "two", "order": 2, "status": "Entregue",
                     "occurrenceDatetime": "2026-11-02T12:00:00"},
                    {"eventId": "one", "order": 1, "status": "Postado",
                     "occurrenceDatetime": "2026-11-01T23:00:00", "hasNoTime": True},
                ],
            }]}},
        ]
        ship24 = Ship24("test-key")
        tracker_id = ship24.register(CODE)
        snapshot = ship24.snapshot(tracker_id)
        self.assertEqual(snapshot.milestone, "delivered")
        self.assertEqual([event.key for event in snapshot.events], ["one", "two"])
        self.assertEqual(format_date(snapshot.events[0].occurred), "01/11/2026")
        self.assertEqual(request.call_args_list[0].kwargs["payload"], {"trackingNumber": CODE})
        self.assertTrue(request.call_args_list[1].args[1].endswith("/trackers/tracker-id/results"))
