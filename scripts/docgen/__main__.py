"""Docs from the repo's own data. Usage: python3 scripts/docgen [--check] [-v] [--graph FILE]

Reads public files only (no vault, no private.yml, no Jinja rendering), builds linked objects,
then rewrites the sections between <!-- gen:NAME:start --> and <!-- gen:NAME:end -->:
  playbooks  docs/ansible-layout.md  File + Hosts from the playbooks, What + How stay hand-written
  adrs       README.md               the Decisions list from the ADR titles and Status lines
Names that point nowhere are errors. Warnings (README What runs out of step) only print.
--check writes nothing and exits 1 when a section is stale or there's an error.
-v lists what was read and each section with its file and lines.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from extract import PLAYBOOKS, extract, first_comment  # noqa: E402
from link import link  # noqa: E402
from render import (PLAYBOOK_DOC, README, adr_lines, graph, markers,  # noqa: E402
                    playbook_table, replace, section, what_runs_warnings)

REPO = Path(__file__).resolve().parent.parent.parent


def lines_of(text, name):
    """1-based line numbers of a section's start and end marker"""
    start, end = markers(name)
    return text[:text.find(start)].count("\n") + 1, text[:text.find(end)].count("\n") + 1


def main():
    args = sys.argv[1:]
    check = "--check" in args
    verbose = "-v" in args or "--verbose" in args
    say = print if verbose else (lambda *a: None)
    m = link(extract(REPO))
    stale = []
    say(f"read: {len(m.hosts)} hosts, {len(m.groups)} groups, {len(m.apps)} apps, {len(m.jobs)} backup jobs, "
        f"{len(m.playbooks)} playbooks, {len(m.adrs)} adrs")

    sections = {
        PLAYBOOK_DOC: [("playbooks", lambda old: playbook_table(m, old, lambda f: first_comment(REPO / PLAYBOOKS / f)))],
        README: [("adrs", lambda old: adr_lines(m))],
    }
    for rel, parts in sections.items():
        path = REPO / rel
        text = new = path.read_text()
        for name, build in parts:
            old = section(new, name)
            if old is None:
                m.errors.append(f"{rel}: no <!-- gen:{name}:start/end --> markers")
                continue
            new = replace(new, name, build(old))
            a, b = lines_of(new, name)
            state = "unchanged" if section(new, name) == old else "stale" if check else "updated"
            say(f"section {name}: {rel}:{a}-{b}, {state}")
        if new != text:
            stale.append(rel)
            if not check:
                path.write_text(new)

    if "--graph" in args:
        out = Path(args[args.index("--graph") + 1])
        out.write_text(graph(m) + "\n")
        say(f"graph: {out}")

    for w in what_runs_warnings(m, (REPO / README).read_text()):
        print(f"warning: {w}")
    for e in m.errors:
        print(f"error: {e}")
    for s in stale:
        print(f"{'stale' if check else 'wrote'}: {s}")
    sys.exit(1 if m.errors or (check and stale) else 0)


main()
