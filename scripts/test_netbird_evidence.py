"""Exercise the evidence lifecycle without connecting to Proxmox."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest


MODULE = Path(__file__).resolve().parents[1] / "ansible/playbooks/files/netbird-evidence.py"
SPEC = importlib.util.spec_from_file_location("netbird_evidence", MODULE)
evidence = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evidence)
RAM_BYTES = bytes(range(256)) * 8192


class Fixture(evidence.Evidence):
    def __init__(self, path, incident, shared):
        args = argparse.Namespace(
            incident=incident, start="2026-01-01T10:00:00Z", end="2026-01-01T10:10:00Z",
            root=str(path), collector="pve-3", nodes='{"pve-2":"example.test"}',
            known_hosts="/unused", vmid=250, ctid=301, loki="http://example.test",
        )
        super().__init__(args)
        self.shared = shared
        Path(self.directory).mkdir(mode=0o700, exist_ok=True)

    def collector(self, *command):
        return command

    def ct(self, *command, **kwargs):
        if command[:3] == ("curl", "--fail", "--silent"):
            query_range = [value for value in command if value.startswith(("start=", "end="))]
            start, end = [int(value.split("=")[1]) for value in query_range]
            rows = evidence.LOKI_LIMIT if self.shared.get("split") and end - start == self.window[1] - self.window[0] else 0
            payload = {"status": "success", "data": {"resultType": "streams", "result": [{"values": [[]] * rows}]}}
            return argparse.Namespace(stdout=json.dumps(payload).encode())
        return super().ct(*command, **kwargs)

    def vm_node(self):
        return "pve-2"

    def idle(self, node):
        return {}

    def check_snapshot_capacity(self, node):
        pass

    def wait_snapshot(self, node):
        if self.snapshot not in self.shared["snapshots"]:
            raise evidence.EvidenceError("Missing test snapshot")
        return self.snapshot_config(node)

    def snapshot_config(self, node):
        return {"vmstate": self.volume, "snaptime": "1797604282"}

    def ssh(self, node, *command):
        match command[0]:
            case "systemd-run":
                self.shared["started"].append(self.snapshot)
                self.shared["snapshots"].add(self.snapshot)
                return ("true",)
            case "pvesm" if command[1] == "path":
                return ("printf", "%s\n", "/unused")
            case "blockdev":
                return ("printf", "%s\n", str(len(RAM_BYTES) - evidence.STREAM_HEADER_BYTES))
            case "timeout":
                self.shared["streams"] += 1
                if self.shared.pop("interrupt", False):
                    return ("sh", "-c", 'head -c 1024 "$1"; exit 1', "partial", self.shared["fixture"])
                return ("cat", self.shared["fixture"])
            case "pvesh":
                snapshots = [{"name": snap} for snap in sorted(self.shared["snapshots"])]
                return ("printf", "%s\n", json.dumps(snapshots))
            case "qm" if command[1] == "delsnapshot":
                self.shared["deletions"] += 1
                self.archive_digest(f"{self.directory}/ram.raw+size", len(RAM_BYTES))
                if self.shared.pop("cleanup_failure", False):
                    return ("false",)
                self.shared["snapshots"].remove(self.snapshot)
                return ("true",)
            case "lvs":
                return ("printf", "%s\n", self.volume if self.snapshot in self.shared["snapshots"] else "")
            case _:
                raise AssertionError(command)

    def archive_digest(self, path, expected_bytes):
        artifact = Path(path)
        assert artifact.stat().st_size == expected_bytes
        assert artifact.stat().st_mode & 0o777 == 0o600
        assert artifact.stat().st_uid == os.getuid()
        return hashlib.sha256(artifact.read_bytes()).hexdigest()


class EvidenceLifecycle(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        fixture = self.root / "source.raw"
        fixture.write_bytes(RAM_BYTES)
        self.shared = {"fixture": str(fixture), "snapshots": set(), "started": [],
                       "streams": 0, "deletions": 0}

    def job(self, incident="incident-a"):
        return Fixture(self.root, incident, self.shared)

    def test_interrupted_transfer_reuses_snapshot(self):
        self.shared["interrupt"] = True
        with self.assertRaisesRegex(evidence.EvidenceError, "export or receiver failed"):
            self.job().ram()
        self.assertEqual(self.shared["deletions"], 0)
        self.assertFalse((self.root / "incident-a/.ram.raw+size.part").exists())
        self.job().ram()
        self.assertEqual(len(self.shared["started"]), 1)
        self.assertEqual(self.shared["streams"], 2)
        self.assertEqual(self.shared["deletions"], 1)

    def test_verified_transfer_retries_only_cleanup(self):
        self.shared["cleanup_failure"] = True
        with self.assertRaises(evidence.EvidenceError):
            self.job().ram()
        self.job().ram()
        self.job().ram()
        self.assertEqual(len(self.shared["started"]), 1)
        self.assertEqual(self.shared["streams"], 1)
        self.assertEqual(self.shared["deletions"], 2)
        self.assertEqual((self.root / "incident-a/ram.raw+size").read_bytes(), RAM_BYTES)
        self.assertEqual(self.job().read_json(self.job().receipt)["phase"], "complete")
        self.assertIn(hashlib.sha256(RAM_BYTES).hexdigest(),
                      (self.root / "incident-a/SHA256SUMS").read_text())

    def test_bad_archive_never_deletes_the_source(self):
        first = self.job()
        first.archive_digest = lambda path, size: "wrong"
        with self.assertRaisesRegex(evidence.EvidenceError, "checksum verification"):
            first.ram()
        self.assertIn(first.snapshot, self.shared["snapshots"])
        self.assertEqual(self.shared["deletions"], 0)
        self.assertFalse((Path(first.directory) / "ram.raw+size").exists())

    def test_repeated_and_distinct_incidents_are_blocked_while_transfer_runs(self):
        ready, resume = threading.Event(), threading.Event()
        first = self.job()
        transfer = first.transfer

        def held_transfer(*args):
            ready.set()
            if not resume.wait(20):
                raise AssertionError("Test did not release its transfer")
            return transfer(*args)

        first.transfer = held_transfer
        with ThreadPoolExecutor() as threads:
            owner = threads.submit(first.ram)
            try:
                self.assertTrue(ready.wait(20))
                for incident in ("incident-a", "incident-b"):
                    blocked = self.job(incident)
                    blocked.logs()
                    self.assertTrue((Path(blocked.directory) / "logs.json").exists())
                    with self.assertRaisesRegex(evidence.EvidenceError, "holds"):
                        blocked.ram()
            finally:
                resume.set()
            owner.result(timeout=20)
        self.assertEqual(len(self.shared["started"]), 1)
        self.assertEqual(self.shared["streams"], 1)

    def test_split_loki_windows_share_an_exclusive_boundary(self):
        self.shared["split"] = True
        job = self.job()
        job.logs()
        manifest = job.read_json(f"{job.directory}/logs.json")
        self.assertEqual(len(manifest["files"]), 6)
        for index in range(0, 6, 2):
            earlier, later = manifest["files"][index:index + 2]
            self.assertEqual(earlier["start_ns"], job.window[0])
            self.assertEqual(earlier["end_exclusive_ns"], later["start_ns"])
            self.assertEqual(later["end_exclusive_ns"], job.window[1])


if __name__ == "__main__":
    unittest.main()
