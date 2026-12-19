"""Log one hash of the netbird network map: peer keys, overlay ips and routes, no connection state."""

import hashlib
import json
import os
import subprocess
import sys


NETBIRD = "/usr/bin/netbird"


def map_entry(peer):
    return [
        peer["publicKey"],
        peer["netbirdIp"],
        peer.get("netbirdIpv6", ""),
        sorted(peer.get("networks") or []),
    ]


def summary(status):
    if status.get("daemonStatus") != "Connected":
        raise ValueError(f"netbird daemon is {status.get('daemonStatus')!r}, not Connected")
    peers = sorted(map_entry(peer) for peer in status["peers"]["details"] or [])
    local = map_entry(status)
    routes = set(local[3]).union(*(peer[3] for peer in peers))
    canonical = json.dumps({"self": local, "peers": peers}, separators=(",", ":"))
    return {
        "map_hash": hashlib.sha256(canonical.encode()).hexdigest(),
        "peers": len(peers),
        "routes": len(routes),
    }


def main():
    try:
        timeout = int(os.environ.get("NETBIRD_MAP_TIMEOUT", "30"))
        result = subprocess.run(
            [NETBIRD, "status", "--json"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout, check=True,
        )
        print(json.dumps(summary(json.loads(result.stdout)), separators=(",", ":")))
    except (subprocess.SubprocessError, OSError) as error:
        sys.exit(f"netbird status failed: {error}")
    except (ValueError, KeyError, TypeError) as error:
        sys.exit(f"unexpected netbird status: {error}")


if __name__ == "__main__":
    main()
