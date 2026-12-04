"""Docs from the repo's own data. Usage: python3 scripts/docgen [--check] [--graph FILE]

Reads public files only (no vault, no private.yml, no Jinja rendering), builds linked objects,
then rewrites the sections between <!-- gen:NAME:start --> and <!-- gen:NAME:end -->:
  playbooks  docs/ansible-layout.md  File + Hosts from the playbooks, What + How stay hand-written
  adrs       README.md               the Decisions list from the ADR titles and Status lines
Names that point nowhere are errors. Warnings (README What runs out of step) only print.
--check writes nothing and exits 1 when a section is stale or there's an error.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from extract import PLAYBOOKS, extract, first_comment  # noqa: E402
from link import link  # noqa: E402
from render import (PLAYBOOK_DOC, README, adr_lines, graph,  # noqa: E402
                    playbook_table, replace, section, what_runs_warnings)

REPO = Path(__file__).resolve().parent.parent.parent


def main():
    args = sys.argv[1:]
    check = "--check" in args
    m = link(extract(REPO))
    stale = []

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
        if new != text:
            stale.append(rel)
            if not check:
                path.write_text(new)

    if "--graph" in args:
        Path(args[args.index("--graph") + 1]).write_text(graph(m) + "\n")

    for w in what_runs_warnings(m, (REPO / README).read_text()):
        print(f"warning: {w}")
    for e in m.errors:
        print(f"error: {e}")
    for s in stale:
        print(f"{'stale' if check else 'wrote'}: {s}")
    sys.exit(1 if m.errors or (check and stale) else 0)


main()
