"""Read the public sources into the model, references still as names.

Never opens a gitignored file (vault, private.yml, tfvars, state) and never renders Jinja:
a value like "{{ domain }}" stays text.
"""
import hashlib
import json
import re
from pathlib import Path

import yaml

from model import Adr, App, BackupJob, Group, Host, Model, Node, Play, Playbook, Route

INVENTORY = "ansible/inventory.yml"
APPS_MAP = "ansible/group_vars/all/apps.yml"
APP_SETTINGS = "ansible/group_vars/all/app_settings.yml"
NETWORK = "ansible/group_vars/all/network.yml"
HOST_VARS = "ansible/host_vars"
PLAYBOOKS = "ansible/playbooks"
PBS_KEYS = ("pbs_jobs", "pbs_archives")
ADR_DIR = "docs/adr"
APPS_DIR = "ansible/apps"
ARCH_DIR = "architecture"
C4_JSON = "docs/generated/c4.json"   # written by scripts/check_c4.py --write-json, docgen has no node for likec4
C4_VIEWS_JSON = "docs/generated/c4-views.json"   # same, the laid out views for the hub's diagrams
UNIT_SUFFIXES = (".container.j2", ".pod.j2")   # quadlet unit templates
TASK_LISTS = ("pre_tasks", "roles", "tasks", "post_tasks")   # the order a play runs them in
ROLE_TASKS = {f"{p}{k}_role" for p in ("", "ansible.builtin.") for k in ("include", "import")}
NO_HOST = {"localhost"}

ADR_TITLE_RE = re.compile(r"^# (\d+)\. (.+)$")
ADR_STATUS_RE = re.compile(r"^Status: (\S+)(?: by \[\d+\]\(([^)]+)\))?", re.M)
ADR_TOUCHES_RE = re.compile(r"^Touches: (.+)$", re.M)   # graph ids the adr is about: app:authentik, host:pve-3
TOUCHES_NONE = "none"   # Touches: none, the adr is about nothing in the graph (a process, tofu)
VAR_RE = re.compile(r"^\{\{\s*(\w+)\s*\}\}$")
ADDHOST_RE = re.compile(r"^AddHost=([a-z0-9-]+)\.", re.M)


def load(repo, rel):
    return yaml.safe_load((repo / rel).read_text()) or {}


def host(m, name):
    return m.hosts.setdefault(name, Host(name))


def inventory(m, repo):
    """groups can show up more than once (pod_vms under pbs_clients and on its own), merged by name"""
    children = {}

    def walk(name, body):
        g = m.groups.setdefault(name, Group(name))
        body = body or {}
        for h, hv in (body.get("hosts") or {}).items():
            if h not in g.hosts:
                g.hosts.append(h)
            v = VAR_RE.match(str((hv or {}).get("ansible_host", "")))
            if v:
                host(m, h).ip_var = v.group(1)
            host(m, h)
        for c, sub in (body.get("children") or {}).items():
            children.setdefault(name, set()).add(c)
            walk(c, sub)

    walk("all", load(repo, INVENTORY).get("all"))

    def members(name, seen=()):
        out = list(m.groups[name].hosts)
        for c in sorted(children.get(name, ())):
            if c not in seen:
                out += [h for h in members(c, seen + (name,)) if h not in out]
        return out

    for name in m.groups:
        m.groups[name].hosts = members(name)
        for h in m.groups[name].hosts:
            if name not in m.hosts[h].groups:
                m.hosts[h].groups.append(name)


def network(m, repo):
    """guest -> node, and each host's os. guests outside the inventory (edge) only come in here"""
    net = load(repo, NETWORK)
    for g, n in (net.get("guest_nodes") or {}).items():
        m.nodes.setdefault(n, Node(n))
        host(m, n)
        host(m, g).node = n
    vers = net.get("guest_os_version") or {}
    for h, os in (net.get("guest_os") or {}).items():
        if h in m.hosts:   # an os alone makes no host
            m.hosts[h].os, m.hosts[h].os_version = str(os), str(vers.get(h, ""))


def apps(m, repo):
    for name, a in (load(repo, APPS_MAP).get("apps") or {}).items():
        hosts = a.get("hosts") or [a["host"]]
        m.apps[name] = App(
            name=name,
            hosts=list(hosts),
            runtime=a.get("runtime", "podman"),
            dir=f"{APPS_DIR}/{name}" if (repo / APPS_DIR / name).is_dir() else "",
            routes=[Route(r["host"], r.get("path", ""), list(r.get("middlewares") or [])) for r in a.get("routes") or []],
            allow_from=list(a.get("allow_from") or []),
            secrets=[s["name"] for s in a.get("secrets") or []],
            containers=[c["name"] for c in a.get("containers") or []],
            images={c["name"]: c.get("image", "") for c in a.get("containers") or []},
            tags={c["name"]: str(c.get("tag", "")) for c in a.get("containers") or []},
            extra_ports=bool(a.get("extra_ports")),
            tier=a.get("tier"),
            addhosts=addhosts(repo / APPS_DIR / name),
        )
    m.settings = load(repo, APP_SETTINGS)
    srcs = m.settings.get("app_sources") or {}
    m.sources = set(srcs)
    m.source_vars = {k: v.group(1) for k, val in srcs.items() if (v := VAR_RE.match(str(val)))}


def addhosts(d):
    """subdomains an app pins with AddHost=, the oidc marker. AddHost={{ h }}. is templated, left out"""
    out = []
    for f in sorted(d.rglob("*")) if d.is_dir() else []:
        if f.name.endswith(UNIT_SUFFIXES):
            out += [s for s in ADDHOST_RE.findall(f.read_text()) if s not in out]
    return out


def pbs(m, repo):
    """pbs_jobs (dumps, sqlite) and pbs_archives (folders) per host. app: wins, else the job's name"""
    for f in sorted((repo / HOST_VARS).glob("*.yml")):
        hv = yaml.safe_load(f.read_text()) or {}
        for j in [j for k in PBS_KEYS for j in hv.get(k) or []]:
            app = j.get("app")
            by_name = app is None and j["name"] in m.apps
            m.jobs.append(BackupJob(j["name"], f.stem, app or (j["name"] if by_name else None), by_name, j.get("container", "")))


def pattern(p):
    """ansible hosts: pattern -> (names, excluded). &x narrows at runtime (reachable), left out"""
    names, excluded = [], []
    for part in str(p).split(":"):
        if part.startswith("!"):
            excluded.append(part[1:])
        elif part and not part.startswith("&") and part not in names:
            names.append(part)
    return names, excluded


def task_roles(tasks):
    """include_role/import_role names in a task list, blocks walked. a templated name is left out"""
    out = []
    for t in tasks or []:
        for k in ("block", "rescue", "always"):
            out += task_roles(t.get(k))
        for k in ROLE_TASKS & set(t):
            name = t[k].get("name", "") if isinstance(t[k], dict) else ""
            if name and "{{" not in name:
                out.append(name)
    return out


def play_roles(play):
    out = []
    for k in TASK_LISTS:
        if k == "roles":
            names = [r if isinstance(r, str) else r.get("role") or r.get("name") for r in play.get("roles") or []]
        else:
            names = task_roles(play.get(k))
        out += [r for r in names if r not in out]
    return out


def playbooks(m, repo):
    for f in sorted((repo / PLAYBOOKS).glob("*.yml")):
        pb = Playbook(f.name)
        for play in yaml.safe_load(f.read_text()) or []:
            if "import_playbook" in play:
                pb.imports.append(play["import_playbook"])
                app = (play.get("vars") or {}).get("app")
                if app and app not in pb.import_apps:
                    pb.import_apps.append(app)
                continue
            names, excluded = pattern(play.get("hosts", ""))
            pb.plays.append(Play(names, excluded, play_roles(play)))
        m.playbooks[f.name] = pb


def first_comment(path):
    """the playbook's own description: the first comment line under ---"""
    for line in path.read_text().splitlines():
        if line.startswith("# "):
            return line[2:].strip()
        if line.strip() not in ("", "---"):
            break
    return ""


def adrs(m, repo):
    for f in sorted((repo / ADR_DIR).glob("[0-9][0-9][0-9][0-9]-*.md")):
        text = f.read_text()
        t = ADR_TITLE_RE.match(text.splitlines()[0])
        s = ADR_STATUS_RE.search(text)
        if not (t and s):
            m.errors.append(f"{ADR_DIR}/{f.name}: no '# N. Title' or 'Status:' line")
            continue
        touches = ADR_TOUCHES_RE.search(text)
        m.adrs[int(t.group(1))] = Adr(int(t.group(1)), t.group(2), f.name, s.group(1), s.group(2), text,
                                      [x.strip() for x in touches.group(1).split(",") if x.strip()] if touches else [])


def c4_digest(repo):
    """sha256 over the .c4 sources, the stale check for c4.json without likec4"""
    h = hashlib.sha256()
    for f in sorted((repo / ARCH_DIR).rglob("*.c4")):
        h.update(f"{f.relative_to(repo)}\0".encode() + f.read_bytes() + b"\0")
    return h.hexdigest()


def c4(m, repo):
    """the c4 export docgen can read; missing = a gap later, stale = an error"""
    digest = c4_digest(repo)
    for rel in (C4_JSON, C4_VIEWS_JSON):
        f = repo / rel
        if not f.exists():
            continue
        data = json.loads(f.read_text())
        if rel == C4_JSON:
            m.c4 = data
        if data.get("digest") != digest:
            m.errors.append(f"{rel}: stale, architecture/*.c4 changed. run python3 scripts/check_c4.py --write-json")


def extract(repo):
    m = Model()
    inventory(m, repo)
    network(m, repo)
    apps(m, repo)
    pbs(m, repo)
    playbooks(m, repo)
    adrs(m, repo)
    c4(m, repo)
    return m
