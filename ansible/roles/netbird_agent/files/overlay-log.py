"""Load the overlay_log nft table with its state, or block/unblock a peer and cut/restore all routing."""

import argparse
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys


DEFAULTS = Path("/etc/default/overlay-log")
NFT = "/usr/sbin/nft"
EMPTY = {"blocked": [], "cut_all": False}


def read_defaults(path):
    config = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            config[key.strip()] = value.strip()
    return config


def peer_ip(text, cidr):
    try:
        address = ipaddress.IPv4Address(text)
    except ValueError:
        raise ValueError(f"not an ipv4 address: {text!r}") from None
    if address not in cidr:
        raise ValueError(f"{address} is outside the overlay {cidr}")
    return str(address)


def read_state(path, cidr):
    try:
        state = json.loads(path.read_text())
    except FileNotFoundError:
        return dict(EMPTY, blocked=[])
    except ValueError:
        raise ValueError(f"invalid state file {path}") from None
    if not isinstance(state, dict) or set(state) != set(EMPTY):
        raise ValueError(f"invalid state file {path}")
    if not isinstance(state["blocked"], list) or type(state["cut_all"]) is not bool:
        raise ValueError(f"invalid state file {path}")
    blocked = sorted({peer_ip(ip, cidr) for ip in state["blocked"]}, key=ipaddress.IPv4Address)
    return {"blocked": blocked, "cut_all": state["cut_all"]}


def transaction(table, state, cidr):
    lines = [table.rstrip("\n")]
    if state["blocked"]:
        lines.append(f"add element inet overlay_log blocked_peers {{ {', '.join(state['blocked'])} }}")
    if state["cut_all"]:
        lines.append(f"add element inet overlay_log cut_ranges {{ {cidr} }}")
    return "\n".join(lines) + "\n"


def nft(text, check=False):
    command = [NFT, "-c", "-f", "-"] if check else [NFT, "-f", "-"]
    result = subprocess.run(command, input=text.encode(), stderr=subprocess.PIPE, check=False)
    if result.returncode:
        raise ValueError("nft rejected the table: " + result.stderr.decode(errors="replace").strip())


def save_state(path, state):
    pending = path.with_suffix(".tmp")
    with pending.open("w") as stream:
        json.dump(state, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    pending.replace(path)


def change(state, args, cidr):
    new = {"blocked": list(state["blocked"]), "cut_all": state["cut_all"]}
    if args.command == "cut":
        new["cut_all"] = args.value == "on"
    else:
        ip = peer_ip(args.ip, cidr)
        if args.command == "block" and ip not in new["blocked"]:
            new["blocked"].append(ip)
        if args.command == "unblock" and ip in new["blocked"]:
            new["blocked"].remove(ip)
        new["blocked"].sort(key=ipaddress.IPv4Address)
    return new


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--defaults", type=Path, default=DEFAULTS)
    parser.add_argument("--dry-run", action="store_true", help="validate and print, write nothing")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("load")
    for name in ("block", "unblock"):
        sub.add_parser(name).add_argument("ip")
    sub.add_parser("cut").add_argument("value", choices=["on", "off"])
    args = parser.parse_args()
    try:
        config = read_defaults(args.defaults)
        cidr = ipaddress.IPv4Network(config["OVERLAY_LOG_CIDR"])
        table = Path(config["OVERLAY_LOG_NFT"]).read_text()
        state_file = Path(config["OVERLAY_LOG_STATE"])
        state = read_state(state_file, cidr)
        if args.command == "load":
            nft(transaction(table, state, cidr), check=args.dry_run)
            print("checked" if args.dry_run else "loaded")
            return
        new = change(state, args, cidr)
        print(json.dumps(new, separators=(",", ":")))
        # live table first, the state file only after nft took it: a failed load is retried, never skipped
        nft(transaction(table, new, cidr), check=args.dry_run)
        if new == state:
            print("unchanged")
            return
        print("would change" if args.dry_run else "changed")
        if not args.dry_run:
            save_state(state_file, new)
    except (ValueError, KeyError) as error:
        sys.exit(f"overlay-log: {error}")
    except (OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"overlay-log: {error}")


if __name__ == "__main__":
    main()
