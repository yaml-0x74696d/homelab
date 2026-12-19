"""Preserve one NetBird RAM capture and its Loki window per incident."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import shlex
import subprocess
import sys
import time
import uuid


GIB = 1024**3
MIN_FREE_BYTES = 5 * GIB
MAX_METADATA_PERCENT = 90
CAPTURE_TIMEOUT = 300
SSH_TIMEOUT = 10
REMOTE_TIMEOUT = 90
TRANSFER_TIMEOUT = 600
LOKI_LIMIT = 5000
LOKI_MAX_BYTES = 32 * 1024**2
REVIEW_HOURS = 72
STATE_STORAGE = "local-lvm"
STREAM_HEADER_BYTES = 8
QUERIES = {
    "firewall": '{program="pve_firewall_out"}',
    "ingress": '{host="netbird", program="netbird_ingress"}',
    "audit": '{host="ctl-1", program="netbird_audit"}',
}


class EvidenceError(Exception):
    pass


def utc_seconds(value):
    try:
        return int(datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())
    except ValueError:
        raise EvidenceError("Use UTC times in YYYY-MM-DDTHH:MM:SSZ format.") from None


def fields(config):
    return dict(line.split(": ", 1) for line in config.splitlines() if ": " in line)


class Evidence:
    def __init__(self, args):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", args.incident):
            raise EvidenceError("Use a lowercase incident ID with letters, digits, or hyphens.")
        start, end = utc_seconds(args.start), utc_seconds(args.end)
        if not 0 <= start < end <= time.time():
            raise EvidenceError("Use an increasing log window that ends in the past.")
        self.args = args
        self.window = (start * 10**9, end * 10**9)
        self.window_request = {"start": args.start, "end_exclusive": args.end}
        self.nodes = json.loads(args.nodes)
        self.directory = f"{args.root}/{args.incident}"
        self.receipt = f"{self.directory}/capture.json"
        self.snapshot = "evidence-" + hashlib.sha256(args.incident.encode()).hexdigest()[:24]
        self.volume = f"{STATE_STORAGE}:vm-{args.vmid}-state-{self.snapshot}"
        self.changed = False

    def ssh(self, node, *command):
        return [
            "ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
            f"-oConnectTimeout={SSH_TIMEOUT}", f"-oServerAliveInterval={SSH_TIMEOUT}",
            f"-oUserKnownHostsFile={self.args.known_hosts}",
            f"root@{self.nodes[node]}", shlex.join(command),
        ]

    def collector(self, *command):
        return self.ssh(
            self.args.collector, "pct", "exec", str(self.args.ctid), "--",
            "sh", "-c", 'mountpoint -q --nofollow "$1" || exit 125; shift; exec "$@"',
            "evidence-mount", self.args.root, *command,
        )

    def run(self, command, *, data=None, allowed=(0,), timeout=REMOTE_TIMEOUT):
        result = subprocess.run(command, input=data, capture_output=True, timeout=timeout, check=False)
        if result.returncode not in allowed:
            raise EvidenceError(f"Evidence command failed (exit {result.returncode}): {command[-1]}")
        return result

    def ct(self, *command, **kwargs):
        return self.run(self.collector(*command), **kwargs)

    def exists(self, path):
        return self.ct("test", "-e", path, allowed=(0, 1)).returncode == 0

    def prepare(self):
        mode = self.ct("stat", "-c", "%u:%g:%a", self.args.root).stdout.strip()
        if mode != b"0:0:700":
            raise EvidenceError("The evidence volume must be owned by root:root with mode 0700.")
        self.ct("mkdir", "-m", "0700", "--", self.directory, allowed=(0, 1))
        mode = self.ct("stat", "-c", "%u:%g:%a", self.directory).stdout.strip()
        if mode != b"0:0:700":
            raise EvidenceError("The incident directory must be owned by root:root with mode 0700.")
        request = f"{self.directory}/log-window.json"
        with self.lock(f"{self.directory}/.window-lock"):
            if not self.exists(request):
                self.json_write(request, self.window_request)
            elif self.read_json(request) != self.window_request:
                raise EvidenceError("Reuse the original UTC window for this incident ID.")

    def atomic_write(self, path, data):
        self.ct(
            "sh", "-c",
            'set -e; umask 077; tmp=$(mktemp "$1.XXXXXX"); trap \'rm -f -- "$tmp"\' EXIT; '
            'dd of="$tmp" conv=fsync status=none; mv -T -- "$tmp" "$1"',
            "evidence-write", path, data=data,
        )
        self.changed = True

    def json_write(self, path, obj):
        self.atomic_write(path, (json.dumps(obj, sort_keys=True, indent=2) + "\n").encode())

    def read_json(self, path):
        return json.loads(self.ct("cat", "--", path).stdout)

    @contextmanager
    def lock(self, path):
        token = f"{path}/{uuid.uuid4().hex}"
        result = self.ct("mkdir", "-m", "0700", "--", path, allowed=(0, 1))
        if result.returncode:
            raise EvidenceError(f"An evidence job holds {path}; inspect it if the runner has stopped.")
        self.ct("touch", "--", token)
        try:
            yield
        finally:
            self.ct("rm", "--", token)
            self.ct("rmdir", "--", path)

    def log_chunks(self, name, query, start, end):
        payload = self.ct(
            "curl", "--fail", "--silent", "--show-error", "--noproxy", "*",
            "--max-time", str(REMOTE_TIMEOUT - SSH_TIMEOUT), "--max-filesize", str(LOKI_MAX_BYTES),
            "--get", "--data-urlencode", f"query={query}", "--data-urlencode", f"start={start}",
            "--data-urlencode", f"end={end}", "--data-urlencode", f"limit={LOKI_LIMIT}",
            f"{self.args.loki}/loki/api/v1/query_range",
        ).stdout
        result = json.loads(payload)
        if result["status"] != "success" or result["data"]["resultType"] != "streams":
            raise EvidenceError("Loki did not return log streams.")
        rows = sum(len(stream["values"]) for stream in result["data"]["result"])
        if rows >= LOKI_LIMIT:
            if end - start <= 1:
                raise EvidenceError("Loki reached its line limit at a single timestamp.")
            split = (start + end) // 2
            return self.log_chunks(name, query, start, split) + self.log_chunks(name, query, split, end)
        filename = f"{name}-{start}-{end}.json"
        self.atomic_write(f"{self.directory}/{filename}", payload)
        return [{"file": filename, "query": query, "start_ns": start, "end_exclusive_ns": end, "rows": rows,
                 "sha256": hashlib.sha256(payload).hexdigest()}]

    def logs(self):
        manifest = f"{self.directory}/logs.json"
        with self.lock(f"{self.directory}/.logs-lock"):
            if self.exists(manifest):
                return
            files = []
            for name, query in QUERIES.items():
                files.extend(self.log_chunks(name, query, *self.window))
            self.json_write(manifest, {"window": self.window_request, "files": files})

    def vm_node(self):
        result = self.run(self.ssh(
            self.args.collector, "pvesh", "get", "/cluster/resources", "--type", "vm", "--output-format", "json",
        ))
        vm = next((guest for guest in json.loads(result.stdout)
                   if guest["vmid"] == self.args.vmid and guest["type"] == "qemu"), {})
        if vm.get("name") != "netbird" or vm.get("node") not in self.nodes or vm.get("status") != "running":
            raise EvidenceError("The configured NetBird VM must be running on an inventory Proxmox node.")
        return vm["node"]

    def idle(self, node):
        vmid = str(self.args.vmid)
        if self.vm_node() != node:
            raise EvidenceError("VM placement changed; inspect the saved snapshot before continuing.")
        active = self.run(self.ssh(node, "pvenode", "task", "list", "--source", "active", "--vmid", vmid))
        config = fields(self.run(self.ssh(node, "qm", "config", vmid)).stdout.decode())
        if active.stdout.strip() or config.get("lock"):
            raise EvidenceError("The NetBird VM has an active Proxmox task or lock.")
        return config

    def archive_free(self):
        usage = self.ct("df", "-PB1", "--", self.args.root).stdout.splitlines()[-1].split()
        return int(usage[3])

    def check_snapshot_capacity(self, node):
        config = self.idle(node)
        state_storage = self.run(self.ssh(
            node, "perl", "-MPVE::QemuConfig", "-MPVE::Storage", "-e",
            "my $vm = PVE::QemuConfig->load_config(shift); "
            "print PVE::QemuConfig::find_vmstate_storage($vm, PVE::Storage::config());",
            str(self.args.vmid),
        )).stdout.decode().strip()
        if not config.get("scsi0", "").startswith(f"{STATE_STORAGE}:") or state_storage != STATE_STORAGE:
            raise EvidenceError("RAM capture currently supports the rehearsed local-lvm layout.")
        minimum = max(MIN_FREE_BYTES, (2 * int(config["memory"]) + 1024) * 1024**2)
        storage = self.run(self.ssh(node, "pvesm", "status", "--storage", STATE_STORAGE))
        row = next((row.split() for row in storage.stdout.decode().splitlines()
                    if row.split()[:1] == [STATE_STORAGE]), [])
        if len(row) < 6 or row[1:3] != ["lvmthin", "active"] or int(row[5]) * 1024 < minimum:
            raise EvidenceError("The local-lvm pool has insufficient free space for RAM capture.")
        thin_pool = self.run(self.ssh(node, "lvs", "--noheadings", "-o", "metadata_percent", "pve/data"))
        if float(thin_pool.stdout) >= MAX_METADATA_PERCENT or self.archive_free() < minimum:
            raise EvidenceError("Thin-pool metadata or archive space is insufficient.")

    def start_snapshot(self, node):
        self.check_snapshot_capacity(node)
        state = {"phase": "pending", "node": node, "snapshot": self.snapshot, "volume": self.volume}
        self.json_write(self.receipt, state)
        self.run(self.ssh(
            node, "systemd-run", f"--unit={self.snapshot}", "--property=Type=exec",
            "--property=RemainAfterExit=yes", "/usr/sbin/qm", "snapshot", str(self.args.vmid),
            self.snapshot, "--vmstate", "1",
        ))
        return state

    def snapshot_config(self, node):
        return fields(self.run(self.ssh(
            node, "qm", "config", str(self.args.vmid), "--snapshot", self.snapshot,
        )).stdout.decode())

    def wait_snapshot(self, node):
        deadline = time.monotonic() + CAPTURE_TIMEOUT
        while time.monotonic() < deadline:
            props = self.run(self.ssh(node, "systemctl", "show", f"{self.snapshot}.service",
                                      "-p", "LoadState", "-p", "ActiveState", "-p", "SubState", "-p", "Result"))
            state = dict(line.split("=", 1) for line in props.stdout.decode().splitlines() if "=" in line)
            if state.get("LoadState") != "loaded" or state.get("Result") != "success":
                raise EvidenceError("Snapshot task status is uncertain or failed; inspect the named unit.")
            if state.get("SubState") == "exited" and state.get("ActiveState") == "active":
                config = self.snapshot_config(node)
                if config.get("snapstate") or config.get("vmstate") != self.volume:
                    raise EvidenceError("The completed snapshot does not contain the expected RAM volume.")
                return config
            if state.get("ActiveState") not in {"active", "activating"}:
                raise EvidenceError("Snapshot task is neither running nor successful.")
            time.sleep(2)
        raise EvidenceError("Snapshot did not complete in time. Retry this incident ID to recheck the same task.")

    def transfer(self, node, path, expected_bytes):
        if self.archive_free() < expected_bytes:
            raise EvidenceError("The archive cannot fit the uncompressed RAM export.")
        source = self.ssh(node, "timeout", str(TRANSFER_TIMEOUT), "pvesm", "export", self.volume, "raw+size", "-")
        sink = self.collector(
            "timeout", str(TRANSFER_TIMEOUT), "sh", "-c",
            'umask 077; exec dd of="$1" bs=4M conv=fsync status=none', "ram-stage", path,
        )
        digest, size = hashlib.sha256(), 0
        with (
            subprocess.Popen(source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as reader,
            subprocess.Popen(sink, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as writer,
        ):
            try:
                for block in iter(lambda: reader.stdout.read(1024**2), b""):
                    size += len(block)
                    if size > expected_bytes:
                        raise EvidenceError("The export exceeded its advertised size.")
                    digest.update(block)
                    writer.stdin.write(block)
                writer.stdin.close()
                if reader.wait(timeout=TRANSFER_TIMEOUT) or writer.wait(timeout=TRANSFER_TIMEOUT):
                    raise EvidenceError("The RAM export or receiver failed.")
            finally:
                for process in (reader, writer):
                    if process.poll() is None:
                        process.kill()
        if size != expected_bytes or self.archive_digest(path, expected_bytes) != digest.hexdigest():
            raise EvidenceError("The received RAM artifact failed length or checksum verification.")
        return digest.hexdigest()

    def archive_digest(self, path, expected_bytes):
        stat = self.ct("stat", "-c", "%s:%u:%g:%a", path).stdout.strip()
        if stat != f"{expected_bytes}:0:0:600".encode():
            raise EvidenceError("The RAM artifact failed size, ownership, or mode verification.")
        return self.ct("sha256sum", "--", path).stdout.decode().split()[0]

    def finish_capture(self, state):
        node = state["node"]
        config = self.wait_snapshot(node)
        self.idle(node)
        device = self.run(self.ssh(node, "pvesm", "path", self.volume)).stdout.decode().strip()
        size = int(self.run(self.ssh(node, "blockdev", "--getsize64", device)).stdout) + STREAM_HEADER_BYTES
        part = f"{self.directory}/.ram.raw+size.part"
        if self.exists(part):
            self.ct("rm", "--", part)
        try:
            sha256 = self.transfer(node, part, size)
        except (EvidenceError, OSError, subprocess.SubprocessError):
            if self.exists(part):
                self.ct("rm", "--", part)
            raise
        captured = datetime.fromtimestamp(int(config["snaptime"]), timezone.utc)
        state.update(phase="verified", sha256=sha256, size=size, captured=captured.isoformat(),
                     review_after=(captured + timedelta(hours=REVIEW_HOURS)).isoformat())
        self.json_write(self.receipt, state)

    def remove_source(self, state):
        part = f"{self.directory}/.ram.raw+size.part"
        archive = f"{self.directory}/ram.raw+size"
        if not self.exists(archive):
            if self.archive_digest(part, state["size"]) != state["sha256"]:
                raise EvidenceError("The staged artifact no longer matches the verified transfer.")
            self.ct("mv", "-nT", "--", part, archive)
        if self.archive_digest(archive, state["size"]) != state["sha256"]:
            raise EvidenceError("The final artifact failed verification; the source was preserved.")
        self.atomic_write(f"{self.directory}/SHA256SUMS", f"{state['sha256']}  ram.raw+size\n".encode())
        node = state["node"]
        self.idle(node)
        snapshots = self.run(self.ssh(node, "pvesh", "get",
                                      f"/nodes/{node}/qemu/{self.args.vmid}/snapshot", "--output-format", "json"))
        if any(snap["name"] == self.snapshot for snap in json.loads(snapshots.stdout)):
            config = self.snapshot_config(node)
            if config.get("snapstate") or config.get("vmstate") != self.volume:
                raise EvidenceError("The named source snapshot changed; inspect before deleting it.")
            self.run(self.ssh(node, "qm", "delsnapshot", str(self.args.vmid), self.snapshot),
                     timeout=TRANSFER_TIMEOUT)
        volumes = self.run(self.ssh(node, "lvs", "-a", "--noheadings", "-o", "lv_name", "pve"))
        if any(self.snapshot in name for name in volumes.stdout.decode().split()):
            raise EvidenceError("A source logical volume still exists; inspect the snapshot cleanup.")
        self.idle(node)
        self.json_write(self.receipt, dict(state, phase="complete"))
        print(f"RAM evidence verified. Review after {state['review_after']}.")

    def ram(self):
        with self.lock(f"{self.args.root}/.ram-move-lock"):
            if self.exists(self.receipt):
                state = self.read_json(self.receipt)
            else:
                state = self.start_snapshot(self.vm_node())
            if state["snapshot"] != self.snapshot or state["volume"] != self.volume:
                raise EvidenceError("Incident state names a different snapshot.")
            if state["phase"] == "complete":
                print("RAM capture already completed for this incident.")
                return
            if state["phase"] == "pending":
                self.finish_capture(state)
            if state["phase"] != "verified":
                raise EvidenceError("Unexpected incident capture state.")
            self.remove_source(state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("incident", "start", "end", "root", "collector", "nodes", "known_hosts"):
        parser.add_argument(argument)
    parser.add_argument("vmid", type=int)
    parser.add_argument("ctid", type=int)
    parser.add_argument("loki")
    args = parser.parse_args()
    errors = (EvidenceError, OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError)
    try:
        evidence = Evidence(args)
        evidence.prepare()
    except errors as error:
        print(f"Evidence setup failed: {error}", file=sys.stderr)
        return 1
    failed = False
    for label, action in (("Loki export", evidence.logs), ("RAM capture", evidence.ram)):
        try:
            action()
        except errors as error:
            print(f"{label} failed: {error}", file=sys.stderr)
            failed = True
    if evidence.changed:
        print("Evidence updated.")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
