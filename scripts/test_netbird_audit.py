"""Exercise the audit watcher with fake API payloads, no NetBird needed."""

from contextlib import redirect_stdout
from datetime import date
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock


MODULE = Path(__file__).resolve().parents[1] / "ansible/roles/netbird_audit/files/netbird-audit.py"
SPEC = importlib.util.spec_from_file_location("netbird_audit", MODULE)
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)
TODAY = date(2026, 12, 19)


def event(event_id, code="policy.update", initiator="user-tim", target="target-1", minute=0):
    return {
        "id": str(event_id), "activity_code": code, "activity": "ignored",
        "timestamp": f"2026-12-19T10:{minute:02d}:00+01:00",
        "initiator_id": initiator, "initiator_email": "someone@example.test",
        "initiator_name": "Someone", "target_id": target, "meta": {"ip": "192.0.2.1"},
    }


def config(**overrides):
    env = {
        "NETBIRD_AUDIT_HOSTNAME": "nb.example.test", "NETBIRD_AUDIT_ADDRESS": "192.0.2.10",
        "NETBIRD_AUDIT_TIMEOUT": "15", "NETBIRD_AUDIT_MAX_BYTES": "1000000",
        "NETBIRD_AUDIT_BATCH_SIZE": "100", "NETBIRD_AUDIT_KNOWN_INITIATORS": "user-tim",
        "NETBIRD_AUDIT_LOGIN_CODES": "dashboard.login user.peer.login",
        "NETBIRD_AUDIT_TOKEN_EXPIRES": "2027-01-18",
    }
    env.update(overrides)
    return audit.read_config(env)


class Watcher(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.checkpoint = Path(self.tmp.name) / "checkpoint.json"

    def tearDown(self):
        self.tmp.cleanup()

    def poll(self, payload, cfg=None):
        """one poll against a fake api, returns the json lines"""
        events = audit.parse_events(json.dumps(payload).encode())
        out = io.StringIO()
        with mock.patch.object(audit, "fetch_events", return_value=events), redirect_stdout(out):
            audit.poll(cfg or config(), b"token", self.checkpoint, TODAY)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def run_main(self, payload):
        """main() with the tamper handling, returns (lines, exit message)"""
        events = audit.parse_events(json.dumps(payload).encode())
        creds = Path(self.tmp.name) / "creds"
        creds.mkdir(exist_ok=True)
        (creds / "netbird_audit_token").write_text("token\n")
        env = {
            "NETBIRD_AUDIT_HOSTNAME": "nb.example.test", "NETBIRD_AUDIT_ADDRESS": "192.0.2.10",
            "NETBIRD_AUDIT_TIMEOUT": "15", "NETBIRD_AUDIT_MAX_BYTES": "1000000",
            "NETBIRD_AUDIT_BATCH_SIZE": "100",
            "CREDENTIALS_DIRECTORY": str(creds), "STATE_DIRECTORY": self.tmp.name,
        }
        out = io.StringIO()
        with mock.patch.object(audit, "fetch_events", return_value=events), \
                mock.patch.dict(audit.os.environ, env, clear=True), redirect_stdout(out), \
                self.assertRaises(SystemExit) as exit_:
            audit.main()
            raise SystemExit(None)
        return [json.loads(line) for line in out.getvalue().splitlines()], exit_.exception.code

    def test_first_poll_backfills_every_code(self):
        lines = self.poll([event(1, "dns.setting.disabled.management.group.add"), event(2, "dashboard.login")])
        events, beat = lines[:-1], lines[-1]
        self.assertEqual([e["event_id"] for e in events], [1, 2])
        self.assertTrue(all(e["backfill"] for e in events))
        self.assertEqual(beat, {"heartbeat": True, "last_id": 2, "token_days_left": 30})

    def test_cursor_only_new_events(self):
        self.poll([event(1), event(2)])
        lines = self.poll([event(1), event(2), event(3, minute=1)])
        self.assertEqual([e["event_id"] for e in lines[:-1]], [3])
        self.assertFalse(lines[0]["backfill"])
        self.assertEqual(lines[-1]["last_id"], 3)

    def test_batch_size_resumes(self):
        payload = [event(i) for i in range(1, 6)]
        first = self.poll(payload, config(NETBIRD_AUDIT_BATCH_SIZE="2"))
        second = self.poll(payload, config(NETBIRD_AUDIT_BATCH_SIZE="2"))
        self.assertEqual([e["event_id"] for e in first[:-1]], [1, 2])
        self.assertEqual([e["event_id"] for e in second[:-1]], [3, 4])
        self.assertTrue(second[0]["backfill"])

    def test_event_fields_class_and_known(self):
        self.poll([event(1)])
        lines = self.poll([event(1), event(2, "dashboard.login", minute=1),
                           event(3, "setupkey.add", initiator="user-other", minute=2),
                           event(4, "peer.login.expire", initiator="", target="", minute=3)])
        two, three, four = lines[:3]
        self.assertEqual(set(two), {"event_id", "activity_code", "event_time", "backfill",
                                    "initiator_id", "target_id", "class", "initiator_known"})
        self.assertEqual((two["class"], two["initiator_known"]), ("login", True))
        self.assertEqual((three["class"], three["initiator_known"]), ("change", False))
        self.assertEqual(three["initiator_id"], "user-other")
        self.assertEqual(three["event_time"], "2026-12-19T09:02:00+00:00")
        self.assertEqual((four["class"], four["initiator_id"], four["initiator_known"]), ("change", "", False))

    def test_no_meta_email_or_ip(self):
        text = json.dumps(self.poll([event(1)]))
        for leak in ("example.test", "192.0.2.1", "Someone", "meta", "ignored"):
            self.assertNotIn(leak, text)

    def test_tamper_history_gone(self):
        self.poll([event(5), event(6)])
        lines, code = self.run_main([event(10), event(11)])
        self.assertEqual(lines, [{"tamper": True, "reason": "audit history no longer overlaps checkpoint"}])
        self.assertEqual(code, "audit history no longer overlaps checkpoint")

    def test_tamper_event_changed(self):
        self.poll([event(1), event(2)])
        lines, code = self.run_main([event(1), event(2, minute=9)])
        self.assertEqual(lines, [{"tamper": True, "reason": "audit event at checkpoint changed"}])
        self.assertTrue(code)

    def test_main_heartbeat_without_expiry(self):
        lines, code = self.run_main([event(1)])
        self.assertIsNone(code)
        self.assertEqual(lines[-1], {"heartbeat": True, "last_id": 1, "token_days_left": None})

    def test_reset_backfills_again(self):
        self.poll([event(1), event(2)])
        self.checkpoint.unlink()  # what netbird_audit_reset does
        lines = self.poll([event(7), event(8)])
        self.assertEqual([e["event_id"] for e in lines[:-1]], [7, 8])
        self.assertTrue(all(e["backfill"] for e in lines[:-1]))

    def test_empty_history_heartbeat(self):
        self.assertEqual(self.poll([]), [{"heartbeat": True, "last_id": 0, "token_days_left": 30}])

    def test_invalid_payload(self):
        with self.assertRaises(ValueError):
            audit.parse_events(b'[{"id": "1", "activity_code": 3, "timestamp": "2026-12-19T10:00:00Z"}]')
        with self.assertRaises(ValueError):
            audit.parse_events(json.dumps([event(1), event(1)]).encode())


if __name__ == "__main__":
    unittest.main()
