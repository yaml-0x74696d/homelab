"""Docs from the repo's own data. Usage: python3 scripts/docgen [--check] [-v] [--graph FILE]
                                         python3 scripts/docgen --site OUTDIR [--pages] [--values FILE]

Reads public files only (no vault, no private.yml, no Jinja rendering), builds linked objects,
then rewrites the sections between <!-- gen:NAME:start --> and <!-- gen:NAME:end -->:
  playbooks  docs/ansible-layout.md  File, Hosts, Roles from the playbooks, What + How stay hand-written
  whatruns   README.md               the Host cell of the What runs rows that are apps.yml apps
  adrs       README.md               the Decisions list from the ADR titles and Status lines
and whole files:
  docs/generated/apps/<app>.md, docs/generated/hosts/<host>.md, an index in each. docs/generated is
  docgen's alone: a file that shouldn't be there is stale, a normal run deletes it
  ansible/apps/nginx/config/html/graph/graph.json  graph() for the viewer nginx serves
  docs/generated/gaps.md  what the graph v2 classifiers miss (hub.py)
docs/generated/c4.json and c4-views.json are check_c4.py's (docgen has no likec4), docgen only reads them and fails
when one is stale.
Names that point nowhere are errors.
--check writes nothing and exits 1 when a section or file is stale or there's an error.
-v lists what was read and each section with its file and lines.
--graph FILE also writes the graph to FILE.
--site OUTDIR builds the docs hub in OUTDIR/hub and writes nothing in the repo. --pages: for github pages (c4 links
relative), else for nginx (c4 links to app_settings docs_hub_c4_url). --values: the private.yml whose allowlisted keys
(hub.VALUE_KEYS) fill <domain> and co, default private.yml.example.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from extract import C4_JSON, C4_VIEWS_JSON, PLAYBOOKS, extract, first_comment  # noqa: E402
from hub import EXAMPLE_VALUES, GAPS_PAGE, c4_url_of, check_vendor, gaps_page, graph2, load_values, site  # noqa: E402
from link import link  # noqa: E402
from render import (PLAYBOOK_DOC, README, adr_lines, graph, markers, pages,  # noqa: E402
                    playbook_table, replace, section, sync, what_runs)

REPO = Path(__file__).resolve().parent.parent.parent
GRAPH_JSON = "ansible/apps/nginx/config/html/graph/graph.json"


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
    if "--site" in args:
        out = Path(args[args.index("--site") + 1]).resolve()
        target = "pages" if "--pages" in args else "lab"
        values = Path(args[args.index("--values") + 1]) if "--values" in args else REPO / EXAMPLE_VALUES
        for e in m.errors:
            print(f"error: {e}")
        if m.errors:
            sys.exit(1)
        files = site(REPO, m, out, c4_url_of(m, target), target, load_values(values))
        say(f"site: {len(files)} files in {out / 'hub'}")
        sys.exit(0)
    stale = []
    say(f"read: {len(m.hosts)} hosts, {len(m.groups)} groups, {len(m.apps)} apps, {len(m.jobs)} backup jobs, "
        f"{len(m.playbooks)} playbooks, {len(m.adrs)} adrs")

    sections = {
        PLAYBOOK_DOC: [("playbooks", lambda old: playbook_table(m, old, lambda f: first_comment(REPO / PLAYBOOKS / f)))],
        README: [("whatruns", lambda old: what_runs(m, old)), ("adrs", lambda old: adr_lines(m))],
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

    m.errors += check_vendor(REPO)
    files = {**pages(m), GRAPH_JSON: graph(m) + "\n", GAPS_PAGE: gaps_page(graph2(m))}
    stale += sync(REPO, files, check, keep=[C4_JSON, C4_VIEWS_JSON])
    say(f"files: {len(files)} generated")

    if "--graph" in args:
        out = Path(args[args.index("--graph") + 1])
        out.write_text(graph(m) + "\n")
        say(f"graph: {out}")

    for e in m.errors:
        print(f"error: {e}")
    for s in stale:
        print(f"{'stale' if check else 'wrote'}: {s}")
    sys.exit(1 if m.errors or (check and stale) else 0)


main()
