#!/usr/bin/env python3
"""Check architecture/*.c4 against the house style and the config. Usage: check_c4.py [--write-json] [repo-or-architecture-dir]

Runs `likec4 export json` and checks the parsed model, so syntax errors surface
from likec4 itself. Run `likec4 validate` first.
Drift: every app in apps.yml has an element (id's last segment, or metadata app), deployed on the
hosts apps.yml names, and every guest in guest_nodes sits on that node. C4 ids drop the dash (pod1 = pod-1).
docs/generated/c4.json: the slice of the export docgen reads (it has no node for likec4), c4-views.json: every view
laid out, trimmed to what the hub needs to draw it. The check fails when one is stale, --write-json only rewrites
them (the commit hook) and skips the checks.
"""
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent / "docgen"))
from extract import C4_JSON, C4_VIEWS_JSON, c4_digest  # noqa: E402

LIKEC4 = "likec4"
EXPORT_TIMEOUT_S = 120
ID_RE = re.compile(r"^[a-z][a-z0-9-]*$")
# kinds that must run somewhere unless #parked
DEPLOYABLE = {"container", "ui", "db", "cache", "store", "app"}
SKIP_TAGS = {"parked"}
# whole system is abstract plumbing (controller, proxmox api, ...)
ABSTRACT_SYSTEM_TAG = "ops"
APPS_MAP = "ansible/group_vars/all/apps.yml"
NETWORK = "ansible/group_vars/all/network.yml"
GUEST_KINDS = {"vm", "lxc"}
NODE_KIND = "node"

errors, warnings = [], []


def load(arch):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "model.json"
        r = subprocess.run([LIKEC4, "export", "json", "-o", str(out), str(arch)],
                           capture_output=True, text=True, timeout=EXPORT_TIMEOUT_S)
        if r.returncode or not out.exists():
            sys.exit(f"likec4 export failed:\n{r.stdout}{r.stderr}")
        data = json.loads(out.read_text())
    return data[0] if isinstance(data, list) else data


def ancestors(eid):
    parts = eid.split(".")
    return [".".join(parts[:i]) for i in range(1, len(parts))]


def parent(eid):
    return eid.rsplit(".", 1)[0] if "." in eid else None


def text(v):
    return v.get("txt", v.get("md", "")) if isinstance(v, dict) else (v or "")


def slim(p, repo):
    """what docgen needs: elements, where they're deployed, relations with kinds, the views they're in. sorted"""
    views = {}
    for vid, v in p["views"].items():
        for n in v["nodes"]:
            ref = n.get("modelRef") or n.get("deploymentRef")
            if ref:
                views.setdefault(ref, set()).add(vid)
    elements = {}
    for eid, e in sorted(p["elements"].items()):
        x = {"kind": e["kind"], "title": e.get("title", "")}
        if e.get("tags"):
            x["tags"] = sorted(e["tags"])
        if (e.get("metadata") or {}).get("app"):
            x["app"] = e["metadata"]["app"]
        if views.get(eid):
            x["views"] = sorted(views[eid])
        elements[eid] = x
    nodes, instances = {}, {}
    for did, d in sorted(p["deployments"]["elements"].items()):
        if "element" in d:
            instances[did] = d["element"]
        else:
            nodes[did] = {"kind": d.get("kind", ""), "title": d.get("title", "")}
            if views.get(did):
                nodes[did]["views"] = sorted(views[did])
    relations = sorted(({"from": r["source"]["model"], "to": r["target"]["model"], "kind": r.get("kind") or "",
                         "title": r.get("title") or ""} for r in p["relations"].values()),
                       key=lambda r: (r["from"], r["to"], r["kind"], r["title"]))
    views_meta = {vid: {"type": v["_type"], "title": v.get("title") or vid} for vid, v in sorted(p["views"].items())}
    return json.dumps({"digest": c4_digest(repo), "elements": elements, "nodes": nodes, "instances": instances,
                       "relations": relations, "views": views_meta}, indent=1, sort_keys=True) + "\n"


STEP_RE = re.compile(r"^step-(\d+)(?::(.+))?$")   # dynamic view edges: step-03, step-01:alt.01:when.02


def num(v):
    return round(v) if isinstance(v, (int, float)) else v


def slim_views(p, repo):
    """the laid out views for the hub to draw. numbers rounded, nodes and edges sorted by id.
    step: a dynamic view's order, from the edge id likec4 gives each step (step-NN), branch: the alt/when part"""
    out = []
    for vid, v in sorted(p["views"].items()):
        nodes = []
        for n in sorted(v["nodes"], key=lambda n: n["id"]):
            x = {"id": n["id"], "title": n.get("title", ""), "kind": n.get("kind", ""), "shape": n.get("shape", ""),
                 "color": n.get("color", ""), "parent": n.get("parent"),
                 "ref": n.get("modelRef") or n.get("deploymentRef")}
            x.update({k: num(n[k]) for k in ("x", "y", "width", "height")})
            if n.get("technology"):
                x["technology"] = n["technology"]
            nodes.append(x)
        edges = []
        for e in sorted(v["edges"], key=lambda e: e["id"]):
            x = {"id": e["id"], "source": e["source"], "target": e["target"], "label": e.get("label") or "",
                 "points": [[num(a), num(b)] for a, b in e.get("points") or []], "color": e.get("color", ""),
                 "line": e.get("line", ""), "head": e.get("head", "")}
            st = STEP_RE.match(e["id"]) if v["_type"] == "dynamic" else None
            if st:
                x["step"] = int(st.group(1))
                if st.group(2):
                    x["branch"] = st.group(2)
            edges.append(x)
        out.append({"id": vid, "title": v.get("title") or vid, "kind": v["_type"], "description": text(v.get("description")),
                    "bounds": {k: num(b) for k, b in (v.get("bounds") or {}).items()}, "nodes": nodes, "edges": edges})
    return json.dumps({"digest": c4_digest(repo), "views": out}, indent=1, sort_keys=True) + "\n"


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    root = Path(args[0] if args else ".").resolve()
    arch = root if (root / "likec4.config.json").exists() else root / "architecture"
    repo = root if arch != root else root.parent
    p = load(arch)
    for rel, want in ((C4_JSON, slim(p, repo)), (C4_VIEWS_JSON, slim_views(p, repo))):
        out = repo / rel
        if out.exists() and out.read_text() == want:
            continue
        if "--write-json" in sys.argv:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(want)
            print(f"wrote {rel}")
        else:
            err(rel, "stale, run python3 scripts/check_c4.py --write-json")
    if "--write-json" in sys.argv:
        return
    els, rels = p["elements"], p["relations"]
    tags = {k: set(v.get("tags") or []) for k, v in els.items()}

    for eid, e in els.items():
        for seg in eid.split("."):
            if not ID_RE.match(seg):
                err(eid, f"id segment '{seg}' must be lowercase kebab")
        d = text(e.get("description"))
        if d.rstrip().endswith("."):
            err(eid, "description ends with a period")
        # hostnames like pod-1/2/3 may lead lowercase
        if d and d[0].islower() and not re.match(r"^\S*[-0-9/]", d):
            err(eid, "description should start uppercase")

    for r in rels.values():
        s, t = r["source"]["model"], r["target"]["model"]
        title = r.get("title") or ""
        if not title and parent(s) != parent(t):
            err(f"{s} -> {t}", "relationship between different parents needs a label")
        if title:
            first = title.split()[0]
            if first[0].isupper() and not first.isupper():
                err(f"{s} -> {t}", f"label '{title}' should start lowercase")

    deployed = {inst["element"] for inst in p["deployments"]["elements"].values() if "element" in inst}
    for eid, e in els.items():
        if e["kind"] not in DEPLOYABLE or tags[eid] & SKIP_TAGS:
            continue
        if any(ABSTRACT_SYSTEM_TAG in tags[a] and els[a]["kind"] == "system" for a in ancestors(eid)):
            continue
        linked = {eid, *ancestors(eid)}
        if not linked & deployed and not any(d.startswith(eid + ".") for d in deployed):
            warn(eid, "not deployed anywhere (instanceOf) and not #parked")

    systems = [k for k, v in els.items() if v["kind"] == "system" and ABSTRACT_SYSTEM_TAG not in tags[k]]
    view_of = {v.get("viewOf") for v in p["views"].values() if v["_type"] == "element"}
    for s in systems:
        if s not in view_of:
            warn(s, "system has no container view (view ... of ...)")

    for vid, v in p["views"].items():
        if v["_type"] != "element":
            continue
        for n in v["nodes"]:
            if not n["children"] and not n["inEdges"] and not n["outEdges"]:
                warn(f"view {vid}", f"'{n['id']}' has no edges in this view")

    drift(p, repo)

    for line in errors:
        print(f"ERROR {line}")
    for line in warnings:
        print(f"WARN  {line}")
    print(f"{len(els)} elements, {len(rels)} relations, {len(errors)} errors, {len(warnings)} warnings")
    sys.exit(1 if errors else 0)


def short(eid):
    """last id segment, dashes dropped: home.pve1.pod1 and pod-1 both give pod1"""
    return eid.rsplit(".", 1)[-1].replace("-", "")


def drift(p, repo):
    """deployment vs apps.yml and guest_nodes"""
    apps = (yaml.safe_load((repo / APPS_MAP).read_text()) or {}).get("apps") or {}
    guest_nodes = (yaml.safe_load((repo / NETWORK).read_text()) or {}).get("guest_nodes") or {}
    els, deps = p["elements"], p["deployments"]["elements"]

    for name, a in apps.items():
        meta = [k for k, e in els.items() if (e.get("metadata") or {}).get("app") == name]
        ids = meta or [k for k in els if k.rsplit(".", 1)[-1] == name]
        if not ids:
            err(f"apps.yml {name}", "no C4 element (id ending in the app key, or metadata { app '%s' })" % name)
            continue
        want = {h.replace("-", "") for h in a.get("hosts") or [a["host"]]}
        on = {short(parent(d)) for d, inst in deps.items() if inst.get("element") in ids}
        for h in sorted(want - on):
            err(f"apps.yml {name}", f"runs on {h}, no instance of {', '.join(ids)} there")
        for h in sorted(on - want):
            err(f"apps.yml {name}", f"C4 deploys {', '.join(ids)} on {h}, apps.yml doesn't")

    guests = {short(d): d for d, n in deps.items() if n.get("kind") in GUEST_KINDS}
    for g, node in guest_nodes.items():
        d = guests.pop(g.replace("-", ""), None)
        if d is None:
            err(f"guest_nodes {g}", "no vm or lxc deployment node for it")
            continue
        up = [a for a in ancestors(d) if deps.get(a, {}).get("kind") == NODE_KIND]
        if not up or short(up[-1]) != node.replace("-", ""):
            err(d, f"guest_nodes puts {g} on {node}, C4 on {short(up[-1]) if up else 'no node'}")
    for s, d in sorted(guests.items()):
        err(d, "vm or lxc not in guest_nodes")


def err(where, msg):
    errors.append(f"{where}: {msg}")


def warn(where, msg):
    warnings.append(f"{where}: {msg}")


if __name__ == "__main__":
    main()
