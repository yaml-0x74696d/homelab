"""Outputs from the linked model: sections between markers in the docs, warnings, graph.json."""
import json
import re

from model import App, Group, Host

PLAYBOOK_DOC = "docs/ansible-layout.md"
README = "README.md"
ADR_LINK = "docs/adr/"
ADRS_PER_LINE = 10
PLAYBOOK_HEAD = "| File | Hosts | What | How it's run |\n|---|---|---|---|"
NEW_ROW_HOW = "by hand"
CELL_RE = re.compile(r"(?<!\\)\|")


def markers(name):
    return f"<!-- gen:{name}:start -->", f"<!-- gen:{name}:end -->"


def section(text, name):
    start, end = markers(name)
    i, j = text.find(start), text.find(end)
    if i < 0 or j < i:
        return None
    return text[i + len(start):j]


def replace(text, name, body):
    start, end = markers(name)
    i, j = text.find(start), text.find(end)
    return text[:i + len(start)] + "\n" + body + "\n" + text[j:]


def cells(row):
    return [c.strip() for c in CELL_RE.split(row.strip())[1:-1]]


def hosts_cell(m, pb):
    """groups first in inventory order, then single hosts, so rows compare at a glance"""
    if not pb.plays:
        return "the imported ones"
    rank = {g: i for i, g in enumerate(m.groups)}
    rank.update({h: len(m.groups) + i for i, h in enumerate(m.hosts)})
    names, excluded = set(), []
    for play in pb.plays:
        names |= {h.name for h in play.hosts}
        excluded += [x for x in play.excluded if x not in excluded]
    if not names:
        return "`localhost`"
    if names == {"all"} and excluded:
        return "all but " + ", ".join(f"`{x}`" for x in excluded)
    return ", ".join(f"`{n}`" for n in sorted(names, key=rank.get))


def place(order, f):
    """index for a new row: after the known row that shares the longest name prefix with it
    (deploy-squid.yml next to the other deploy-*), the alphabetically closest of those"""
    def common(a):
        n = 0
        while n < min(len(a), len(f)) and a[n] == f[n]:
            n += 1
        return n
    if not order:
        return 0
    best = max(common(a) for a in order)
    near = [i for i, a in enumerate(order) if common(a) == best]
    before = [i for i in near if order[i] < f]
    return (max(before, key=lambda i: order[i]) + 1) if before else min(near, key=lambda i: order[i])


def playbook_table(m, old, describe):
    """File and Hosts come from the playbooks, What and How stay hand-written.
    Known rows keep their order, a new playbook goes next to its name neighbours with its first comment line"""
    rows, order = {}, []
    for line in (old or "").splitlines():
        c = cells(line) if line.startswith("|") else []
        if len(c) == 4 and c[0].startswith("`"):
            f = c[0].strip("`")
            rows[f] = c
            order.append(f)
    order = [f for f in order if f in m.playbooks]
    for f in sorted(set(m.playbooks) - set(order)):
        order.insert(place(order, f), f)
    out = [PLAYBOOK_HEAD]
    for f in order:
        what, how = (rows[f][2], rows[f][3]) if f in rows else (describe(f), NEW_ROW_HOW)
        out.append(f"| `{f}` | {hosts_cell(m, m.playbooks[f])} | {what} | {how} |")
    return "\n".join(out)


def adr_lines(m):
    items = []
    for a in sorted(m.adrs.values(), key=lambda a: a.num):
        s = f"{a.num:04d} {a.title}"
        if a.status == "Superseded" and a.superseded_by:
            b = a.superseded_by
            s += f" (superseded by [{b.num:04d}]({ADR_LINK}{b.file}))"
        elif a.status != "Accepted":
            s += f" ({a.status.lower()})"
        items.append(s)
    return "\n".join("- " + " · ".join(items[i:i + ADRS_PER_LINE]) for i in range(0, len(items), ADRS_PER_LINE))


def what_runs_warnings(m, readme):
    """README 'What runs' stays hand-written: warn on apps without a row and on a wrong host"""
    rows = []
    for line in readme.split("## What runs", 1)[-1].split("\n## ", 1)[0].splitlines():
        c = cells(line) if line.startswith("|") else []
        if len(c) == 4 and not set(c[0]) <= {"-"}:
            rows.append((re.sub(r"[^a-z0-9]", "", c[1].lower()), c[2]))
    out = []
    for a in sorted(m.apps.values(), key=lambda a: a.name):
        key = re.sub(r"[^a-z0-9]", "", a.name)
        hit = [h for name, h in rows if key in name]
        if not hit:
            out.append(f"{README} What runs: no row for {a.name}")
            continue
        for h in a.hosts:
            if not any(re.search(rf"\b{re.escape(h.name)}\b", cell) for cell in hit):
                out.append(f"{README} What runs: {a.name} runs on {h.name}, the row says {hit[0]}")
    return out


ROOT = "homelab"


def graph(m):
    """nodes and edges for a viewer, ids '<kind>:<name>'.
    parent = the place in the tree the viewer draws in rings: homelab -> pve node -> guest -> app -> container,
    bare metal under homelab, backups under their host. groups, sources, playbooks, roles, adrs have no parent
    (null), they only take part through edges"""
    nodes, edges = [], []
    nodes.append({"id": ROOT, "kind": "root", "name": ROOT, "parent": None})

    def n(kind, name, parent=None, **attrs):
        nodes.append({"id": f"{kind}:{name}", "kind": kind, "name": name, "parent": parent, **attrs})

    def e(a, b, kind):
        edges.append({"from": a, "to": b, "kind": kind})

    ref = lambda o: f"app:{o.name}" if isinstance(o, App) else f"group:{o.name}" if isinstance(o, Group) else f"host:{o.name}" if isinstance(o, Host) else f"source:{o}"
    for x in sorted(m.hosts.values(), key=lambda h: h.name):
        role = "node" if x.name in m.nodes else "guest" if x.node else "bare"
        n("host", x.name, f"host:{x.node.name}" if x.node else ROOT, role=role, groups=sorted(x.groups))
        if x.node:
            e(f"host:{x.name}", f"host:{x.node.name}", "placed_on")
    for g in sorted(m.groups.values(), key=lambda g: g.name):
        n("group", g.name)
        for h in g.hosts:
            e(f"host:{h.name}", f"group:{g.name}", "member_of")
    for s in sorted(m.sources):
        n("source", s)
    for a in sorted(m.apps.values(), key=lambda a: a.name):
        n("app", a.name, f"host:{a.hosts[0].name}" if a.hosts else ROOT,
          routes=[r.host + r.path for r in a.routes], sso=any("authentik" in r.middlewares for r in a.routes),
          secrets=a.secrets)
        for c in a.containers:
            n("container", f"{a.name}/{c}", f"app:{a.name}")
        for h in a.hosts:
            e(f"app:{a.name}", f"host:{h.name}", "runs_on")
        for f in a.allow_from:
            e(ref(f), f"app:{a.name}", "allowed_to")
    for j in m.jobs:
        n("backup", f"{j.host.name}/{j.name}", f"host:{j.host.name}")
        e(f"backup:{j.host.name}/{j.name}", f"host:{j.host.name}", "runs_on")
        if j.app:
            e(f"app:{j.app.name}", f"backup:{j.host.name}/{j.name}", "backed_up_by")
    for pb in sorted(m.playbooks.values(), key=lambda p: p.name):
        n("playbook", pb.name)
        for play in pb.plays:
            for h in play.hosts:
                e(f"playbook:{pb.name}", ref(h), "targets")
            for r in play.roles:
                e(f"playbook:{pb.name}", f"role:{r}", "applies")
        for imp in pb.imports:
            e(f"playbook:{pb.name}", f"playbook:{imp}", "imports")
    for r in sorted({r for pb in m.playbooks.values() for p in pb.plays for r in p.roles}):
        n("role", r)
    for a in sorted(m.adrs.values(), key=lambda a: a.num):
        n("adr", f"{a.num:04d}", title=a.title, status=a.status)
        if a.superseded_by:
            e(f"adr:{a.num:04d}", f"adr:{a.superseded_by.num:04d}", "superseded_by")
    return json.dumps({"nodes": nodes, "edges": edges}, indent=1)
