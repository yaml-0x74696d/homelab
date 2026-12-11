#!/usr/bin/env python3
"""Replace the Homelab space in Docmost with the current docs (one-way, git wins).

Uses the endpoints Docmost's own web app calls: its REST API is in the paid edition.
Unofficial, so a Docmost update can break it: the run then fails, nothing is lost.
Login from DOCMOST_EMAIL / DOCMOST_PASSWORD (a local user, space admin of the space).
Order: import first, then remove the pages from before, so a failed import leaves the old copy.
"""
import argparse
import json
import os
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wiki_zip  # noqa: E402

IMPORT_WAIT = 300   # seconds an import may take before the run gives up
POLL_EVERY = 3
PAGE_LIMIT = 100


class Docmost:
    def __init__(self, url: str):
        self.url = url.rstrip("/")
        self.token = ""

    def call(self, path: str, body: dict | None = None, data: bytes | None = None,
             ctype: str = "application/json"):
        if data is None:
            data = json.dumps(body or {}).encode()
        headers = {"Content-Type": ctype}
        if self.token:
            # by hand: the cookie is Secure (app url is https), a cookie jar won't send it over http
            headers["Cookie"] = f"authToken={self.token}"
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(f"{self.url}/api/{path}", data=data, method="POST", headers=headers)
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read()
            for c in r.headers.get_all("Set-Cookie") or []:
                if c.startswith("authToken="):
                    self.token = c.split(";", 1)[0].split("=", 1)[1]
        out = json.loads(raw) if raw else {}
        return out.get("data", out) if isinstance(out, dict) else out

    def items(self, path: str, body: dict) -> list:
        """every item of a paged list, cursor or page numbers"""
        got, extra = [], {}
        while True:
            res = self.call(path, {**body, "limit": PAGE_LIMIT, **extra})
            got += res.get("items", [])
            meta = res.get("meta", {})
            if meta.get("nextCursor"):
                extra = {"cursor": meta["nextCursor"]}
            elif meta.get("hasNextPage"):
                extra = {"page": extra.get("page", 1) + 1}
            else:
                return got

    def upload(self, path: str, fields: dict, zip_path: Path):
        # fields before the file: the server only sees fields that came first
        b = uuid.uuid4().hex
        parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                 for k, v in fields.items()]
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{zip_path.name}"\r\n'
                     f"Content-Type: application/zip\r\n\r\n".encode() + zip_path.read_bytes() + b"\r\n")
        parts.append(f"--{b}--\r\n".encode())
        return self.call(path, data=b"".join(parts), ctype=f"multipart/form-data; boundary={b}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", required=True, help="docmost, straight to the app (not through the sso)")
    ap.add_argument("--space", default="homelab", help="space slug")
    ap.add_argument("--zip", help="keep the zip here (default: a temp dir, semaphore's clone is read-only)")
    args = ap.parse_args()
    email, password = os.environ.get("DOCMOST_EMAIL"), os.environ.get("DOCMOST_PASSWORD")
    if not email or not password:
        print("DOCMOST_EMAIL and DOCMOST_PASSWORD must be set", file=sys.stderr)
        return 2

    if args.zip:
        return sync(args, Path(args.zip), email, password)
    with tempfile.TemporaryDirectory(prefix="wiki-") as tmp:
        return sync(args, Path(tmp) / "wiki-homelab.zip", email, password)


def sync(args, zip_path: Path, email: str, password: str) -> int:
    print(wiki_zip.build(zip_path))

    d = Docmost(args.url)
    d.call("auth/login", {"email": email, "password": password})
    if not d.token:
        print("login gave no authToken cookie", file=sys.stderr)
        return 1
    space = next((s for s in d.items("spaces", {}) if s.get("slug") == args.space), None)
    if not space:
        print(f"no space with the slug {args.space}, or the user isn't in it", file=sys.stderr)
        return 1
    old = [p["id"] for p in d.items("pages/sidebar-pages", {"spaceId": space["id"]})]

    task = d.upload("pages/import-zip", {"spaceId": space["id"], "source": "generic"}, zip_path)
    deadline = time.monotonic() + IMPORT_WAIT
    while True:
        status = d.call("file-tasks/info", {"fileTaskId": task["id"]}).get("status")
        if status == "success":
            break
        if status == "failed" or time.monotonic() > deadline:
            print(f"import {status or 'timed out'}, the old pages stay", file=sys.stderr)
            return 1
        time.sleep(POLL_EVERY)

    for page_id in old:   # children go with their parent
        d.call("pages/delete", {"pageId": page_id, "permanentlyDelete": True})
    print(f"{space['name']}: imported, {len(old)} old top-level pages removed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
