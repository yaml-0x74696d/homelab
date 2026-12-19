"""Forward every NetBird audit event, flag tampering, and remember the last emitted batch."""

from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys


class TamperError(ValueError):
    """The server's history no longer matches the checkpoint."""


def read_config(env):
    return {
        "hostname": env["NETBIRD_AUDIT_HOSTNAME"],
        "address": env["NETBIRD_AUDIT_ADDRESS"],
        "timeout": int(env["NETBIRD_AUDIT_TIMEOUT"]),
        "max_bytes": int(env["NETBIRD_AUDIT_MAX_BYTES"]),
        "batch_size": int(env["NETBIRD_AUDIT_BATCH_SIZE"]),
        "known_initiators": frozenset(env.get("NETBIRD_AUDIT_KNOWN_INITIATORS", "").split()),
        "login_codes": frozenset(env.get("NETBIRD_AUDIT_LOGIN_CODES", "").split()),
        "token_expires": date.fromisoformat(env["NETBIRD_AUDIT_TOKEN_EXPIRES"])
        if env.get("NETBIRD_AUDIT_TOKEN_EXPIRES") else None,
    }


def fetch_events(config, token):
    command = [
        "/usr/bin/curl", "-q", "--noproxy", "*", "--proto", "=https",
        "--resolve", f"{config['hostname']}:443:{config['address']}",
        "--max-time", str(config["timeout"]), "--max-filesize", str(config["max_bytes"]),
        "--header", "Accept: application/json", "--header", "@-",
        "--write-out", "\n%{http_code}", f"https://{config['hostname']}/api/events/audit",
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
    """id -> (code, utc time, initiator id, target id). meta, emails and names are dropped here."""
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
            initiator = event.get("initiator_id") or ""
            target = event.get("target_id") or ""
            if type(event_id) is not int or event_id <= 0 or event_id in events:
                raise ValueError
            if not isinstance(code, str) or timestamp.tzinfo is None:
                raise ValueError
            if not isinstance(initiator, str) or not isinstance(target, str):
                raise ValueError
            events[event_id] = (code, timestamp.astimezone(timezone.utc).isoformat(), initiator, target)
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
        raise TamperError("audit history no longer overlaps checkpoint")
    if last_id in events and events[last_id][1] != state["last_timestamp"]:
        raise TamperError("audit event at checkpoint changed")
    return state


def save_state(checkpoint, state):
    pending = checkpoint.with_suffix(".tmp")
    with pending.open("w") as stream:
        json.dump(state, stream)
        stream.flush()
        os.fsync(stream.fileno())
    pending.replace(checkpoint)


def emit(record):
    print(json.dumps(record, separators=(",", ":")))


def forward_batch(events, state, config):
    emitted = 0
    for event_id in sorted(events):
        if event_id <= state["last_id"]:
            continue
        if emitted >= config["batch_size"]:
            break
        code, timestamp, initiator, target = events[event_id]
        emit({
            "event_id": event_id,
            "activity_code": code,
            "event_time": timestamp,
            "backfill": event_id <= state["backfill_through"],
            "initiator_id": initiator,
            "target_id": target,
            "class": "login" if code in config["login_codes"] else "change",
            "initiator_known": initiator in config["known_initiators"],
        })
        emitted += 1
        state["last_id"] = event_id
        state["last_timestamp"] = timestamp
    sys.stdout.flush()


def heartbeat(state, config, today):
    expires = config["token_expires"]
    emit({
        "heartbeat": True,
        "last_id": state["last_id"],
        "token_days_left": (expires - today).days if expires else None,
    })
    sys.stdout.flush()


def poll(config, token, checkpoint, today):
    events = fetch_events(config, token)
    state = load_state(checkpoint, events)
    if not checkpoint.exists():
        save_state(checkpoint, state)
    previous_id = state["last_id"]
    forward_batch(events, state, config)
    if state["last_id"] != previous_id:
        save_state(checkpoint, state)
    heartbeat(state, config, today)


def main():
    try:
        config = read_config(os.environ)
        token = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "netbird_audit_token").read_bytes().strip()
        if not token or any(byte < 33 or byte > 126 for byte in token):
            raise ValueError("invalid Auditor credential format")
        checkpoint = Path(os.environ["STATE_DIRECTORY"]) / "checkpoint.json"
        poll(config, token, checkpoint, datetime.now(timezone.utc).date())
    except TamperError as error:
        emit({"tamper": True, "reason": str(error)})
        sys.stdout.flush()
        sys.exit(str(error))
    except ValueError as error:
        sys.exit(str(error))
    except (OSError, KeyError):
        sys.exit("audit credential, journal, checkpoint or settings unavailable")


if __name__ == "__main__":
    main()
