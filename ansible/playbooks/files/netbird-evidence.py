"""Keep one NetBird RAM snapshot on its node and export its Loki window, per incident."""

import argparse
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import uuid


GIB = 1024**3
MIN_FREE_BYTES = 5 * GIB
MAX_METADATA_PERCENT = 90
CAPTURE_TIMEOUT = 300
SSH_TIMEOUT = 10
SSH_PERSIST = 60   # an orphaned master connection closes after this many idle seconds
REMOTE_TIMEOUT = 90
LOKI_LIMIT = 5000
LOKI_MAX_BYTES = 32 * 1024**2
REVIEW_HOURS = 72
STATE_STORAGE = "local-lvm"
QUERIES = {
    "firewall": '{host=~"pve-.*", program="pve_firewall_out"}',
    "ingress": '{host="netbird", program="netbird_ingress"}',
    "audit": '{host="ctl-1", program="netbird_audit"}',
    "vm": '{host="netbird"}',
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
        self.description = f"incident {args.incident}"
        self.changed = False
        # one ssh login per node: every check rides one master connection, login-notify fires once
        self.control = tempfile.mkdtemp(prefix="nb-evidence-")
        self.masters = set()

    def ssh_options(self, node):
        return [
            "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
            f"-oConnectTimeout={SSH_TIMEOUT}", f"-oServerAliveInterval={SSH_TIMEOUT}",
            f"-oUserKnownHostsFile={self.args.known_hosts}", f"-oControlPath={self.control}/%C",
            f"root@{self.nodes[node]}",
        ]

    def master(self, node):
        if node in self.masters:
            return
        self.masters.add(node)
        # detached with its output on /dev/null, or run() would wait on its pipes. if it fails, ssh() connects directly
        subprocess.run(["ssh", "-fN", "-oControlMaster=yes", f"-oControlPersist={SSH_PERSIST}", *self.ssh_options(node)],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=SSH_TIMEOUT * 2, check=False)

    def close(self):
        for node in self.masters:
            subprocess.run(["ssh", "-O", "exit", *self.ssh_options(node)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=SSH_TIMEOUT, check=False)
        self.masters.clear()
        shutil.rmtree(self.control, ignore_errors=True)

    def ssh(self, node, *command):
        self.master(node)
        return ["ssh", "-T", "-oControlMaster=no", *self.ssh_options(node), shlex.join(command)]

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
        if vm.get("name") != "netbird" or vm.get("node") not in self.nodes:
            raise EvidenceError("The configured NetBird VM must be on an inventory Proxmox node.")
        return vm["node"], vm.get("status")

    def idle(self, node):
        vmid = str(self.args.vmid)
        if self.vm_node()[0] != node:
            raise EvidenceError("VM placement changed; inspect the saved snapshot before continuing.")
        active = self.run(self.ssh(node, "pvenode", "task", "list", "--source", "active", "--vmid", vmid))
        config = fields(self.run(self.ssh(node, "qm", "config", vmid)).stdout.decode())
        if active.stdout.strip() or config.get("lock"):
            raise EvidenceError("The NetBird VM has an active Proxmox task or lock.")
        return config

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
        if float(thin_pool.stdout) >= MAX_METADATA_PERCENT:
            raise EvidenceError("Thin-pool metadata is too full for RAM capture.")

    def start_snapshot(self):
        node, status = self.vm_node()
        if status != "running":
            # nothing in ram to keep, the logs still go out
            state = {"phase": "skipped", "node": node, "vm_status": status}
            self.json_write(self.receipt, state)
            return state
        self.check_snapshot_capacity(node)
        state = {"phase": "pending", "node": node, "snapshot": self.snapshot, "volume": self.volume,
                 "description": self.description}
        self.json_write(self.receipt, state)
        self.run(self.ssh(
            node, "systemd-run", f"--unit={self.snapshot}", "--property=Type=exec",
            "--property=RemainAfterExit=yes", "/usr/sbin/qm", "snapshot", str(self.args.vmid),
            self.snapshot, "--vmstate", "1", "--description", self.description,
        ))
        return state

    def snapshot_names(self, node):
        snapshots = self.run(self.ssh(node, "pvesh", "get",
                                      f"/nodes/{node}/qemu/{self.args.vmid}/snapshot", "--output-format", "json"))
        return {snap["name"] for snap in json.loads(snapshots.stdout)}

    def snapshot_config(self, node):
        return fields(self.run(self.ssh(
            node, "qm", "config", str(self.args.vmid), "--snapshot", self.snapshot,
        )).stdout.decode())

    def unit_state(self, node):
        props = self.run(self.ssh(node, "systemctl", "show", f"{self.snapshot}.service",
                                  "-p", "LoadState", "-p", "ActiveState", "-p", "SubState", "-p", "Result"))
        return dict(line.split("=", 1) for line in props.stdout.decode().splitlines() if "=" in line)

    def complete_snapshot(self, node):
        config = self.snapshot_config(node)
        if config.get("snapstate") or config.get("vmstate") != self.volume:
            raise EvidenceError("The snapshot is unfinished or lacks the RAM volume; inspect it before retrying.")
        return config

    def wait_snapshot(self, node):
        deadline = time.monotonic() + CAPTURE_TIMEOUT
        while time.monotonic() < deadline:
            state = self.unit_state(node)
            if state.get("LoadState") != "loaded" or state.get("Result") != "success" or \
                    state.get("ActiveState") not in {"active", "activating"}:
                # unit gone (node reboot) or failed: the snapshot list decides
                if self.snapshot in self.snapshot_names(node):
                    return self.complete_snapshot(node)
                return None
            if state.get("SubState") == "exited":
                return self.complete_snapshot(node)
            time.sleep(2)
        raise EvidenceError("Snapshot did not complete in time. Retry this incident ID to recheck the same task.")

    def release_unit(self, node):
        unit = f"{self.snapshot}.service"
        self.run(self.ssh(node, "systemctl", "stop", unit), allowed=(0, 5))
        self.run(self.ssh(node, "systemctl", "reset-failed", unit), allowed=(0, 1, 5))

    def ram_start(self):
        if self.exists(self.receipt):
            state = self.read_json(self.receipt)
            if state["phase"] != "failed":
                return state
        return self.start_snapshot()

    def ram_finish(self, state):
        if state["phase"] == "skipped":
            print(f"RAM skipped: the VM was {state['vm_status']} on {state['node']}.")
            return
        if state["snapshot"] != self.snapshot or state["volume"] != self.volume:
            raise EvidenceError("Incident state names a different snapshot.")
        node = state["node"]
        if state["phase"] == "pending":
            config = self.wait_snapshot(node)
            self.release_unit(node)
            if config is None:
                self.json_write(self.receipt, dict(state, phase="failed"))
                raise EvidenceError("The snapshot task ended without a snapshot; rerun this incident ID to retry.")
            captured = datetime.fromtimestamp(int(config["snaptime"]), timezone.utc)
            state.update(phase="complete", captured=captured.isoformat(),
                         review_after=(captured + timedelta(hours=REVIEW_HOURS)).isoformat())
            self.json_write(self.receipt, state)
        if state["phase"] != "complete":
            raise EvidenceError("Unexpected incident capture state.")
        print(f"RAM kept in snapshot {self.snapshot} of VM {self.args.vmid} on {node}. "
              f"Review after {state['review_after']}, then qm delsnapshot by hand.")

    def report(self):
        # hashes and the receipt go to the job output too, so semaphore keeps a copy off the volume
        manifest = f"{self.directory}/logs.json"
        if self.exists(manifest):
            for entry in self.read_json(manifest)["files"]:
                print(f"{entry['sha256']}  {entry['file']}")
        if self.exists(self.receipt):
            print("receipt: " + json.dumps(self.read_json(self.receipt), sort_keys=True))


def collect(evidence):
    errors = (EvidenceError, OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError)
    failed = False
    state = None
    # ram first: the snapshot runs detached while the logs export. a held ram lock still lets the logs out
    with ExitStack() as held:
        try:
            held.enter_context(evidence.lock(f"{evidence.args.root}/.ram-lock"))
            state = evidence.ram_start()
        except errors as error:
            print(f"RAM capture failed: {error}", file=sys.stderr)
            failed = True
        steps = [("Loki export", evidence.logs)]
        if state:
            steps.append(("RAM capture", lambda: evidence.ram_finish(state)))
        for label, action in steps:
            try:
                action()
            except errors as error:
                print(f"{label} failed: {error}", file=sys.stderr)
                failed = True
    try:
        evidence.report()
    except errors as error:
        print(f"Report failed: {error}", file=sys.stderr)
        failed = True
    if evidence.changed:
        print("Evidence updated.")
    return int(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("incident", "start", "end", "root", "collector", "nodes", "known_hosts"):
        parser.add_argument(argument)
    parser.add_argument("vmid", type=int)
    parser.add_argument("ctid", type=int)
    parser.add_argument("loki")
    args = parser.parse_args()
    errors = (EvidenceError, OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError)
    evidence = None
    try:
        evidence = Evidence(args)
        evidence.prepare()
    except errors as error:
        print(f"Evidence setup failed: {error}", file=sys.stderr)
        if evidence:
            evidence.close()
        return 1
    try:
        return collect(evidence)
    finally:
        evidence.close()


if __name__ == "__main__":
    sys.exit(main())
