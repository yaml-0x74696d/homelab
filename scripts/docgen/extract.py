"""Read the public sources into the model, references still as names.

Never opens a gitignored file (vault, private.yml, tfvars, state) and never renders Jinja:
a value like "{{ domain }}" stays text.
"""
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
ADR_DIR = "docs/adr"
NO_HOST = {"localhost"}

ADR_TITLE_RE = re.compile(r"^# (\d+)\. (.+)$")
ADR_STATUS_RE = re.compile(r"^Status: (\S+)(?: by \[\d+\]\(([^)]+)\))?", re.M)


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
        for h in body.get("hosts") or {}:
            if h not in g.hosts:
                g.hosts.append(h)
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
    """guest -> node. guests outside the inventory (edge) only come in here"""
    for g, n in (load(repo, NETWORK).get("guest_nodes") or {}).items():
        m.nodes.setdefault(n, Node(n))
        host(m, n)
        host(m, g).node = n


def apps(m, repo):
    for name, a in (load(repo, APPS_MAP).get("apps") or {}).items():
        hosts = a.get("hosts") or [a["host"]]
        m.apps[name] = App(
            name=name,
            hosts=list(hosts),
            routes=[Route(r["host"], r.get("path", ""), list(r.get("middlewares") or [])) for r in a.get("routes") or []],
            allow_from=list(a.get("allow_from") or []),
            secrets=[s["name"] for s in a.get("secrets") or []],
            containers=[c["name"] for c in a.get("containers") or []],
        )
    m.sources = set((load(repo, APP_SETTINGS).get("app_sources") or {}).keys())


def pbs(m, repo):
    """pbs_jobs (dumps, sqlite) and pbs_archives (folders) per host. app: wins, else the job's name"""
    for f in sorted((repo / HOST_VARS).glob("*.yml")):
        hv = yaml.safe_load(f.read_text()) or {}
        for j in (hv.get("pbs_jobs") or []) + (hv.get("pbs_archives") or []):
            app = j.get("app")
            by_name = app is None and j["name"] in m.apps
            m.jobs.append(BackupJob(j["name"], f.stem, app or (j["name"] if by_name else None), by_name))


def pattern(p):
    """ansible hosts: pattern -> (names, excluded). &x narrows at runtime (reachable), left out"""
    names, excluded = [], []
    for part in str(p).split(":"):
        if part.startswith("!"):
            excluded.append(part[1:])
        elif part and not part.startswith("&") and part not in names:
            names.append(part)
    return names, excluded


def playbooks(m, repo):
    for f in sorted((repo / PLAYBOOKS).glob("*.yml")):
        pb = Playbook(f.name)
        for play in yaml.safe_load(f.read_text()) or []:
            if "import_playbook" in play:
                pb.imports.append(play["import_playbook"])
                continue
            names, excluded = pattern(play.get("hosts", ""))
            roles = [r if isinstance(r, str) else r.get("role") for r in play.get("roles") or []]
            pb.plays.append(Play(names, excluded, roles))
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
        m.adrs[int(t.group(1))] = Adr(int(t.group(1)), t.group(2), f.name, s.group(1), s.group(2))


def extract(repo):
    m = Model()
    inventory(m, repo)
    network(m, repo)
    apps(m, repo)
    pbs(m, repo)
    playbooks(m, repo)
    adrs(m, repo)
    return m
