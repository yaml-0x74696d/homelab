#!/usr/bin/env python3
"""Build a markdown ZIP of the repo docs for Docmost's import (Homelab space).

One-way: git is the source, the wiki copy gets replaced on each import.
Built from the local clone, links leaving the bundle become plain code text.
"""
import argparse
import posixpath
import re
import sys
import zipfile
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
SPACE = "Homelab"

# docs/<name>.md -> section
OPERATE = ["bootstrap", "restore-rehearsal", "troubleshooting", "updates", "checks",
           "new-hardware", "netbird-by-hand"]
BUILD = ["architecture", "security", "authentik", "apps", "iot", "netbird", "jumpbox",
         "ansible-layout", "tofu-layout", "nixos-layout", "podman-layout", "virtiofs-tests"]
ADR_GROUPS = ["Accepted", "Proposed", "Superseded"]   # anything else lands in "Other"
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"}

LINK = re.compile(r"(!?)\[([^\]]*)\]\(([^)\s]+)\)")


def title_of(path: Path, fallback: str) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return fallback


def safe(name: str) -> str:
    # a page title becomes a file name, no slashes
    return name.replace("/", "-").strip()


def build_map() -> dict[Path, str]:
    """repo file -> path inside the zip (without the space folder)"""
    pages: dict[Path, str] = {ROOT / "README.md": "Start here.md"}
    docs = ROOT / "docs"
    for section, names in (("Operate", OPERATE), ("Build", BUILD)):
        for name in names:
            src = docs / f"{name}.md"
            if src.exists():
                pages[src] = f"{section}/{safe(title_of(src, name))}.md"
    missing = sorted(p.stem for p in docs.glob("*.md")
                     if p not in pages and p.stem not in ("README",))
    if missing:
        print(f"not sorted into a section, left out: {', '.join(missing)}", file=sys.stderr)

    adr = docs / "adr"
    if (adr / "README.md").exists():
        pages[adr / "README.md"] = "Decisions.md"
    for src in sorted(adr.glob("[0-9][0-9][0-9][0-9]-*.md")):
        text = src.read_text(encoding="utf-8")
        m = re.search(r"^Status: (\w+)", text, re.M)
        group = m.group(1) if m and m.group(1) in ADR_GROUPS else "Other"
        pages[src] = f"Decisions/{group}/{safe(title_of(src, src.stem))}.md"

    for readme in sorted((ROOT / "ansible" / "roles").glob("*/README.md")):
        pages[readme] = f"Roles/{readme.parent.name}.md"

    gen = docs / "generated"
    for kind, label in (("apps", "Apps"), ("hosts", "Hosts")):
        for src in sorted((gen / kind).glob("*.md")):
            name = label if src.stem == "README" else f"{label}/{src.stem}"
            pages[src] = f"Apps and hosts/{name}.md"
    if (gen / "gaps.md").exists():
        pages[gen / "gaps.md"] = "Apps and hosts/Gaps.md"
    return pages


def rewrite(src: Path, dest: str, pages: dict[Path, str], images: dict[Path, str]) -> str:
    here = posixpath.dirname(dest)

    def sub(m: re.Match) -> str:
        bang, text, target = m.groups()
        if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("#"):
            return m.group(0)   # urls and in-page anchors stay
        path, _, anchor = target.partition("#")
        resolved = (src.parent / path).resolve()
        if bang:
            if resolved.suffix.lower() in IMAGE_EXT and resolved.is_file():
                images.setdefault(resolved, f"_img/{resolved.name}")
                return f"![{text}]({quote(posixpath.relpath(images[resolved], here))})"
            return text
        if resolved in pages:
            rel = quote(posixpath.relpath(pages[resolved], here))   # page names have spaces
            return f"[{text}]({rel}{'#' + anchor if anchor else ''})"
        # leaves the bundle: name the repo path instead of linking to it
        try:
            repo_path = resolved.relative_to(ROOT).as_posix()
        except ValueError:
            return text
        return f"`{repo_path}`" if text.strip("`") == repo_path else f"{text} (`{repo_path}`)"

    return LINK.sub(sub, src.read_text(encoding="utf-8"))


def build(out: Path) -> str:
    out.parent.mkdir(parents=True, exist_ok=True)
    pages = build_map()
    images: dict[Path, str] = {}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for src, dest in pages.items():
            z.writestr(f"{SPACE}/{dest}", rewrite(src, dest, pages, images))
        for src, dest in images.items():
            z.write(src, f"{SPACE}/{dest}")
    return f"{out}: {len(pages)} pages, {len(images)} images"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-o", "--out", default=str(ROOT / "dist" / "wiki-homelab.zip"))
    print(build(Path(ap.parse_args().out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
