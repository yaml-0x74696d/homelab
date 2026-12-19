"""Exercise the evidence job without connecting to Proxmox."""

import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock


MODULE = Path(__file__).resolve().parents[1] / "ansible/playbooks/files/netbird-evidence.py"
SPEC = importlib.util.spec_from_file_location("netbird_evidence", MODULE)
evidence = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evidence)
LOADED_UNIT = "LoadState=loaded\nActiveState=active\nSubState=exited\nResult=success\n"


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
            self.shared["calls"].append("loki")
            query_range = [value for value in command if value.startswith(("start=", "end="))]
            start, end = [int(value.split("=")[1]) for value in query_range]
            rows = evidence.LOKI_LIMIT if self.shared.get("split") and end - start == self.window[1] - self.window[0] else 0
            payload = {"status": "success", "data": {"resultType": "streams", "result": [{"values": [[]] * rows}]}}
            return argparse.Namespace(stdout=json.dumps(payload).encode())
        return super().ct(*command, **kwargs)

    def vm_node(self):
        return "pve-2", self.shared.get("status", "running")

    def idle(self, node):
        return {}

    def check_snapshot_capacity(self, node):
        pass

    def snapshot_config(self, node):
        if self.snapshot not in self.shared["snapshots"]:
            raise evidence.EvidenceError("no such snapshot")
        return {"vmstate": self.volume, "snaptime": "1797604282"}

    def ssh(self, node, *command):
        match command[:2]:
            case ("systemd-run", _):
                self.shared["calls"].append("snapshot")
                self.shared["started"].append(command)
                self.shared["snapshots"].add(self.snapshot)
                return ("true",)
            case ("systemctl", "show"):
                return ("printf", "%s", self.shared.get("unit", LOADED_UNIT))
            case ("systemctl", verb):
                self.shared["calls"].append(verb)
                return ("true",)
            case ("pvesh", _):
                snapshots = [{"name": snap} for snap in sorted(self.shared["snapshots"])]
                return ("printf", "%s\n", json.dumps(snapshots))
            case _:
                raise AssertionError(command)


class EvidenceJob(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.shared = {"snapshots": set(), "started": [], "calls": []}

    def job(self, incident="incident-a"):
        return Fixture(self.root, incident, self.shared)

    def run_job(self, job=None):
        job = job or self.job()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            failed = evidence.collect(job)
        return job, failed, out.getvalue(), err.getvalue()

    def test_snapshot_first_and_kept_on_the_node(self):
        job, failed, out, _ = self.run_job()
        self.assertEqual(failed, 0)
        self.assertEqual(self.shared["calls"][0], "snapshot")
        self.assertIn("loki", self.shared["calls"])
        self.assertEqual(self.shared["calls"][-2:], ["stop", "reset-failed"])
        self.assertIn("incident incident-a", self.shared["started"][0])
        self.assertIn(job.snapshot, self.shared["snapshots"])
        receipt = job.read_json(job.receipt)
        self.assertEqual(receipt["phase"], "complete")
        self.assertIn("review_after", receipt)
        self.assertIn("receipt: ", out)

    def test_rerun_doesnt_snapshot_twice(self):
        self.run_job()
        _, failed, _, _ = self.run_job()
        self.assertEqual(failed, 0)
        self.assertEqual(len(self.shared["started"]), 1)

    def test_stopped_vm_skips_ram_but_exports_logs(self):
        self.shared["status"] = "stopped"
        job, failed, out, _ = self.run_job()
        self.assertEqual(failed, 0)
        self.assertEqual(self.shared["started"], [])
        self.assertTrue((Path(job.directory) / "logs.json").exists())
        self.assertEqual(job.read_json(job.receipt)["phase"], "skipped")
        self.assertIn("RAM skipped", out)

    def test_gone_unit_with_a_finished_snapshot_completes(self):
        job = self.job()
        job.json_write(job.receipt, {"phase": "pending", "node": "pve-2", "snapshot": job.snapshot,
                                     "volume": job.volume, "description": job.description})
        self.shared["snapshots"].add(job.snapshot)
        self.shared["unit"] = "LoadState=not-found\nActiveState=inactive\nSubState=dead\nResult=success\n"
        _, failed, _, _ = self.run_job(job)
        self.assertEqual(failed, 0)
        self.assertEqual(self.shared["started"], [])
        self.assertEqual(job.read_json(job.receipt)["phase"], "complete")

    def test_failed_unit_without_a_snapshot_allows_a_restart(self):
        job = self.job()
        job.json_write(job.receipt, {"phase": "pending", "node": "pve-2", "snapshot": job.snapshot,
                                     "volume": job.volume, "description": job.description})
        self.shared["unit"] = "LoadState=loaded\nActiveState=failed\nSubState=failed\nResult=exit-code\n"
        _, failed, _, err = self.run_job(job)
        self.assertEqual(failed, 1)
        self.assertIn("rerun", err)
        self.assertEqual(job.read_json(job.receipt)["phase"], "failed")
        del self.shared["unit"]
        _, failed, _, _ = self.run_job(self.job())
        self.assertEqual(failed, 0)
        self.assertEqual(len(self.shared["started"]), 1)
        self.assertEqual(job.read_json(job.receipt)["phase"], "complete")

    def test_held_ram_lock_still_exports_logs(self):
        (self.root / ".ram-lock").mkdir()
        job, failed, _, err = self.run_job()
        self.assertEqual(failed, 1)
        self.assertIn("holds", err)
        self.assertEqual(self.shared["started"], [])
        self.assertTrue((Path(job.directory) / "logs.json").exists())

    def test_log_hashes_go_to_the_job_output(self):
        job, _, out, _ = self.run_job()
        for entry in job.read_json(f"{job.directory}/logs.json")["files"]:
            data = (Path(job.directory) / entry["file"]).read_bytes()
            self.assertIn(f"{hashlib.sha256(data).hexdigest()}  {entry['file']}", out)

    def test_split_loki_windows_share_an_exclusive_boundary(self):
        self.shared["split"] = True
        job = self.job()
        job.logs()
        manifest = job.read_json(f"{job.directory}/logs.json")
        count = 2 * len(evidence.QUERIES)
        self.assertEqual(len(manifest["files"]), count)
        for index in range(0, count, 2):
            earlier, later = manifest["files"][index:index + 2]
            self.assertEqual(earlier["start_ns"], job.window[0])
            self.assertEqual(earlier["end_exclusive_ns"], later["start_ns"])
            self.assertEqual(later["end_exclusive_ns"], job.window[1])



class SshReuse(unittest.TestCase):
    def test_one_master_per_node_and_closed_at_the_end(self):
        args = argparse.Namespace(
            incident="drill", start="2026-01-01T10:00:00Z", end="2026-01-01T10:10:00Z", root="/unused",
            collector="pve-3", nodes='{"pve-2":"example.test"}', known_hosts="/unused",
            vmid=250, ctid=301, loki="http://example.test",
        )
        with mock.patch.object(evidence.subprocess, "run") as run:
            job = evidence.Evidence(args)
            first = job.ssh("pve-2", "qm", "status", "250")
            job.ssh("pve-2", "qm", "config", "250")
            masters = [call.args[0] for call in run.call_args_list if "-oControlMaster=yes" in call.args[0]]
            self.assertEqual(len(masters), 1)
            self.assertIn("-oControlMaster=no", first)
            path = next(option for option in first if option.startswith("-oControlPath="))
            self.assertIn(path, masters[0])
            job.close()
            self.assertIn("exit", run.call_args_list[-1].args[0])
        self.assertFalse(Path(job.control).exists())

if __name__ == "__main__":
    unittest.main()
