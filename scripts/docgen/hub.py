"""graph v2 and the docs hub site.

graph v2: hosts, apps, and the services the c4 deployment runs that aren't apps (traefik, adguard, pbs).
edges go provider -> dependent ("to needs from") with a severity, every app, service and host gets a score:
what breaks when it dies. classifiers only read data (apps.yml, unit templates, c4.json), a missing piece
is a gap, never a guess.
site: hub/index.html, hub/v*/ and hub/vendor/ from web/, hub/data/graph.json + docs.json + c4-views.json (with graph_id)
+ sources.json, hub/docs/ copies of the md, hub/src/ the playbooks and their roles. pages also gets an example
data/versions.json, the lab's comes from roles/app_versions.
"""
import hashlib
import html
import json
import re
import shutil
import subprocess

import yaml

from extract import (ADR_DIR, ADR_STATUS_RE, TOUCHES_NONE, APP_SETTINGS, C4_JSON, C4_VIEWS_JSON, HOST_VARS, INVENTORY, NETWORK,
                     PBS_KEYS, PLAYBOOKS)
from model import App
from render import GEN_DIR, GEN_HEAD, ROOT, deployed_by, pages

SCHEMA = 3
ROOT_NAME = "data center"
WEIGHTS = {"gone": 3, "access": 2, "remote": 0.5, "read": 0.5, "protect": 0}
ONE_HOP = ("remote", "read", "protect")   # these stop at the node they reach, remote: only the vpn way in is lost
SEVERITY = {"placed_on": "gone", "runs_on": "gone", "routes": "access", "dns": "access", "sso": "access",
            "vpn": "remote", "reads": "read", "push": "read", "backup": "read", "stores": "gone", "logs": "protect",
            "egress": "access"}   # anything else: meta
META = "meta"
# c4 relation kinds docgen classifies, a -[kind]-> b. the rest (untyped, oidc, wg, ...) have their own rules or stay gaps
STORE_KIND = "virtiofs"   # b holds a's data: stores b -> a
LOG_KIND = "relp"         # a ships its logs to b: logs b -> the hosts running a
CLIENT_KINDS = ("http", "https", "mqtt", "scrape")   # a calls b: reads b -> a, or egress when b is in the egress system
FILE_KIND = "file"       # b reads a's files: reads a -> b
BACKUP_KIND = "backup"   # a, the backup client, backs up b: backup b -> pbs
COPY_KIND = "copy"       # b holds a verified copy of a: backup a -> b, protect
EGRESS_SYSTEM = "egress"
SYSTEM = "system"   # c4 kind: a group of containers, no host of its own
REPO_URL_KEY = "semaphore_repo_url"   # app_settings.yml, the public repo
REPO_BRANCH = "main"
# a person's relation of this kind into a service makes that service the entry for every route
ENTRY_KINDS = {"https": "routes", "dns": "dns"}
PEOPLE = {"actor", "device"}
VPN_KIND = "wg"        # a person's wg relation into an element: the host it runs on routes vpn traffic
VPN_SOURCE = "vpn"     # app_sources: the whole overlay, its traffic comes in through the routing peer
OIDC_KIND = "oidc"
OPS_TAG = "ops"        # c4 host plumbing (node-exporter, rsyslog, ...), not a service
SERVICE_KINDS = {"container", "ui", "db", "cache", "store", "app"}   # c4 element kinds that run, check_c4's DEPLOYABLE
# the hub's layer filter. a host's layer is its c4 deployment node kind, an app's its runtime.
# a service is never podman, every podman app is in apps.yml
HOST_LAYERS = {"node": "metal", "host": "metal", "vm": "vm", "lxc": "lxc"}
PODMAN_LAYER = "podman"
NATIVE_LAYER = "native"
BACKUP_SERVICE = PBS_KEYS[0].split("_")[0]   # pbs_jobs go to the pbs service
DB_IMAGES = ("postgres", "mariadb", "mysql", "mongo")
CACHE_IMAGES = ("redis", "valkey", "memcached", "keydb")
INFRA_SUFFIX = "-infra"   # podman pod infra container, never shown
GAPS_PAGE = f"{GEN_DIR}/gaps.md"
ROLES = "ansible/roles"
ROLE_DIRS = ("tasks", "handlers", "defaults", "vars", "templates", "meta")   # what the hub's file preview shows
VAULT_HEAD = "$ANSIBLE_VAULT"
SECRET_DIRS = ("secrets", "private")
SOPS_RE = re.compile(r"^sops:|\"sops\":\s*\{|ENC\[AES256_GCM", re.M)

WEB_HUB = "web/hub"
WEB_VENDOR = "web/vendor"
SUMS = "SHA256SUMS"
VERSION_RE = re.compile(r"^v(\d+)$")
TITLE_RE = re.compile(r"^# (.+)$", re.M)
DOC_ROOTS = ("README.md", "docs/")
# the versions page, paths from a hub/v<N>/ page: the lab's live /versions/, on pages an example next to the hub
VERSIONS_PATH = {"lab": "../../versions/", "pages": "../versions/"}
C4_URL_KEY = "docs_hub_c4_url"   # app_settings.yml: the public likec4 site, for the hub on nginx
PAGES_C4_URL = "../../"          # on pages the hub sits inside the likec4 site, from hub/v1/ that's the root
TARGETS = ("lab", "pages")
# private.yml keys the site build fills into <key> placeholders, link targets only. never a vault value.
# the committed files keep the placeholders, only --site output gets values
VALUE_KEYS = ("domain",)
EXAMPLE_VALUES = "ansible/group_vars/all/private/private.yml.example"   # pages and the default; the lab passes private.yml
FAVICON = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Crect width='16' "
           "height='16' rx='3' fill='%23141414'/%3E%3Cpath d='M4 4l4 8 4-8' fill='none' stroke='%23ee0000' "
           "stroke-width='2'/%3E%3C/svg%3E")   # roles/app_versions' icon


def flat(s):
    """c4 ids drop the dash: pod1 = pod-1"""
    return s.replace("-", "")


def ancestors(eid):
    """eid's parents, nearest first"""
    parts = eid.split(".")
    return [".".join(parts[:i]) for i in range(len(parts) - 1, 0, -1)]


def doc_of(gen, path, exists):
    """the generated page, once docgen has written it"""
    return {"doc": path} if path in gen and exists(path) else {}


def helper_role(image):
    base = image.rsplit("/", 1)[-1]
    return "db" if any(k in base for k in DB_IMAGES) else "cache" if any(k in base for k in CACHE_IMAGES) else "helper"


def graph2(m, c4_url="", target=TARGETS[0], repo=None, c4_ids=None):
    """the graph as a dict: meta, nodes, edges, gaps. an app or service on more than one host is one node per host,
    app:<name>@<host>. repo: paths only when the file is there. c4_ids: filled with c4 element/deployment node -> graph id"""
    nodes, edges, gaps, seen = [], [], [], set()
    c4 = m.c4 or {"elements": {}, "nodes": {}, "instances": {}, "relations": []}
    els, rels = c4["elements"], c4["relations"]

    def gap(what, where, fix):
        g = {"what": what, "where": where, "fix": fix}
        if g not in gaps:
            gaps.append(g)

    def edge(a, b, kind, severity=None):
        if (a, b, kind) not in seen:
            seen.add((a, b, kind))
            edges.append({"from": a, "to": b, "kind": kind, "severity": severity or SEVERITY.get(kind, META)})

    if m.c4 is None:
        gap("no c4 export, no services, routes or dns", C4_JSON, "run python3 scripts/check_c4.py --write-json")

    # c4 elements -> apps (metadata app wins, else the id's last segment, like check_c4)
    app_els = {}
    for a in m.apps.values():
        ids = [k for k, e in els.items() if e.get("app") == a.name] or [k for k in els if k.rsplit(".", 1)[-1] == a.name]
        app_els.update({k: a.name for k in ids})
        if m.c4 is not None and not ids:
            gap(f"app {a.name} has no c4 element", "architecture/model.c4",
                f"an element with id ending in {a.name}, or metadata {{ app '{a.name}' }}")
    by_flat = {flat(h): h for h in m.hosts}

    def dnode_host(did):
        for d in [did] + ancestors(did):
            if flat(d.rsplit(".", 1)[-1]) in by_flat:
                return m.hosts[by_flat[flat(d.rsplit(".", 1)[-1])]]
        return None

    def tagged_ops(eid):
        return any(OPS_TAG in els.get(x, {}).get("tags", []) for x in [eid] + ancestors(eid))

    # services: deployed c4 elements that aren't an app or part of one
    svc_of, svc_hosts = {}, {}
    for inst, eid in sorted(c4["instances"].items()):
        if any(x in app_els for x in [eid] + ancestors(eid)):
            continue
        e = els.get(eid, {})
        if e.get("kind") not in SERVICE_KINDS or tagged_ops(eid):
            continue
        h = dnode_host(inst.rsplit(".", 1)[0])
        if h is None:
            gap(f"c4 {eid} is deployed on {inst.rsplit('.', 1)[0]}, no host by that name", "architecture/deployment.c4",
                "a deployment node named after the inventory host")
            continue
        svc_hosts.setdefault(eid, [])
        if h not in svc_hosts[eid]:
            svc_hosts[eid].append(h)
    short = [eid.rsplit(".", 1)[-1] for eid in svc_hosts]
    for eid in svc_hosts:
        s = eid.rsplit(".", 1)[-1]
        svc_of[eid] = s if short.count(s) == 1 and s not in m.apps else eid.replace(".", "-")

    def owner(eid):
        """the graph node a c4 element belongs to"""
        for x in [eid] + ancestors(eid):
            if x in app_els:
                return f"app:{app_els[x]}"
            if x in svc_of:
                return f"service:{svc_of[x]}"
        return None

    def kind_of(eid):
        return els.get(eid, {}).get("kind")

    def hosts_running(eid):
        """hosts with an instance of eid or one of its parents"""
        mine = {eid, *ancestors(eid)}
        return {h.name for inst, x in c4["instances"].items() if x in mine
                for h in [dnode_host(inst.rsplit(".", 1)[0])] if h}

    # entry services: a person's https / dns lands on them (traefik, adguard)
    entries = {}
    for r in rels:
        if r["kind"] in ENTRY_KINDS and kind_of(r["from"]) in PEOPLE:
            o = owner(r["to"])
            if o is None or not o.startswith("service:"):
                continue   # an app a person opens is just a routed app, the entry is infra in front of them
            entries.setdefault(ENTRY_KINDS[r["kind"]], [])
            if o not in entries[ENTRY_KINDS[r["kind"]]]:
                entries[ENTRY_KINDS[r["kind"]]].append(o)
    if m.c4 is not None:
        for k, kind in ENTRY_KINDS.items():
            if kind not in entries:
                gap(f"no c4 service a person reaches over {k}, no {kind} edges", "architecture/model.c4",
                    f"a {k} relation from an actor to the service")
    router_hosts = {h for o in entries.get("routes", []) for eid, s in svc_of.items() if o == f"service:{s}"
                    for h in hosts_running(eid)}
    # vpn: a service (not an app, like the netbird server) a person tunnels into over wg. host -> service
    vpn_hosts = {}
    for r in rels:
        o = owner(r["to"])
        if r["kind"] == VPN_KIND and kind_of(r["from"]) in PEOPLE and o and o.startswith("service:"):
            vpn_hosts.update({h: o for h in hosts_running(r["to"])})

    pbs = f"service:{BACKUP_SERVICE}" if BACKUP_SERVICE in svc_of.values() else None
    # one node per copy: base id -> the hosts it runs on, when that's more than one
    multi = {f"app:{a.name}": [h.name for h in a.hosts] for a in m.apps.values() if len(a.hosts) > 1}
    multi.update({f"service:{s}": [h.name for h in svc_hosts[eid]] for eid, s in svc_of.items() if len(svc_hosts[eid]) > 1})

    def on(bid, host):
        return f"{bid}@{host}" if bid in multi else bid

    def ids(bid):
        return [on(bid, h) for h in multi[bid]] if bid in multi else [bid]

    def base(nid):
        return nid.split("@", 1)[0]

    # nodes
    nodes.append({"id": ROOT, "kind": "root", "name": ROOT_NAME, "parent": None})

    def node(kind, name, parent=None, nid=None, **attrs):
        nodes.append({"id": nid or f"{kind}:{name}", "kind": kind, "name": name, "parent": parent, **attrs})

    def exists(path):
        return repo is None or (repo / path).exists()

    def at(path):
        return {"path": path} if path and exists(path) else {}

    gen_pages = pages(m)

    host_dnode = {}
    for did in c4["nodes"]:
        if flat(did.rsplit(".", 1)[-1]) in by_flat:
            host_dnode[by_flat[flat(did.rsplit(".", 1)[-1])]] = did
    for x in sorted(m.hosts.values(), key=lambda h: h.name):
        role = "node" if x.name in m.nodes else "guest" if x.node else "bare"
        extra = {"c4": host_dnode[x.name], "c4_views": c4["nodes"][host_dnode[x.name]].get("views", [])} \
            if x.name in host_dnode else {"c4_views": []}
        layer = HOST_LAYERS.get(c4["nodes"][host_dnode[x.name]].get("kind")) if x.name in host_dnode else None
        if layer:
            extra["layer"] = layer
        elif m.c4 is not None:
            gap(f"host {x.name} has no layer, no c4 deployment node of kind {', '.join(HOST_LAYERS)}",
                "architecture/deployment.c4", f"a vm, lxc, node or host deployment node named {x.name}")
        if x.os:
            extra.update(os=x.os, **({"os_version": x.os_version} if x.os_version else {}))
        else:
            gap(f"host {x.name} has no os", NETWORK, f"guest_os.{x.name}")
        node("host", x.name, f"host:{x.node.name}" if x.node else ROOT, role=role, groups=sorted(x.groups), **extra,
             **at(f"{HOST_VARS}/{x.name}.yml"), **doc_of(gen_pages, f"{GEN_DIR}/hosts/{x.name}.md", exists))
        if x.node:
            edge(f"host:{x.node.name}", f"host:{x.name}", "placed_on")
    # the pve cluster: a mesh between the nodes, one edge per pair. meta, one node down keeps quorum
    pve = sorted(m.nodes)
    for i, x in enumerate(pve):
        for y in pve[i + 1:]:
            edge(f"host:{x}", f"host:{y}", "cluster")
    for g in sorted(m.groups.values(), key=lambda g: g.name):
        node("group", g.name, **at(INVENTORY))
        for h in g.hosts:
            edge(f"host:{h.name}", f"group:{g.name}", "member_of")

    sso_providers = sorted({mw for a in m.apps.values() for r in a.routes for mw in r.middlewares if mw in m.apps})
    c4_oidc = {(owner(r["from"]), owner(r["to"])) for r in rels if r["kind"] == OIDC_KIND}
    apps_sorted = sorted(m.apps.values(), key=lambda a: a.name)
    for a in apps_sorted:
        el = sorted(k for k, v in app_els.items() if v == a.name)
        via = []
        for p in sso_providers:
            if p == a.name:
                continue
            pa = m.apps[p]
            fwd = any(p in r.middlewares for r in a.routes)
            oidc = bool(set(a.addhosts) & {r.host for r in pa.routes})
            if fwd:
                via.append("forward-auth")
            if oidc:
                via.append("oidc")
            if fwd or oidc:
                edge(f"app:{p}", f"app:{a.name}", "sso")
            if m.c4 is not None:
                in_c4 = (f"app:{a.name}", f"app:{p}") in c4_oidc
                if in_c4 and not oidc:
                    gap(f"c4 has {a.name} log in at {p} over oidc, no AddHost={pa.routes[0].host}. marker",
                        a.dir or "ansible/apps/", f"AddHost={pa.routes[0].host}.<domain> in its unit template, or drop the c4 relation")
                if oidc and not in_c4:
                    gap(f"{a.name} pins {p}'s host (oidc), c4 has no oidc relation", "architecture/model.c4",
                        f"{a.name} -> {p} 'login' with kind oidc")
        attrs = {"runtime": a.runtime, "routes": [r.host + r.path for r in a.routes],
                 "urls": [f"https://{r.host}.<domain>{r.path}" for r in a.routes], "sso": bool(via),
                 "sso_via": sorted(set(via)), "secrets": a.secrets,
                 "helpers": [{"name": c, "role": helper_role(a.images.get(c, ""))} for c in a.containers
                             if c != a.name and not c.endswith(INFRA_SUFFIX)],
                 "playbooks": [f"playbook:{p}" for p in deployed_by(m, a)]}
        if a.tier is not None:
            attrs["tier"] = a.tier
        if a.runtime == PODMAN_LAYER:
            attrs["layer"] = PODMAN_LAYER
        attrs["c4_views"] = els[el[0]].get("views", []) if el else []
        if el:
            attrs["c4"] = el[0]
        attrs.update(**at(a.dir), **doc_of(gen_pages, f"{GEN_DIR}/apps/{a.name}.md", exists))
        bid = f"app:{a.name}"

        def jobs_on(hs):
            return [{"name": j.name, "host": j.host.name, **({"store": pbs} if pbs else {}),
                     "containers": [j.container] if j.container else []} for j in a.jobs if j.host.name in hs]
        if bid in multi:
            for h in a.hosts:
                node("app", a.name, f"host:{h.name}", on(bid, h.name), instance_of=bid, **attrs, backups=jobs_on({h.name}))
        else:
            node("app", a.name, f"host:{a.hosts[0].name}" if a.hosts else ROOT, **attrs,
                 backups=jobs_on({h.name for h in a.hosts}))
        for h in a.hosts:
            edge(f"host:{h.name}", on(bid, h.name), "runs_on")

    for eid, s in sorted(svc_of.items(), key=lambda x: x[1]):
        hs, bid = svc_hosts[eid], f"service:{s}"
        attrs = {"title": els[eid].get("title", s), "c4": eid, "c4_views": els[eid].get("views", []),
                 "layer": NATIVE_LAYER}
        for h in hs if bid in multi else hs[:1]:
            node("service", s, f"host:{h.name}", on(bid, h.name), **({"instance_of": bid} if bid in multi else {}), **attrs)
        for h in hs:
            edge(f"host:{h.name}", on(bid, h.name), "runs_on")

    # routes, dns: every app with a route. the c4 should agree for routes
    for a in apps_sorted:
        if not a.routes:
            continue
        for kind in ENTRY_KINDS.values():
            for o in entries.get(kind, []):
                edge(o, f"app:{a.name}", kind)
        for o in entries.get("routes", []):
            if m.c4 is not None and not any(owner(r["from"]) == o and owner(r["to"]) == f"app:{a.name}" for r in rels):
                gap(f"{a.name} has a route, c4 has no relation from {o.split(':', 1)[1]} to it", "architecture/model.c4",
                    f"{o.split(':', 1)[1]} -> {a.name} 'routes'")

    # allow_from: an app = it reads this one (dashboard), a source = ingress, vpn or a host that pushes
    def source_host(s):
        var = m.source_vars.get(s)
        if var is None:
            return None
        hit = [h for h in m.hosts.values() if h.ip_var == var]
        if hit:
            return hit[0]
        name = var.removesuffix("_ip")
        return m.hosts.get(by_flat.get(flat(name)) or "", None) if flat(name) in by_flat else None

    for a in apps_sorted:
        for f in a.allow_from:
            if isinstance(f, App):
                edge(f"app:{a.name}", f"app:{f.name}", "reads")
                continue
            if f == VPN_SOURCE and vpn_hosts:
                for o in sorted(set(vpn_hosts.values())):
                    edge(o, f"app:{a.name}", "vpn")
                continue
            h = source_host(f)
            if h is None:
                users = sorted(x.name for x in m.apps.values() if f in x.allow_from)
                gap(f"source {f} is no host, can't tell ingress, vpn or push (allowed by {', '.join(users)})",
                    "ansible/group_vars/all/app_settings.yml", f"app_sources.{f} as a host's ip var, or a c4 relation")
            elif h.name in router_hosts:
                pass   # the ingress itself, the routes edges carry it
            elif h.name in vpn_hosts:
                edge(vpn_hosts[h.name], f"app:{a.name}", "vpn")
            else:
                edge(f"host:{h.name}", f"app:{a.name}", "push")   # the host pushes in, a dead host means a lost push

    # backups: pbs -> the app of each job
    if m.jobs and pbs is None:
        gap(f"no c4 service named {BACKUP_SERVICE} for the backup jobs", "architecture/deployment.c4",
            f"deploy the {BACKUP_SERVICE} element on its host")
    for j in m.jobs:
        if j.app is None:
            gap(f"backup job {j.name} on {j.host.name} has no app", f"ansible/host_vars/{j.host.name}.yml",
                "app: <key> on the job, or leave it as a host backup")
            continue
        if j.by_name:
            gap(f"backup job {j.name} on {j.host.name} matched to app {j.app.name} by its name",
                f"ansible/host_vars/{j.host.name}.yml", f"app: {j.app.name} on the job")
        if pbs:
            edge(pbs, on(f"app:{j.app.name}", j.host.name), "backup")

    # apps with no route need a reason: let in from something besides the ingress, extra ports, or c4 relations
    for a in apps_sorted:
        if a.routes:
            continue
        other = [f for f in a.allow_from if isinstance(f, App) or (source_host(f) or a).name not in router_hosts]
        talks = any(owner(r["from"]) == f"app:{a.name}" or owner(r["to"]) == f"app:{a.name}" for r in rels)
        if not (other or a.extra_ports or talks):
            gap(f"app {a.name} has no route and nothing says why", "ansible/group_vars/all/apps.yml",
                "a route, or a c4 relation that shows what it does")
    if any(a.tier is not None for a in m.apps.values()):
        for a in apps_sorted:
            if a.tier is None:
                gap(f"app {a.name} has no tier", "ansible/group_vars/all/apps.yml", "tier: on the app")

    # meta: playbooks, roles, adrs
    ref = {"Group": "group", "Host": "host"}
    for pb in sorted(m.playbooks.values(), key=lambda p: p.name):
        node("playbook", pb.name, **at(f"{PLAYBOOKS}/{pb.name}"))
        for play in pb.plays:
            for h in play.hosts:
                edge(f"playbook:{pb.name}", f"{ref[type(h).__name__]}:{h.name}", "targets")
            for r in play.roles:
                edge(f"playbook:{pb.name}", f"role:{r}", "applies")
        for imp in pb.imports:
            edge(f"playbook:{pb.name}", f"playbook:{imp}", "imports")
    for r in sorted({r for pb in m.playbooks.values() for p in pb.plays for r in p.roles}):
        node("role", r, **at(f"{ROLES}/{r}"))
    for x in sorted(m.adrs.values(), key=lambda x: x.num):
        node("adr", f"{x.num:04d}", title=x.title, status=x.status, **at(f"{ADR_DIR}/{x.file}"))
        if x.superseded_by:
            edge(f"adr:{x.num:04d}", f"adr:{x.superseded_by.num:04d}", "superseded_by")
    loose = [x for x in m.adrs.values() if not x.touches]   # Touches: none counts as answered
    if loose:
        gap(f"{len(loose)} of {len(m.adrs)} ADRs have no Touches: line, the hub can only match them by name", ADR_DIR,
            "Touches: app:<name>, host:<name> under the Status: line")

    # c4 relations by kind. an end that's no app or service (ops plumbing, a whole system) stands for the hosts running it
    def hosts_under(eid):
        mine = {eid, *ancestors(eid)}
        return sorted({f"host:{h.name}" for inst, x in c4["instances"].items() if x in mine or x.startswith(eid + ".")
                       for h in [dnode_host(inst.rsplit(".", 1)[0])] if h})

    def ends(r, eid):
        if kind_of(eid) in PEOPLE or eid not in els:
            return []
        o = owner(eid)
        if o is None and kind_of(eid) == SYSTEM:
            gap(f"c4 {r['from']} -> {r['to']} ({r['kind']}) has a whole system at one end, docgen can't tell which host",
                "architecture/model.c4", f"start or end it at the container inside {eid}")
            return []
        return [o] if o else hosts_under(eid)

    def in_egress(eid):
        return eid == EGRESS_SYSTEM or eid.startswith(EGRESS_SYSTEM + ".")

    for r in rels:
        k, a, b = r["kind"], r["from"], r["to"]
        if k == BACKUP_KIND and pbs:
            for d in ends(r, b):
                edge(d, pbs, "backup")
            continue
        if k in (FILE_KIND, COPY_KIND):
            for p in ends(r, a):
                for d in ends(r, b):
                    if base(p) != base(d):
                        edge(p, d, *(("reads",) if k == FILE_KIND else ("backup", "protect")))
            continue
        if k == STORE_KIND:
            kind = "stores"
        elif k == LOG_KIND:
            kind = "logs"
        elif k in CLIENT_KINDS:
            if owner(a) in entries.get("routes", []):
                continue   # traefik -> app, the routes edges carry it
            kind = "egress" if in_egress(b) and not in_egress(a) else "reads"
        else:
            continue
        for p in ends(r, b):
            for d in hosts_under(a) if k == LOG_KIND else ends(r, a):
                if base(p) != base(d):
                    edge(p, d, kind)

    # services with nothing classified but runs_on: c4 says more than docgen understands
    classified = {base(x) for e in edges if e["kind"] != "runs_on" for x in (e["from"], e["to"])}
    for eid, s in sorted(svc_of.items()):
        mine = [r for r in rels if eid in (r["from"], r["to"])]
        if mine and all(kind_of(r["to"] if r["from"] == eid else r["from"]) in PEOPLE for r in mine):
            continue   # only people and devices use it (wifi, firmware), the graph leaves those out
        if f"service:{s}" not in classified:
            kinds = sorted({r["kind"] or "untyped" for r in rels if eid in (r["from"], r["to"])})
            gap(f"service {s} ({eid}) has no edge docgen classifies" + (f", c4 kinds: {', '.join(kinds)}" if kinds else ""),
                "architecture/model.c4", f"metadata {{ app '<key>' }} if it's an app, else a relation kind docgen knows")

    # an edge to an app or service on more than one host goes to every copy, unless it was already made for one
    out, seen = [], set()
    for e in edges:
        for a in ids(e["from"]):
            for b in ids(e["to"]):
                if (a, b, e["kind"]) not in seen:
                    seen.add((a, b, e["kind"]))
                    out.append({**e, "from": a, "to": b})
    edges = out

    score = scores(edges)
    for n in nodes:
        if n["kind"] in ("app", "service", "host"):
            n["score"] = score.get(n["id"], 0)
    gaps.sort(key=lambda g: (g["where"], g["what"]))
    if c4_ids is not None:
        c4_ids["element"] = {eid: owner(eid) for eid in sorted(els) if owner(eid)}
        c4_ids["node"] = {did: f"host:{h}" for h, did in sorted(host_dnode.items())}
        c4_ids["multi"] = multi
    meta = {"schema": SCHEMA}
    url = str(m.settings.get(REPO_URL_KEY, ""))
    if url and "{{" not in url:
        meta["repo"] = {"url": url.removesuffix(".git"), "branch": REPO_BRANCH}
    else:
        gap("no public repo url, the hub can't link files on github", APP_SETTINGS, f"{REPO_URL_KEY}: the repo's https url")
    meta.update({"c4_url": c4_url, "target": target, "weights": WEIGHTS})
    return {"meta": meta, "nodes": nodes, "edges": edges, "gaps": gaps}


def scores(edges):
    """per node: the sum, over everything that breaks when it dies, of the weight of the worst severity reaching it.
    gone and access spread on, a path is as bad as its mildest edge. read and protect only one hop from the node itself"""
    out = {}
    for e in edges:
        if e["severity"] in WEIGHTS:
            out.setdefault(e["from"], []).append((e["to"], e["severity"]))

    def reach(x, sevs):
        seen, todo = {x}, [x]
        while todo:
            for t, s in out.get(todo.pop(), ()):
                if s in sevs and t not in seen:
                    seen.add(t)
                    todo.append(t)
        return seen - {x}

    res = {}
    for x in sorted(out):
        gone = reach(x, {"gone"})
        hit = {t: WEIGHTS["gone"] for t in gone}
        hit.update({t: WEIGHTS["access"] for t in reach(x, {"gone", "access"}) - gone})
        for t, s in out[x]:
            if s in ONE_HOP and t != x:
                hit.setdefault(t, WEIGHTS[s])
        total = sum(hit.values())
        res[x] = int(total) if total == int(total) else total
    return res


def cell(s):
    return str(s).replace("|", "\\|")


def gaps_page(g):
    rows = ["| What | Where | Fix |", "|---|---|---|"] + [f"| {cell(x['what'])} | `{cell(x['where'])}` | {cell(x['fix'])} |"
                                                       for x in g["gaps"]]
    intro = ("What docgen's classifiers need and don't find, so the hub graph leaves it out instead of guessing. "
             f"{len(g['gaps'])} open.")
    return "\n".join([GEN_HEAD, "# Gaps", "", intro, ""] + (rows if g["gaps"] else ["None."])) + "\n"


def doc_files(repo):
    """README.md and docs/**/*.md that git tracks or would (ignored files never). no git: everything on disk"""
    try:
        r = subprocess.run(["git", "-C", str(repo), "ls-files", "-co", "--exclude-standard", "-z", "--", *DOC_ROOTS],
                           capture_output=True, text=True, check=True)
        files = r.stdout.split("\0")
    except (OSError, subprocess.CalledProcessError):
        files = ["README.md"] + [str(f.relative_to(repo)) for f in (repo / "docs").rglob("*.md")]
    return sorted({f for f in files if f.endswith(".md") and (f == "README.md" or f.startswith("docs/"))
                   and (repo / f).is_file()})


def doc_entry(repo, f):
    text = (repo / f).read_text()
    t = TITLE_RE.search(text)
    group = ("readme" if f == "README.md" else "adr" if f.startswith("docs/adr/")
             else "generated" if f.startswith(GEN_DIR + "/") else "docs")
    out = {"path": f, "title": t.group(1).strip() if t else f.rsplit("/", 1)[-1], "group": group}
    s = ADR_STATUS_RE.search(text) if group == "adr" else None
    if s:
        out["status"] = s.group(1)
    return out


def docs_index(repo, files, target=TARGETS[0], m=None, g=None):
    """the file browser. with the model and graph: nodes, the graph ids a doc is about (generated pages, adr Touches:)"""
    entries = sorted((doc_entry(repo, f) for f in files), key=lambda e: (e["group"], e["path"]))
    if m is not None and g is not None:
        about = {}
        for n in g["nodes"]:
            if n.get("doc"):
                about.setdefault(n["doc"], []).append(n["id"])
        for x in m.adrs.values():
            if [t for t in x.touches if t != TOUCHES_NONE]:
                about[f"{ADR_DIR}/{x.file}"] = [t for t in x.touches if t != TOUCHES_NONE]
        for e in entries:
            if e["path"] in about:
                e["nodes"] = about[e["path"]]
    pages = {"path": VERSIONS_PATH[target], "title": "versions", "group": "pages", "external": True}
    if target == "lab":
        pages["lab_only"] = True
    return entries + [pages]


def versions_example(m):
    """roles/app_versions' page for pages, filled from apps.yml: running = newest = the tag"""
    e = html.escape
    rows = [(a.name, ", ".join(h.name for h in a.hosts), c, a.images.get(c, ""), a.tags.get(c, ""))
            for a in m.apps.values() for c in a.containers]
    lines = [f"    <tr class=\"example\"><td>{e(a)}</td><td>{e(h)}</td><td>{e(c)}</td><td>{e(i)}</td><td>{e(t)}</td>"
             f"<td>{e(t)}</td><td>-</td><td>{e(t)}</td><td class=\"status\">example</td></tr>" for a, h, c, i, t in sorted(rows)]
    return "\n".join([
        "<!doctype html>", '<html lang="en">', "<head>", '  <meta charset="utf-8">',
        '  <meta name="viewport" content="width=device-width, initial-scale=1">', "  <title>versions</title>",
        f'  <link rel="icon" href="{FAVICON}">', "  <style>",
        "    body { margin: 0; padding: 1.5rem 1rem; background: #0d0d0d; color: #d1d1d1;",
        "           font-family: system-ui, sans-serif; }",
        "    h1 { color: #ee0000; font-weight: 600; margin: 0 0 .25rem; }",
        "    p { margin: 0 0 1rem; color: #a3a3a3; }",
        "    .wrap { overflow-x: auto; }",
        "    table { border-collapse: collapse; font-variant-numeric: tabular-nums; }",
        "    th, td { text-align: left; padding: .3rem .9rem .3rem 0; white-space: nowrap; }",
        "    th { color: #a3a3a3; font-weight: 500; border-bottom: 1px solid #4d5258; }",
        "    tr.example td.status { color: #a3a3a3; }",
        "  </style>", "</head>", "<body>", "  <h1>versions</h1>",
        "  <p>example data from apps.yml: running and newest are just the pinned tag. "
        "the lab page shows the live versions</p>",
        '  <div class="wrap">', "  <table>",
        "    <tr><th>app</th><th>host</th><th>container</th><th>image</th><th>tag</th><th>running</th><th>built</th>"
        "<th>newest</th><th>status</th></tr>",
        *lines, "  </table>", "  </div>", "</body>", "</html>", ""])


def versions_json(m):
    """data/versions.json for pages, same rows as versions_example. the lab's comes from roles/app_versions"""
    rows = [{"app": a.name, "hosts": [h.name for h in a.hosts], "container": c, "image": a.images.get(c, ""),
             "tag": a.tags.get(c, ""), "running": a.tags.get(c, ""), "built": "", "newest": a.tags.get(c, ""),
             "status": "example"} for a in sorted(m.apps.values(), key=lambda a: a.name) for c in a.containers
            if not c.endswith(INFRA_SUFFIX)]
    return {"live": False, "rows": rows}


def source_files(repo, m):
    """playbooks and the roles they apply (tasks, handlers, defaults, vars, templates, meta), no vault or sops file"""
    out = [f"{PLAYBOOKS}/{p}" for p in sorted(m.playbooks)]
    for r in sorted({r for pb in m.playbooks.values() for p in pb.plays for r in p.roles}):
        for sub in ROLE_DIRS:
            d = repo / ROLES / r / sub
            out += sorted(str(f.relative_to(repo)) for f in d.rglob("*") if f.is_file()) if d.is_dir() else []
    return [f for f in out if (repo / f).is_file() and not secret(repo / f)]


def secret(path):
    try:
        text = path.read_text()
    except UnicodeDecodeError:
        return True   # binary, never shown
    return text.startswith(VAULT_HEAD) or any(x in path.parts for x in SECRET_DIRS) or SOPS_RE.search(text) is not None


def c4_views_with_ids(views, c4_ids):
    """c4-views.json with graph_id on every node: the graph node it stands for, null for people, systems, ops plumbing.
    an instance of an app on several hosts goes to the copy on its host, the element view to the first copy"""
    el, dn, multi = c4_ids.get("element", {}), c4_ids.get("node", {}), c4_ids.get("multi", {})
    for v in views.get("views", []):
        for n in v.get("nodes", []):
            gid = dn.get(n["id"]) or dn.get(n.get("ref") or "")
            if gid is None:
                gid = el.get(n.get("ref") or n["id"])
                if gid in multi:
                    host = next((dn[x] for x in ancestors(n["id"]) if x in dn), None)
                    gid = f"{gid}@{host.split(':', 1)[1]}" if host and host.split(":", 1)[1] in multi[gid] else \
                        f"{gid}@{multi[gid][0]}"
            n["graph_id"] = gid
    return views


def check_graph(g, repo, views=None, c4=None):
    """the data contract's checks on a built graph. returns errors"""
    errs, ids = [], {n["id"] for n in g["nodes"]}
    byid = {n["id"]: n for n in g["nodes"]}
    for e in g["edges"]:
        for x in (e["from"], e["to"]):
            if x not in ids:
                errs.append(f"edge {e['from']} -> {e['to']} ({e['kind']}): no node {x}")
        if e["severity"] not in WEIGHTS and e["severity"] != META:
            errs.append(f"edge {e['from']} -> {e['to']}: severity {e['severity']}")
        if (e["kind"] in SEVERITY) == (e["severity"] == META):
            errs.append(f"edge {e['from']} -> {e['to']} ({e['kind']}): severity {e['severity']}")
    for n in g["nodes"]:
        if n["kind"] == "root":
            continue
        chain, x = set(), n["id"]
        while x is not None and x not in chain and x in byid:
            chain.add(x)
            x = byid[x]["parent"]
        if n["kind"] in ("host", "app", "service") and x is not None:
            errs.append(f"{n['id']}: parent chain doesn't end at the root ({x})")
        if "layer" in n and n["layer"] not in {*HOST_LAYERS.values(), PODMAN_LAYER, NATIVE_LAYER}:
            errs.append(f"{n['id']}: layer {n['layer']}")
        for k in ("playbooks", "roles"):
            errs += [f"{n['id']}: {k} {p} is no node" for p in n.get(k, []) if p not in ids]
        for k in ("path", "doc"):
            if n.get(k) and not (repo / n[k]).exists():
                errs.append(f"{n['id']}: {k} {n[k]} isn't in the repo")
    runs = {}
    for e in g["edges"]:
        if e["kind"] == "runs_on":
            runs[e["to"]] = runs.get(e["to"], 0) + 1
    errs += [f"{x}: {c} runs_on edges, one node per copy" for x, c in sorted(runs.items()) if c > 1]
    if views is not None:
        vids = {v["id"] for v in views.get("views", [])}
        errs += [f"{n['id']}: c4 view {v} doesn't exist" for n in g["nodes"] for v in n.get("c4_views", []) if v not in vids]
    if c4 is not None:
        errs += [f"{n['id']}: c4 {n['c4']} isn't in {C4_JSON}" for n in g["nodes"]
                 if n.get("c4") and n["c4"] not in c4["elements"] and n["c4"] not in c4["nodes"]]
    want = scores(g["edges"])
    errs += [f"{n['id']}: score {n['score']} isn't {want.get(n['id'], 0)}" for n in g["nodes"]
             if "score" in n and n["score"] != want.get(n["id"], 0)]
    return errs


def versions(repo):
    """web/hub/v<N> dirs, newest first"""
    d = repo / WEB_HUB
    vs = [x for x in d.iterdir() if x.is_dir() and VERSION_RE.match(x.name)] if d.is_dir() else []
    return sorted(vs, key=lambda x: int(VERSION_RE.match(x.name).group(1)), reverse=True)


def check_vendor(repo):
    """every vendored file listed in SHA256SUMS with the right hash, and nothing unlisted. returns errors"""
    d = repo / WEB_VENDOR
    if not (d / SUMS).exists():
        return [f"{WEB_VENDOR}/{SUMS}: missing"]
    sums = {}
    for line in (d / SUMS).read_text().splitlines():
        h, name = line.split(maxsplit=1)
        sums[name.lstrip("*")] = h
    have = {f.name for f in d.iterdir() if f.is_file() and f.name != SUMS}
    bad = sorted(have ^ set(sums)) + sorted(n for n in have & set(sums)
                                             if hashlib.sha256((d / n).read_bytes()).hexdigest() != sums[n])
    return [f"{WEB_VENDOR}/{SUMS}: doesn't match {', '.join(bad)}"] if bad else []


def hub_index(vs, target):
    """hub/: straight on to the one version that's deployed"""
    links = [f'  <a href="{v.name}/">{v.name}</a>' for v in vs]
    if target == "lab":
        links.append('  <a href="../graph/">graph (v1)</a>')
    go = [f'  <meta http-equiv="refresh" content="0; url={vs[0].name}/">'] if vs else []
    return "\n".join([
        "<!doctype html>", '<html lang="en">', "<head>", '  <meta charset="utf-8">', *go,
        '  <meta name="viewport" content="width=device-width, initial-scale=1">', "  <title>docs hub</title>",
        f'  <link rel="icon" href="{FAVICON}">',
        "  <style>",
        "    :root { --bg: #141414; --fg: #cccccc; --accent: #ee0000; --link: #ff4d4d; }",
        "    @media (prefers-color-scheme: light) { :root { --bg: #ffffff; --fg: #1f1f1f; --link: #c00000; } }",
        "    body { margin: 0; padding: 1.5rem 1rem; background: var(--bg); color: var(--fg); font-family: system-ui, sans-serif; }",
        "    h1 { color: var(--accent); font-weight: 600; margin: 0 0 1rem; }",
        "    a { display: block; color: var(--link); margin: .3rem 0; }",
        "  </style>", "</head>", "<body>", "  <h1>docs hub</h1>",
        *links, "</body>", "</html>", ""])


def load_values(path):
    """the allowlisted keys from a private.yml (or its example), templated ones left out"""
    raw = yaml.safe_load(path.read_text()) or {}
    return {k: str(raw[k]) for k in VALUE_KEYS if k in raw and "{{" not in str(raw[k])}


def fill(text, values, as_json=False):
    for k, v in values.items():
        text = text.replace(f"<{k}>", json.dumps(v)[1:-1] if as_json else v)
    return text


def site(repo, m, out, c4_url, target, values):
    """the hub under out/hub, rebuilt from scratch, <key> placeholders filled from values.
    returns the files written, relative to out"""
    bad = check_vendor(repo)
    if bad:
        raise SystemExit("\n".join(bad))
    hub = out / "hub"
    if hub.exists():
        shutil.rmtree(hub)
    hub.mkdir(parents=True)
    vs = versions(repo)[:1]   # only the newest goes out, git keeps the older ones
    for v in vs:
        shutil.copytree(repo / WEB_HUB / v.name, hub / v.name)
    shutil.copytree(repo / WEB_VENDOR, hub / "vendor")
    (hub / "data").mkdir()
    c4_ids = {}
    g = graph2(m, c4_url, target, repo, c4_ids)
    views = json.loads((repo / C4_VIEWS_JSON).read_text()) if (repo / C4_VIEWS_JSON).exists() else None
    bad = check_graph(g, repo, views, m.c4)
    if bad:
        raise SystemExit("\n".join(f"error: {x}" for x in bad))
    (hub / "data" / "graph.json").write_text(fill(json.dumps(g, indent=1), values, True) + "\n")
    files = doc_files(repo)
    (hub / "data" / "docs.json").write_text(fill(json.dumps(docs_index(repo, files, target, m, g), indent=1), values, True)
                                            + "\n")
    ids = {n["id"] for n in g["nodes"]}
    bad = [f"{ADR_DIR}/{x.file}: Touches: {t} is no graph node" for x in m.adrs.values() for t in x.touches if t not in ids and t != TOUCHES_NONE]
    if bad:
        raise SystemExit("\n".join(f"error: {x}" for x in bad))
    if views is not None:
        (hub / "data" / "c4-views.json").write_text(json.dumps(c4_views_with_ids(views, c4_ids), indent=1) + "\n")
    if target == "pages":
        (hub / "versions").mkdir()
        (hub / "versions" / "index.html").write_text(versions_example(m))
        (hub / "data" / "versions.json").write_text(json.dumps(versions_json(m), indent=1) + "\n")
    src = source_files(repo, m)
    for f in src:
        (hub / "src" / f).parent.mkdir(parents=True, exist_ok=True)
        (hub / "src" / f).write_text(fill((repo / f).read_text(), values))
    (hub / "data" / "sources.json").write_text(json.dumps(src, indent=1) + "\n")
    for f in files:
        (hub / "docs" / f).parent.mkdir(parents=True, exist_ok=True)
        (hub / "docs" / f).write_text(fill((repo / f).read_text(), values))
    (hub / "index.html").write_text(hub_index(vs, target))
    return sorted(str(f.relative_to(out)) for f in hub.rglob("*") if f.is_file())


def c4_url_of(m, target):
    return PAGES_C4_URL if target == "pages" else str(m.settings.get(C4_URL_KEY, ""))
