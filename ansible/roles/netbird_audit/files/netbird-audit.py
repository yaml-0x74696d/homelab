"""Forward selected NetBird audit events and remember the last emitted batch."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys


SECURITY_EVENTS = {
    "peer.user.add", "peer.setupkey.add", "user.peer.delete",
    "peer.approve", "peer.approval.revoke",
    "setupkey.add", "setupkey.delete", "setupkey.update", "setupkey.revoke",
    "setupkey.overuse", "setupkey.group.add", "setupkey.group.delete",
    "policy.add", "policy.delete", "policy.update",
    "rule.add", "rule.delete", "rule.update",
    "group.add", "group.delete", "group.update",
    "peer.group.add", "peer.group.delete", "user.group.add", "user.group.delete",
    "resource.group.add", "resource.group.delete",
}


def fetch_events(args, token):
    command = [
        "/usr/bin/curl", "-q", "--noproxy", "*", "--proto", "=https",
        "--resolve", f"{args.hostname}:443:{args.address}",
        "--max-time", str(args.timeout), "--max-filesize", str(args.max_bytes),
        "--header", "Accept: application/json", "--header", "@-",
        "--write-out", "\n%{http_code}", f"https://{args.hostname}/api/events/audit",
    ]
    result = subprocess.run(
        command, input=b"Authorization: Token " + token + b"\n",
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
    )
    if result.returncode:
        raise ValueError(f"audit API transport failed (curl exit {result.returncode})")
    response, _, status = result.stdout.rpartition(b"\n")
    if status != b"200":
        code = status.decode("ascii") if len(status) == 3 and status.isdigit() else "unknown"
        raise ValueError(f"audit API returned HTTP {code}")
    return parse_events(response)


def parse_events(response):
    try:
        raw_events = json.loads(response)
        if not isinstance(raw_events, list):
            raise TypeError
        events = {}
        for event in raw_events:
            event_id = event["id"]
            if isinstance(event_id, str) and event_id.isascii() and event_id.isdecimal():
                event_id = int(event_id)
            code = event["activity_code"]
            timestamp = datetime.fromisoformat(event["timestamp"])
            if type(event_id) is not int or event_id <= 0 or event_id in events:
                raise ValueError
            if not isinstance(code, str) or timestamp.tzinfo is None:
                raise ValueError
            events[event_id] = (code, timestamp.astimezone(timezone.utc).isoformat())
        return events
    except (TypeError, KeyError, ValueError):
        raise ValueError("invalid audit API event list") from None


def load_state(checkpoint, events):
    try:
        state = json.loads(checkpoint.read_text())
    except FileNotFoundError:
        return {"last_id": 0, "last_timestamp": None, "backfill_through": max(events, default=0)}
    except ValueError:
        raise ValueError("invalid audit checkpoint") from None
    if not isinstance(state, dict) or set(state) != {"last_id", "last_timestamp", "backfill_through"}:
        raise ValueError("invalid audit checkpoint")
    last_id = state["last_id"]
    backfill_through = state["backfill_through"]
    if type(last_id) is not int or last_id < 0 or type(backfill_through) is not int or backfill_through < 0:
        raise ValueError("invalid audit checkpoint")
    if last_id and (not events or not min(events) <= last_id <= max(events)):
        raise ValueError("audit history no longer overlaps checkpoint")
    if last_id in events and events[last_id][1] != state["last_timestamp"]:
        raise ValueError("audit event at checkpoint changed")
    return state


def save_state(checkpoint, state):
    pending = checkpoint.with_suffix(".tmp")
    with pending.open("w") as stream:
        json.dump(state, stream)
        stream.flush()
        os.fsync(stream.fileno())
    pending.replace(checkpoint)


def forward_batch(events, state, batch_size):
    emitted = 0
    for event_id in sorted(events):
        if event_id <= state["last_id"]:
            continue
        code, timestamp = events[event_id]
        if code in SECURITY_EVENTS:
            if emitted >= batch_size:
                break
            print(json.dumps({
                "event_id": event_id,
                "activity_code": code,
                "event_time": timestamp,
                "backfill": event_id <= state["backfill_through"],
            }, separators=(",", ":")))
            emitted += 1
        state["last_id"] = event_id
        state["last_timestamp"] = timestamp
    sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("hostname")
    parser.add_argument("address")
    parser.add_argument("timeout", type=int)
    parser.add_argument("max_bytes", type=int)
    parser.add_argument("batch_size", type=int)
    args = parser.parse_args()
    try:
        token = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "netbird_audit_token").read_bytes().strip()
        if not token or any(byte < 33 or byte > 126 for byte in token):
            raise ValueError("invalid Auditor credential format")
        checkpoint = Path(os.environ["STATE_DIRECTORY"]) / "checkpoint.json"
        events = fetch_events(args, token)
        state = load_state(checkpoint, events)
        if not checkpoint.exists():
            save_state(checkpoint, state)
        previous_id = state["last_id"]
        forward_batch(events, state, args.batch_size)
        if state["last_id"] != previous_id:
            save_state(checkpoint, state)
    except ValueError as error:
        sys.exit(str(error))
    except (OSError, KeyError):
        sys.exit("audit credential, journal, or checkpoint unavailable")


if __name__ == "__main__":
    main()
