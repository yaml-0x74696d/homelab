"""Tests on a small fake repo in a temp dir. Run: python3 -m unittest discover -s scripts/docgen"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from extract import C4_JSON, C4_VIEWS_JSON, c4_digest, extract, pattern  # noqa: E402
from hub import (EXAMPLE_VALUES, GAPS_PAGE, c4_views_with_ids, check_graph, gaps_page, graph2, load_values,  # noqa: E402
                 scores, site)
from link import link  # noqa: E402
from render import (GEN_DIR, adr_lines, app_page, graph, host_page, pages, place, playbook_table,  # noqa: E402
                    sync, what_runs)

SECRET = "s3cr3t-value-never-in-output"

FILES = {
    "ansible/inventory.yml": """
all:
  children:
    pbs_clients:
      children:
        pod_vms:
      hosts:
        storage:
    pod_vms:
      hosts:
        pod-1:
        pod-2:
    lxc_containers:
      hosts:
        storage:
    proxmox:
      hosts:
        pve-1:
    appliances:
      hosts:
        haos:
""",
    "ansible/group_vars/all/network.yml": """
guest_nodes:
  edge: pve-1
  pod-1: pve-1
  pod-2: pve-1
  storage: pve-1
""",
    "ansible/group_vars/all/apps.yml": """
apps:
  web:
    host: pod-2
    allow_from: [edge, netbird, gate]
    routes: [{host: web, middlewares: [authentik]}]
    secrets: [{name: web-token, vault: web_token}]
    containers: [{name: web}]
  gate:
    host: pod-1
    allow_from: [edge]
    containers: [{name: gate}]
  netbird:
    hosts: [pod-1]
    allow_from: [lan]
    containers: [{name: netbird}]
""",
    "ansible/group_vars/all/app_settings.yml": """
app_sources:
  lan: "{{ lan_cidr }}"
  edge: "{{ edge_ip }}"
  netbird: "{{ pod2_ip }}"
""",
    "ansible/host_vars/pod-1.yml": """
pbs_jobs:
  - {name: gate, type: sqlite, path: gate/db}
  - {name: other, type: postgres, app: web}
""",
    # private files exist on a real controller, the generator must not read them
    "ansible/group_vars/all/vault.yml": f"web_token: {SECRET}\n",
    "ansible/group_vars/all/private.yml": f"domain: {SECRET}.example\n",
    "ansible/playbooks/one.yml": """---
# one thing on the pods
- hosts: pod_vms
  roles: [base]
""",
    "ansible/playbooks/banner.yml": """---
- hosts: all:!appliances
  roles: [banner]
- hosts: pod_vms:&reachable
  roles: [{role: extra}]
""",
    "ansible/playbooks/site.yml": "---\n- import_playbook: one.yml\n- import_playbook: deploy-app.yml\n  vars:\n    app: web\n",
    "ansible/playbooks/deploy-app.yml": """---
- hosts: pod_vms
  pre_tasks:
    - block:
        - ansible.builtin.include_role: {name: check}
  roles: [podman_app]
  tasks:
    - ansible.builtin.import_role: {name: podman_app, tasks_from: x}
    - ansible.builtin.include_role: {name: "{{ templated }}"}
""",
    "ansible/playbooks/deploy-gate.yml": "---\n- hosts: pod-1\n  roles: [podman_app]\n",
    "ansible/apps/web/web.container.j2": "[Container]\n",
    "docs/adr/0001-first.md": "# 1. First thing\n\nStatus: Superseded by [0002](0002-second.md)\n",
    "docs/adr/0002-second.md": "# 2. Second thing\n\nStatus: Accepted\n\nWeb moves to pod-2, not a web-ui.\n",
    "docs/adr/0003-third.md": "# 3. Third thing\n\nStatus: Proposed\n",
}


def fake_repo(extra=None):
    d = Path(tempfile.mkdtemp())
    for rel, text in {**FILES, **(extra or {})}.items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(text)
    return d


def model(extra=None):
    return link(extract(fake_repo(extra)))


class Extract(unittest.TestCase):
    def test_group_defined_twice_is_merged(self):
        m = model()
        self.assertEqual(sorted(h.name for h in m.groups["pbs_clients"].hosts), ["pod-1", "pod-2", "storage"])
        self.assertIn("pbs_clients", m.hosts["pod-1"].groups)

    def test_guest_outside_inventory_comes_from_network(self):
        m = model()
        self.assertEqual(m.hosts["edge"].node.name, "pve-1")
        self.assertIn(m.hosts["edge"], m.nodes["pve-1"].guests)

    def test_pattern(self):
        self.assertEqual(pattern("all:!appliances"), (["all"], ["appliances"]))
        self.assertEqual(pattern("pod_vms:&reachable"), (["pod_vms"], []))

    def test_secret_names_only(self):
        self.assertEqual(model().apps["web"].secrets, ["web-token"])


class Link(unittest.TestCase):
    def test_clean_repo_has_no_errors(self):
        self.assertEqual(model().errors, [])

    def test_source_name_beats_app_name(self):
        # netbird in allow_from is the routing peer from app_sources, not the netbird app
        froms = model().apps["web"].allow_from
        self.assertIn("netbird", froms)
        self.assertIn("gate", [getattr(f, "name", f) for f in froms])
        self.assertNotIn(model().apps["netbird"], froms)

    def test_backup_by_app_key_and_by_name(self):
        m = model()
        self.assertEqual([j.name for j in m.apps["web"].jobs], ["other"])
        self.assertTrue(m.apps["gate"].jobs[0].by_name)

    def test_dangling_names_are_errors(self):
        m = model({
            "ansible/group_vars/all/apps.yml": "apps:\n  x:\n    host: pod-9\n    allow_from: [nowhere]\n",
            "ansible/playbooks/bad.yml": "- hosts: no_group\n",
            "docs/adr/0004-four.md": "# 4. Four\n\nStatus: Superseded by [0009](0009-nine.md)\n",
        })
        text = "\n".join(m.errors)
        for want in ("pod-9", "nowhere", "no_group", "superseded by 9"):
            self.assertIn(want, text)


class Render(unittest.TestCase):
    OLD = """| File | Hosts | What | How it's run |
|---|---|---|---|
| `site.yml` | old cell | the lot | by hand |
| `one.yml` | wrong | hand text | Semaphore |
| `gone.yml` | x | deleted playbook | by hand |"""

    def test_playbook_table_keeps_hand_cells_and_order(self):
        rows = playbook_table(model(), self.OLD, lambda f: f"from {f}").splitlines()[2:]
        self.assertEqual(rows[0], "| `site.yml` | the imported ones | - | the lot | by hand |")
        # new row, no shared prefix and first by name: in front of the closest known row
        self.assertEqual(rows[1], "| `banner.yml` | `all`, `pod_vms` | `banner`, `extra` | from banner.yml | by hand |")
        self.assertIn("| `one.yml` | `pod_vms` | `base` | hand text | Semaphore |", rows)
        self.assertNotIn("gone.yml", "\n".join(rows))

    def test_five_column_table_reads_back(self):
        m = model()
        once = playbook_table(m, self.OLD, str)
        self.assertEqual(playbook_table(m, once, str), once)

    def test_roles_in_run_order_with_include_role(self):
        # pre_tasks block, roles:, tasks; the dupe and the templated name left out
        t = playbook_table(model(), "", str)
        self.assertIn("| `deploy-app.yml` | `pod_vms` | `check`, `podman_app` |", t)

    def test_new_row_next_to_its_name_neighbours(self):
        order = ["site.yml", "deploy-app.yml", "deploy-pve-firewall.yml", "deploy-pve-zfs.yml", "aide.yml"]
        self.assertEqual(place(order, "deploy-pve-grub.yml"), 3)
        self.assertEqual(place(order, "deploy-pve-apparmor.yml"), 2)
        self.assertEqual(place(order, "aide-accept.yml"), 4)   # "-" sorts before "."

    def test_hosts_in_inventory_order(self):
        m = model({"ansible/playbooks/one.yml": "- hosts: storage:pod_vms:lxc_containers\n"})
        self.assertIn("| `one.yml` | `pod_vms`, `lxc_containers`, `storage` |", playbook_table(m, "", str))

    def test_all_but(self):
        m = model({"ansible/playbooks/banner.yml": "- hosts: all:!appliances\n"})
        self.assertIn("| `banner.yml` | all but `appliances` |", playbook_table(m, "", str))

    def test_adr_lines(self):
        line = adr_lines(model())
        self.assertIn("0001 First thing (superseded by [0002](docs/adr/0002-second.md))", line)
        self.assertIn("0002 Second thing · ", line)
        self.assertIn("0003 Third thing (proposed)", line)

    def test_what_runs_hosts(self):
        old = """| Group | App | Host | Purpose |
|---|---|---|---|
| a | Web | iot (CT 302) | firmware, not the app |
| a | Web server | pod-1 (VM) | the app |
| b | Mosquitto | iot (CT 302) | broker |
| c | NetBird | old | vpn |"""
        rows = what_runs(model(), old).splitlines()
        # two rows match web: the one naming an apps.yml host is the app's, the other keeps its cell
        self.assertEqual(rows[2], "| a | Web | iot (CT 302) | firmware, not the app |")
        self.assertEqual(rows[3], "| a | Web server | pod-2 | the app |")
        self.assertEqual(rows[4], "| b | Mosquitto | iot (CT 302) | broker |")
        self.assertEqual(rows[5], "| c | NetBird | pod-1 | vpn |")
        self.assertEqual(rows[6], "| ? | gate | pod-1 | ? |")
        self.assertEqual(what_runs(model(), "\n".join(rows)), "\n".join(rows))

    def test_app_page(self):
        m = model()
        p = app_page(m, m.apps["web"])
        self.assertTrue(p.startswith("<!-- generated by scripts/docgen, don't edit -->\n# web\n"))
        for want in ("[pod-2](../hosts/pod-2.md) on [pve-1](../hosts/pve-1.md)",
                     "`https://web.<domain>`, middlewares `authentik`",
                     "- source `netbird`", "- [gate](gate.md)", "- `web-token`", "- `web`",
                     "`other` on [pod-1](../hosts/pod-1.md)",
                     "[`deploy-app.yml`](../../../ansible/playbooks/deploy-app.yml)",
                     "[`site.yml`](../../../ansible/playbooks/site.yml)",
                     "## ADRs that mention it\n\n- [0002](../../adr/0002-second.md) Second thing\n",
                     "[`ansible/apps/web/`](../../../ansible/apps/web/)"):
            self.assertIn(want, p)
        g = app_page(m, m.apps["gate"])
        self.assertIn("deploy-gate.yml", g)
        self.assertIn("(by job name)", g)
        self.assertNotIn("Source:", g)
        self.assertNotIn("site.yml", g)
        self.assertIn("## ADRs that mention it\n\n- none", g)

    def test_deploy_app_only_for_podman_apps_on_its_hosts(self):
        m = model({"ansible/group_vars/all/apps.yml": "apps:\n  ha: {host: pod-1, runtime: vm}\n  st: {host: storage}\n"})
        self.assertIn("## Deployed by\n\n- none", app_page(m, m.apps["ha"]))
        self.assertIn("## Deployed by\n\n- none", app_page(m, m.apps["st"]))

    def test_host_page(self):
        m = model()
        n = host_page(m, m.hosts["pve-1"])
        self.assertIn("Role: pve node.", n)
        self.assertIn("## Guests\n\n- [edge](edge.md)\n- [pod-1](pod-1.md)", n)
        p = host_page(m, m.hosts["pod-2"])
        self.assertIn("Role: guest, on [pve-1](pve-1.md).", p)
        self.assertIn("- `pbs_clients`\n- `pod_vms`", p)
        self.assertIn("- [web](../apps/web.md)", p)
        # through a group, and all:!appliances reaches it
        self.assertIn("[`one.yml`]", p)
        self.assertIn("[`banner.yml`]", p)
        self.assertNotIn("banner.yml", host_page(m, m.hosts["haos"]))
        self.assertIn("not in the inventory", host_page(m, m.hosts["edge"]))
        self.assertIn("`gate`, app [gate](../apps/gate.md)", host_page(m, m.hosts["pod-1"]))

    def test_pages_and_sync(self):
        m = model()
        d = fake_repo()
        files = pages(m)
        self.assertIn(f"{GEN_DIR}/apps/README.md", files)
        self.assertIn(f"{GEN_DIR}/hosts/edge.md", files)
        (d / GEN_DIR / "apps").mkdir(parents=True)
        (d / GEN_DIR / "apps" / "gone.md").write_text("old\n")
        stale = sync(d, files, check=True)
        self.assertIn(f"{GEN_DIR}/apps/gone.md (extra)", stale)
        self.assertFalse((d / GEN_DIR / "apps" / "web.md").exists())
        sync(d, files, check=False)
        self.assertFalse((d / GEN_DIR / "apps" / "gone.md").exists())
        self.assertEqual(sync(d, files, check=True), [])
        for text in files.values():
            self.assertNotIn(SECRET, text)

    def test_graph_is_deterministic_and_has_no_private_values(self):
        a, b = graph(model()), graph(model())
        self.assertEqual(a, b)
        self.assertNotIn(SECRET, a)
        g = json.loads(a)
        self.assertIn({"from": "app:web", "to": "host:pod-2", "kind": "runs_on"}, g["edges"])


# hub: its own apps so the classifiers have something to find
HUB_FILES = {
    "ansible/inventory.yml": """
all:
  children:
    pod_vms:
      hosts:
        pod-1: {ansible_host: "{{ pod1_ip }}"}
        pod-2: {ansible_host: "{{ pod2_ip }}"}
    proxmox:
      hosts:
        pve-1:
""",
    "ansible/group_vars/all/apps.yml": """
apps:
  authentik:
    host: pod-1
    allow_from: [edge, homepage]
    routes: [{host: auth}]
    containers: [{name: authentik, image: ghcr.io/goauthentik/server}, {name: authentik-db, image: docker.io/library/postgres, tag: 16},
                 {name: authentik-infra, image: x}]
  homepage:
    host: pod-1
    allow_from: [edge]
    routes: [{host: home}]
  web:
    host: pod-2
    allow_from: [edge, homepage, netbird]
    routes: [{host: web, middlewares: [authentik]}]
  notes:
    host: pod-2
    allow_from: [edge, homepage, pod-1]
    routes: [{host: notes}]
    containers: [{name: notes, image: x/notes}, {name: notes-redis, image: docker.io/valkey/valkey}]
  quiet:
    host: pod-1
    allow_from: []
""",
    "ansible/group_vars/all/app_settings.yml": """
app_sources:
  lan: "{{ lan_cidr }}"
  edge: "{{ edge_ip }}"
  netbird: "{{ pod2_ip }}"
  pod-1: "{{ pod1_ip }}"
docs_hub_c4_url: https://pages.example/
""",
    "ansible/host_vars/pod-1.yml": ("pbs_jobs:\n  - {name: authentik, app: authentik, container: authentik-db}\n  - {name: notes}\n"
                                   "  - {name: etc}\n"),
    "ansible/apps/notes/notes.container.j2": "[Container]\nAddHost=auth.{{ domain }}:{{ app_sources.edge }}\n",
    "ansible/apps/web/web.container.j2": "[Container]\nAddHost={{ h }}.{{ domain }}:1.2.3.4\n",
    "ansible/group_vars/all/private/private.yml.example": "domain: example.org\nadmin_user: admin\n",
    "architecture/model.c4": "model {}\n",
    "docs/apps.md": "# Apps\n\nOpen https://web.<domain>/ for the web app.\n",
    "docs/generated/hosts/README.md": "<!-- generated by scripts/docgen, don't edit -->\n# Hosts\n",
    "README.md": "# homelab\n",
    "web/hub/v1/index.html": "<!doctype html><title>v1</title>\n",
    "web/hub/v2/index.html": "<!doctype html><title>v2</title>\n",
    "web/vendor/d3.min.js": "// d3\n",
}
C4 = {
    "elements": {
        "household": {"kind": "actor", "title": "Household"}, "phone": {"kind": "device", "title": "Phone"},
        "edge.traefik": {"kind": "container", "title": "Traefik"}, "edge.adguard": {"kind": "container", "title": "AdGuard"},
        "remote.router-peer": {"kind": "container", "title": "Routing peer"},
        "storage.pbs": {"kind": "store", "title": "PBS"},
        "ops.exporter": {"kind": "container", "title": "exporter", "tags": ["ops"]},
        "apps.authentik": {"kind": "app", "title": "Authentik", "views": ["apps"]},
        "apps.authentik.pg": {"kind": "db", "title": "pg"},
        "apps.homepage": {"kind": "ui", "title": "Homepage"}, "apps.web": {"kind": "container", "title": "Web"},
        "apps.notes": {"kind": "container", "title": "Notes"}, "apps.quiet": {"kind": "container", "title": "Quiet"},
    },
    "nodes": {"home.pve1": {"kind": "node", "title": "pve-1"}, "home.pve1.edge": {"kind": "vm", "title": "edge"},
              "home.pve1.pod1": {"kind": "vm", "title": "pod-1"}, "home.pve1.pod2": {"kind": "vm", "title": "pod-2"},
              "home.pve1.pbs": {"kind": "host", "title": "PBS"}},
    "instances": {"home.pve1.edge.traefik": "edge.traefik", "home.pve1.edge.adguard": "edge.adguard",
                  "home.pve1.edge.exporter": "ops.exporter", "home.pve1.pod2.router-peer": "remote.router-peer",
                  "home.pve1.pbs.pbs": "storage.pbs", "home.pve1.pod1.authentik": "apps.authentik",
                  "home.pve1.pod1.homepage": "apps.homepage", "home.pve1.pod1.quiet": "apps.quiet",
                  "home.pve1.pod2.web": "apps.web", "home.pve1.pod2.notes": "apps.notes"},
    "relations": [
        {"from": "household", "to": "edge.traefik", "kind": "https", "title": "opens apps"},
        {"from": "household", "to": "edge.adguard", "kind": "dns", "title": "resolves"},
        {"from": "household", "to": "apps.homepage", "kind": "https", "title": "an app, not an entry"},
        {"from": "phone", "to": "remote.router-peer", "kind": "wg", "title": "tunnels"},
        {"from": "edge.traefik", "to": "apps.authentik", "kind": "http", "title": "routes"},
        {"from": "edge.traefik", "to": "apps.homepage", "kind": "http", "title": "routes"},
        {"from": "edge.traefik", "to": "apps.web", "kind": "http", "title": "routes"},
        {"from": "apps.notes", "to": "apps.authentik", "kind": "oidc", "title": "login"},
        {"from": "apps.web", "to": "apps.authentik", "kind": "oidc", "title": "login, no marker in its unit"},
    ],
    "views": {},
}
REAL = "real-lab-domain.test"


def hub_repo(extra=None, c4=True):
    d = fake_repo({**HUB_FILES, **(extra or {})})
    if c4:
        (d / C4_JSON).write_text(json.dumps({**(c4 if isinstance(c4, dict) else C4), "digest": c4_digest(d)}))
        (d / C4_VIEWS_JSON).write_text(json.dumps({"digest": c4_digest(d), "views": [{"id": v, "nodes": [], "edges": []} for v in ("login", "apps")]}))
    sums = subprocess.run(["sha256sum", "d3.min.js"], cwd=d / "web/vendor", capture_output=True, text=True).stdout
    (d / "web/vendor/SHA256SUMS").write_text(sums)
    return d


def hub_graph(d=None):
    return graph2(link(extract(d or hub_repo())))


class Hub(unittest.TestCase):
    def edges(self, g, kind):
        return {(e["from"], e["to"]) for e in g["edges"] if e["kind"] == kind}

    def test_vpn_source_is_the_routing_peer(self):
        apps = HUB_FILES["ansible/group_vars/all/apps.yml"].replace("  quiet:\n    host: pod-1\n    allow_from: []",
                                                                    "  quiet:\n    host: pod-1\n    allow_from: [vpn]")
        sets = HUB_FILES["ansible/group_vars/all/app_settings.yml"].replace("  lan:", '  vpn: "{{ overlay_cidr }}"\n  lan:')
        g = hub_graph(hub_repo({"ansible/group_vars/all/apps.yml": apps, "ansible/group_vars/all/app_settings.yml": sets}))
        self.assertIn(("service:router-peer", "app:quiet"), self.edges(g, "vpn"))
        self.assertNotIn("source vpn", "\n".join(x["what"] for x in g["gaps"]))

    def test_service_only_people_use_is_no_gap(self):
        c4 = {**C4, "elements": {**C4["elements"], "iot.ap": {"kind": "container", "title": "AP"}},
              "instances": {**C4["instances"], "home.pve1.edge.ap": "iot.ap"},
              "relations": C4["relations"] + [{"from": "phone", "to": "iot.ap", "kind": "", "title": "wifi"}]}
        g = hub_graph(hub_repo(c4=c4))
        self.assertIn("service:ap", {n["id"] for n in g["nodes"]})
        self.assertNotIn("service ap", "\n".join(x["what"] for x in g["gaps"]))

    def test_touches_none_is_answered(self):
        g = hub_graph(hub_repo({"docs/adr/0003-third.md": "# 3. Third thing\n\nStatus: Proposed\n\nTouches: none\n"}))
        self.assertIn("2 of 3 ADRs have no Touches: line", "\n".join(x["what"] for x in g["gaps"]))

    def test_services_from_c4(self):
        g = hub_graph()
        svc = {n["name"]: n["parent"] for n in g["nodes"] if n["kind"] == "service"}
        # ops plumbing and the apps' own elements are no services, pbs sits on the node
        self.assertEqual(svc, {"adguard": "host:edge", "pbs": "host:pve-1", "router-peer": "host:pod-2",
                               "traefik": "host:edge"})
        self.assertEqual(g["nodes"][0], {"id": "homelab", "kind": "root", "name": "data center", "parent": None})
        self.assertNotIn("container", {n["kind"] for n in g["nodes"]})
        self.assertNotIn("backup", {n["kind"] for n in g["nodes"]})
        for n in g["nodes"]:
            if n["kind"] in ("app", "service", "host"):
                self.assertIsInstance(n["c4_views"], list)

    def test_layers(self):
        c4 = {**C4, "nodes": {**C4["nodes"], "home.pve1.storage": {"kind": "lxc", "title": "storage"}}}
        apps = HUB_FILES["ansible/group_vars/all/apps.yml"] + "  ha:\n    host: haos\n    runtime: vm\n"
        net = (FILES["ansible/group_vars/all/network.yml"] + "  haos: pve-1\n"
               + "guest_os: {pod-1: rocky, haos: haos, ghost: debian}\nguest_os_version: {pod-1: '10'}\n")
        g = hub_graph(hub_repo({"ansible/group_vars/all/apps.yml": apps, "ansible/group_vars/all/network.yml": net}, c4=c4))
        layer = {n["id"]: n.get("layer") for n in g["nodes"] if n["kind"] in ("host", "app", "service")}
        self.assertEqual({k: v for k, v in layer.items() if k.startswith("host:")},
                         {"host:pve-1": "metal", "host:edge": "vm", "host:pod-1": "vm", "host:pod-2": "vm",
                          "host:storage": "lxc", "host:haos": None})
        self.assertEqual((layer["app:web"], layer["app:ha"]), ("podman", None))   # an appliance's app is no podman app
        self.assertEqual({v for k, v in layer.items() if k.startswith("service:")}, {"native"})
        whats = "\n".join(x["what"] for x in g["gaps"])
        self.assertIn("host haos has no layer", whats)
        hosts = {n["name"]: n for n in g["nodes"] if n["kind"] == "host"}
        self.assertEqual((hosts["pod-1"]["os"], hosts["pod-1"]["os_version"]), ("rocky", "10"))
        self.assertEqual(hosts["haos"]["os"], "haos")
        self.assertNotIn("os_version", hosts["haos"])
        self.assertNotIn("ghost", hosts)   # an os alone makes no host
        self.assertIn("host pod-2 has no os", whats)
        self.assertNotIn("host pod-1 has no os", whats)
        self.assertNotIn("host storage has no layer", whats)
        self.assertNotIn("has no layer", "\n".join(x["what"] for x in hub_graph(hub_repo(c4=False))["gaps"]))

    def test_routes_and_dns_from_the_c4_entry(self):
        g = hub_graph()
        routed = {"app:authentik", "app:homepage", "app:web", "app:notes"}
        self.assertEqual(self.edges(g, "routes"), {("service:traefik", a) for a in routed})
        self.assertEqual(self.edges(g, "dns"), {("service:adguard", a) for a in routed})

    def test_sso_forward_auth_and_oidc_marker(self):
        g = hub_graph()
        self.assertEqual(self.edges(g, "sso"), {("app:authentik", "app:web"), ("app:authentik", "app:notes")})
        apps = {n["name"]: n for n in g["nodes"] if n["kind"] == "app"}
        self.assertEqual(apps["web"]["sso_via"], ["forward-auth"])   # AddHost={{ h }}. is no marker
        self.assertEqual(apps["notes"]["sso_via"], ["oidc"])
        self.assertFalse(apps["homepage"]["sso"])

    def test_reads_vpn_push(self):
        g = hub_graph()
        # homepage is in the others' allow_from: they feed it
        self.assertEqual(self.edges(g, "reads"), {("app:authentik", "app:homepage"), ("app:web", "app:homepage"),
                                                  ("app:notes", "app:homepage")})
        # pod-2 runs the routing peer, the vpn edge comes from it, no source node
        self.assertEqual(self.edges(g, "vpn"), {("service:router-peer", "app:web")})
        self.assertEqual(self.edges(g, "push"), {("host:pod-1", "app:notes")})
        self.assertEqual([n["id"] for n in g["nodes"] if n["kind"] == "source"], [])

    def test_pbs_backups_and_helpers(self):
        g = hub_graph()
        self.assertEqual(self.edges(g, "backup"), {("service:pbs", "app:authentik"), ("service:pbs", "app:notes")})
        a = next(n for n in g["nodes"] if n["id"] == "app:authentik")
        self.assertEqual(a["helpers"], [{"name": "authentik-db", "role": "db"}])
        self.assertEqual(a["backups"], [{"name": "authentik", "host": "pod-1", "store": "service:pbs",
                                         "containers": ["authentik-db"]}])
        self.assertEqual(a["c4"], "apps.authentik")
        n = next(n for n in g["nodes"] if n["id"] == "app:notes")
        self.assertEqual(n["helpers"], [{"name": "notes-redis", "role": "cache"}])

    def test_edges_point_provider_to_dependent_with_severity(self):
        g = hub_graph()
        sev = {(e["from"], e["to"], e["kind"]): e["severity"] for e in g["edges"]}
        self.assertEqual(sev[("host:pve-1", "host:pod-1", "placed_on")], "gone")
        self.assertEqual(sev[("host:pod-1", "app:authentik", "runs_on")], "gone")
        self.assertEqual(sev[("service:traefik", "app:web", "routes")], "access")
        self.assertEqual(sev[("app:web", "app:homepage", "reads")], "read")

    def test_score_ordering(self):
        score = {n["id"]: n["score"] for n in hub_graph()["nodes"] if "score" in n}
        self.assertEqual(score["service:traefik"], 8)        # four routed apps lose access
        self.assertEqual(score["app:authentik"], 4.5)        # web + notes lose access, homepage a tile
        self.assertEqual(score["app:homepage"], 0)
        self.assertGreater(score["service:traefik"], score["app:homepage"])
        self.assertGreater(score["app:authentik"], score["app:homepage"])
        # pve-1 takes everything with it
        self.assertEqual(max(score, key=score.get), "host:pve-1")

    def test_gaps(self):
        whats = "\n".join(x["what"] for x in hub_graph()["gaps"])
        for want in ("backup job etc on pod-1 has no app", "backup job notes on pod-1 matched to app notes by its name",
                     "app quiet has no route and nothing says why",
                     "notes has a route, c4 has no relation from traefik to it",
                     "c4 has web log in at authentik over oidc, no AddHost=auth. marker"):
            self.assertIn(want, whats)
        self.assertNotIn("homepage has a route", whats)
        self.assertIn("no c4 export", "\n".join(x["what"] for x in hub_graph(hub_repo(c4=False))["gaps"]))

    def test_stale_c4_json_is_an_error(self):
        d = hub_repo()
        (d / "architecture/model.c4").write_text("model { changed }\n")
        self.assertIn("stale", "\n".join(link(extract(d)).errors))

    def test_gaps_page_and_determinism(self):
        self.assertEqual(json.dumps(hub_graph()), json.dumps(hub_graph()))
        p = gaps_page(hub_graph())
        self.assertTrue(p.startswith("<!-- generated by scripts/docgen, don't edit -->\n# Gaps\n"))
        self.assertIn("| backup job etc on pod-1 has no app | `ansible/host_vars/pod-1.yml` |", p)
        self.assertEqual(GAPS_PAGE, "docs/generated/gaps.md")


# likec4 export json with layout, trimmed by check_c4.slim_views
EXPORT = {"views": {
    "login": {"_type": "dynamic", "title": "Flows / Login", "description": {"txt": "how a login goes"},
              "bounds": {"x": 0, "y": 0, "width": 800.4, "height": 300.6},
              "nodes": [{"id": "household", "parent": None, "title": "Household", "kind": "actor", "shape": "person",
                         "color": "green", "modelRef": "household", "x": 10.2, "y": 20.7, "width": 100, "height": 80,
                         "labelBBox": {}, "children": []},
                        {"id": "edge.traefik", "parent": None, "title": "Traefik", "kind": "container", "shape": "component",
                         "color": "primary", "technology": "reverse proxy", "modelRef": "edge.traefik",
                         "x": 300, "y": 20, "width": 120, "height": 80}],
              "edges": [{"id": "step-02", "source": "edge.traefik", "target": "household", "label": "session",
                         "points": [[420.4, 60], [110, 60.6]], "color": "gray", "line": "dashed", "head": "normal",
                         "labelBBox": {}, "relations": []},
                        {"id": "step-01", "source": "household", "target": "edge.traefik", "label": "opens",
                         "points": [[110, 50], [300, 50]], "color": "gray", "line": "solid", "head": "normal"},
                        {"id": "step-03:alt.01:when.01", "source": "household", "target": "edge.traefik", "label": "a",
                         "points": [], "color": "gray", "line": "solid", "head": "normal"}]},
    "physical": {"_type": "deployment", "title": "physical", "bounds": {"x": 0, "y": 0, "width": 10, "height": 10},
                 "nodes": [{"id": "home.pve1", "parent": None, "title": "pve-1", "kind": "node", "shape": "rectangle",
                            "color": "slate", "deploymentRef": "home.pve1", "x": 0, "y": 0, "width": 10, "height": 10}],
                 "edges": [{"id": "ab12cd", "source": "home.pve1", "target": "home.pve1", "label": "[...]",
                            "points": [[1, 2]], "color": "gray", "line": "dashed", "head": "normal"}]},
}}


class C4Views(unittest.TestCase):
    def views(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from check_c4 import slim_views
        d = hub_repo()
        data = json.loads(slim_views(EXPORT, d))
        self.assertEqual(data["digest"], c4_digest(d))
        return {v["id"]: v for v in data["views"]}

    def test_shape(self):
        v = self.views()
        self.assertEqual(list(v), ["login", "physical"])
        login = v["login"]
        self.assertEqual((login["kind"], login["title"], login["description"]), ("dynamic", "Flows / Login", "how a login goes"))
        self.assertEqual(login["bounds"], {"x": 0, "y": 0, "width": 800, "height": 301})
        self.assertEqual(login["nodes"][0], {"id": "edge.traefik", "title": "Traefik", "kind": "container",
                                             "shape": "component", "color": "primary", "parent": None, "ref": "edge.traefik",
                                             "technology": "reverse proxy", "x": 300, "y": 20, "width": 120, "height": 80})
        self.assertEqual(login["nodes"][1]["x"], 10)
        self.assertEqual(v["physical"]["nodes"][0]["ref"], "home.pve1")   # deploymentRef
        self.assertNotIn("step", v["physical"]["edges"][0])

    def test_dynamic_steps(self):
        edges = self.views()["login"]["edges"]
        self.assertEqual([(e["id"], e["step"]) for e in edges],
                         [("step-01", 1), ("step-02", 2), ("step-03:alt.01:when.01", 3)])
        self.assertEqual(edges[1]["points"], [[420, 60], [110, 61]])
        self.assertEqual(edges[2]["branch"], "alt.01:when.01")
        self.assertNotIn("labelBBox", edges[1])

    def test_stale_views_is_an_error(self):
        d = hub_repo()
        (d / C4_VIEWS_JSON).write_text(json.dumps({"digest": "old", "views": []}))
        self.assertIn(f"{C4_VIEWS_JSON}: stale", "\n".join(link(extract(d)).errors))


# the data contract: copies, c4 relation kinds, paths
C4_MORE = {**C4,
           "elements": {**C4["elements"], "storage.samba": {"kind": "store", "title": "Samba"},
                        "ops.rsyslog": {"kind": "container", "title": "rsyslog", "tags": ["ops"]},
                        "egress": {"kind": "system", "title": "Egress"},
                        "egress.squid": {"kind": "container", "title": "Squid"},
                        "iot": {"kind": "system", "title": "IoT"},
                        "storage.pbs": {"kind": "store", "title": "PBS"},
                        "storage.pbs-copy": {"kind": "store", "title": "PBS copy"},
                        "storage.pbs-client": {"kind": "container", "title": "Backup client", "tags": ["ops"]},
                        "obs.loki": {"kind": "store", "title": "Loki"}},
           "instances": {**C4["instances"], "home.pve1.pbs.samba": "storage.samba", "home.pve1.pod1.rsyslog": "ops.rsyslog",
                         "home.pve1.edge.rsyslog": "ops.rsyslog", "home.pve1.pbs.squid": "egress.squid",
                         "home.pve1.pbs.pbs": "storage.pbs", "home.pve1.pbs.pbs-copy": "storage.pbs-copy",
                         "home.pve1.pbs.pbs-client": "storage.pbs-client", "home.pve1.pod1.loki": "obs.loki"},
           "relations": C4["relations"] + [
               {"from": "apps.notes", "to": "storage.samba", "kind": "virtiofs", "title": "files"},
               {"from": "ops.rsyslog", "to": "apps.quiet", "kind": "relp", "title": "logs"},
               {"from": "apps.homepage", "to": "egress.squid", "kind": "https", "title": "icons"},
               {"from": "apps.homepage", "to": "apps.quiet", "kind": "http", "title": "widget"},
               {"from": "iot", "to": "egress.squid", "kind": "http", "title": "apt"},
               {"from": "storage.pbs-client", "to": "storage.samba", "kind": "backup", "title": "pool data"},
               {"from": "storage.pbs", "to": "storage.pbs-copy", "kind": "copy", "title": "sync"},
               {"from": "storage.samba", "to": "obs.loki", "kind": "file", "title": "tailed"},
               {"from": "apps.quiet", "to": "storage.samba", "kind": "", "title": "untyped stays a gap"}]}
APPS_TWO = HUB_FILES["ansible/group_vars/all/apps.yml"] + "  ddns:\n    hosts: [pod-1, pod-2]\n    allow_from: [homepage]\n"


class Contract(unittest.TestCase):
    def edges(self, g, kind):
        return {(e["from"], e["to"]) for e in g["edges"] if e["kind"] == kind}

    def graph(self):
        return graph2(link(extract(hub_repo({"ansible/group_vars/all/apps.yml": APPS_TWO}, c4=C4_MORE))))

    def test_one_node_per_copy(self):
        g = self.graph()
        ids = {n["id"] for n in g["nodes"]}
        self.assertNotIn("app:ddns", ids)
        for h in ("pod-1", "pod-2"):
            n = next(n for n in g["nodes"] if n["id"] == f"app:ddns@{h}")
            self.assertEqual((n["name"], n["parent"], n["instance_of"]), ("ddns", f"host:{h}", "app:ddns"))
        self.assertEqual({e for e in self.edges(g, "runs_on") if "ddns" in e[1]},
                         {("host:pod-1", "app:ddns@pod-1"), ("host:pod-2", "app:ddns@pod-2")})
        # an edge that isn't host bound goes to every copy
        self.assertTrue({("app:ddns@pod-1", "app:homepage"), ("app:ddns@pod-2", "app:homepage")} <= self.edges(g, "reads"))

    def test_c4_kinds(self):
        g = self.graph()
        self.assertEqual(self.edges(g, "stores"), {("service:samba", "app:notes")})
        # relp from ops plumbing: the hosts running it
        self.assertEqual(self.edges(g, "logs"), {("app:quiet", "host:pod-1"), ("app:quiet", "host:edge")})
        self.assertEqual(self.edges(g, "egress"), {("service:squid", "app:homepage")})
        self.assertIn(("app:quiet", "app:homepage"), self.edges(g, "reads"))
        sev = {e["kind"]: e["severity"] for e in g["edges"]}
        self.assertEqual((sev["stores"], sev["logs"], sev["egress"]), ("gone", "protect", "access"))
        whats = "\n".join(x["what"] for x in g["gaps"])
        self.assertIn("c4 iot -> egress.squid (http) has a whole system at one end", whats)
        self.assertNotIn(("service:traefik", "app:web"), self.edges(g, "reads"))   # routes carry traefik's http

    def test_backup_copy_file_kinds(self):
        g = self.graph()
        sev = {(e["from"], e["to"], e["kind"]): e["severity"] for e in g["edges"]}
        self.assertEqual(sev[("service:samba", "service:pbs", "backup")], "read")
        self.assertEqual(sev[("service:pbs", "service:pbs-copy", "backup")], "protect")
        self.assertEqual(sev[("service:samba", "service:loki", "reads")], "read")

    def test_vpn_is_remote(self):
        g = hub_graph()
        self.assertEqual({e["severity"] for e in g["edges"] if e["kind"] == "vpn"}, {"remote"})

    def test_pve_cluster_mesh(self):
        d = hub_repo({"ansible/group_vars/all/network.yml": "guest_nodes:\n  pod-1: pve-1\n  pod-2: pve-2\n  edge: pve-3\n"})
        g = graph2(link(extract(d)))
        nodes = sorted(n["id"] for n in g["nodes"] if n.get("role") == "node")
        want = {(a, b) for i, a in enumerate(nodes) for b in nodes[i + 1:]}
        self.assertEqual(self.edges(g, "cluster"), want)
        self.assertEqual({e["severity"] for e in g["edges"] if e["kind"] == "cluster"}, {"meta"})

    def test_protect_scores_nothing(self):
        self.assertEqual(scores([{"from": "a", "to": "b", "kind": "logs", "severity": "protect"}]), {"a": 0})

    def test_playbooks_and_paths(self):
        g = graph2(link(extract(d := hub_repo())), repo=d)
        web = next(n for n in g["nodes"] if n["id"] == "app:web")
        self.assertEqual(web["playbooks"], ["playbook:deploy-app.yml", "playbook:site.yml"])
        pb = next(n for n in g["nodes"] if n["id"] == "playbook:deploy-app.yml")
        self.assertEqual(pb["path"], "ansible/playbooks/deploy-app.yml")
        self.assertEqual(check_graph(g, d), [])
        self.assertEqual(g["meta"]["schema"], 3)

    def test_check_graph_finds_breakage(self):
        g = hub_graph()
        g["edges"].append({"from": "app:web", "to": "app:nope", "kind": "reads", "severity": "read"})
        g["edges"].append({"from": "host:pod-1", "to": "app:web", "kind": "runs_on", "severity": "gone"})
        g["edges"].append({"from": "app:web", "to": "app:notes", "kind": "targets", "severity": "gone"})
        next(n for n in g["nodes"] if n["id"] == "app:notes")["layer"] = "docker"
        errs = "\n".join(check_graph(g, Path(".")))
        self.assertIn("app:notes: layer docker", errs)
        self.assertIn("no node app:nope", errs)
        self.assertIn("app:web: 2 runs_on edges", errs)
        self.assertIn("(targets): severity gone", errs)
        self.assertIn("score", errs)

    def test_c4_views_get_graph_ids(self):
        ids = {}
        graph2(link(extract(hub_repo({"ansible/group_vars/all/apps.yml": APPS_TWO}, c4=C4_MORE))), c4_ids=ids)
        views = {"views": [{"id": "x", "nodes": [{"id": "apps.authentik.pg", "ref": "apps.authentik.pg"},
                                                  {"id": "household", "ref": "household"},
                                                  {"id": "home.pve1.pod1", "ref": "home.pve1.pod1"}]}]}
        got = [n["graph_id"] for n in c4_views_with_ids(views, ids)["views"][0]["nodes"]]
        self.assertEqual(got, ["app:authentik", None, "host:pod-1"])


class Site(unittest.TestCase):
    def build(self, values=None, target="lab"):
        d = hub_repo({
            ".gitignore": "docs/private.md\nansible/group_vars/all/vault.yml\nansible/group_vars/all/private/private.yml\n",
            "docs/private.md": f"# private\n\n{SECRET}\n",
            "ansible/group_vars/all/private/private.yml": f"domain: {REAL}\nadmin_user: {SECRET}\n",
        })
        subprocess.run(["git", "init", "-q", str(d)], check=True)
        m = link(extract(d))
        out = Path(tempfile.mkdtemp())
        vals = load_values(values(d) if values else d / EXAMPLE_VALUES)
        files = site(d, m, out, "https://pages.example/", target, vals)
        return d, out, files

    def text(self, out):
        return "\n".join(f.read_text() for f in out.rglob("*") if f.is_file())

    def test_layout(self):
        _, out, files = self.build()
        for want in ("hub/index.html", "hub/v2/index.html", "hub/vendor/d3.min.js",
                     "hub/vendor/SHA256SUMS", "hub/data/graph.json", "hub/data/docs.json", "hub/docs/README.md",
                     "hub/docs/docs/apps.md", "hub/docs/docs/adr/0001-first.md", "hub/docs/docs/generated/hosts/README.md"):
            self.assertIn(want, files)
        index = (out / "hub/index.html").read_text()
        self.assertNotIn("hub/v1/index.html", files)   # only the newest version goes out
        self.assertIn('content="0; url=v2/"', index)
        self.assertNotIn("../graph/", index)   # the v1 page is gone
        self.assertIn('rel="icon" href="data:image/svg+xml', index)
        g = json.loads((out / "hub/data/graph.json").read_text())
        self.assertEqual(g["meta"]["schema"], 3)
        self.assertEqual(g["meta"]["c4_url"], "https://pages.example/")

    def test_docs_json_sorted_and_gitignored_left_out(self):
        _, out, files = self.build()
        docs = json.loads((out / "hub/data/docs.json").read_text())
        self.assertEqual(docs[-1], {"path": "../../versions/", "title": "versions", "group": "pages", "external": True,
                                    "lab_only": True})
        self.assertNotIn("c4-views", json.dumps(docs))
        body = docs[:-1]
        self.assertEqual(body, sorted(body, key=lambda e: (e["group"], e["path"])))
        adr = next(e for e in body if e["path"] == "docs/adr/0001-first.md")
        self.assertEqual((adr["title"], adr["group"], adr["status"]), ("1. First thing", "adr", "Superseded"))
        self.assertIn({"path": "docs/generated/hosts/README.md", "title": "Hosts", "group": "generated"}, body)
        self.assertNotIn("hub/docs/docs/private.md", files)

    def test_no_private_value_anywhere(self):
        _, out, _ = self.build()
        self.assertNotIn(SECRET, self.text(out))
        _, out, _ = self.build(values=lambda d: d / "ansible/group_vars/all/private/private.yml")
        self.assertNotIn(SECRET, self.text(out))   # admin_user isn't on the allowlist

    def test_default_values_are_the_example(self):
        _, out, _ = self.build()
        self.assertIn("https://web.example.org/", (out / "hub/docs/docs/apps.md").read_text())
        self.assertIn("https://notes.example.org", (out / "hub/data/graph.json").read_text())

    def test_real_values_fill_the_site_only(self):
        d, out, _ = self.build(values=lambda d: d / "ansible/group_vars/all/private/private.yml")
        self.assertIn(f"https://web.{REAL}/", (out / "hub/docs/docs/apps.md").read_text())
        self.assertIn(f"https://notes.{REAL}", (out / "hub/data/graph.json").read_text())
        # the repo keeps <domain>: the source doc, the committed pages
        self.assertIn("<domain>", (d / "docs/apps.md").read_text())
        m = link(extract(d))
        committed = "\n".join(pages(m).values()) + graph(m) + gaps_page(graph2(m))
        self.assertNotIn(REAL, committed)

    def test_pages_target(self):
        _, out, files = self.build(target="pages")
        self.assertNotIn("../graph/", (out / "hub/index.html").read_text())
        v = (out / "hub/versions/index.html").read_text()
        self.assertIn("example data", v)
        self.assertIn('rel="icon"', v)
        self.assertIn("<td>authentik-db</td><td>docker.io/library/postgres</td><td>16</td><td>16</td><td>-</td>"
                      "<td>16</td><td class=\"status\">example</td>", v)
        docs = json.loads((out / "hub/data/docs.json").read_text())
        self.assertEqual(docs[-1], {"path": "../versions/", "title": "versions", "group": "pages", "external": True})

    def test_versions_example_only_on_pages(self):
        _, _, files = self.build()
        self.assertNotIn("hub/versions/index.html", files)
        self.assertNotIn("hub/data/versions.json", files)   # the lab's comes from roles/app_versions
        _, out, _ = self.build(target="pages")
        v = json.loads((out / "hub/data/versions.json").read_text())
        self.assertFalse(v["live"])
        self.assertIn({"app": "authentik", "hosts": ["pod-1"], "container": "authentik-db", "image": "docker.io/library/postgres",
                       "tag": "16", "running": "16", "built": "", "newest": "16", "status": "example"}, v["rows"])
        self.assertNotIn("authentik-infra", [r["container"] for r in v["rows"]])

    def test_sources_ship_without_secrets(self):
        d = hub_repo({"ansible/roles/podman_app/tasks/main.yml": "- name: x\n  debug:\n",
                      "ansible/roles/podman_app/vars/vault.yml": "$ANSIBLE_VAULT;1.1;AES256\n6162\n",
                      "ansible/roles/podman_app/defaults/main.yml": "a: 1\n"})
        out = Path(tempfile.mkdtemp())
        files = site(d, link(extract(d)), out, "", "lab", {})
        src = json.loads((out / "hub/data/sources.json").read_text())
        self.assertIn("ansible/playbooks/deploy-app.yml", src)
        self.assertIn("ansible/roles/podman_app/tasks/main.yml", src)
        self.assertNotIn("ansible/roles/podman_app/vars/vault.yml", src)
        self.assertNotIn("hub/src/ansible/roles/podman_app/vars/vault.yml", files)
        self.assertIn("hub/src/ansible/roles/podman_app/defaults/main.yml", files)

    def test_docs_name_their_nodes(self):
        d = hub_repo({"docs/adr/0002-second.md": "# 2. Second\n\nStatus: Accepted\nTouches: app:web, host:pod-2\n"})
        out = Path(tempfile.mkdtemp())
        site(d, link(extract(d)), out, "", "lab", {})
        docs = {e["path"]: e for e in json.loads((out / "hub/data/docs.json").read_text())}
        self.assertEqual(docs["docs/adr/0002-second.md"]["nodes"], ["app:web", "host:pod-2"])
        self.assertNotIn("nodes", docs["docs/adr/0001-first.md"])
        bad = hub_repo({"docs/adr/0002-second.md": "# 2. Second\n\nStatus: Accepted\nTouches: app:nope\n"})
        with self.assertRaises(SystemExit):
            site(bad, link(extract(bad)), Path(tempfile.mkdtemp()), "", "lab", {})

    def test_c4_views_copied(self):
        _, out, files = self.build()
        self.assertIn("hub/data/c4-views.json", files)
        self.assertEqual(json.loads((out / "hub/data/c4-views.json").read_text())["views"][0]["id"], "login")

    def test_vendor_hash_mismatch_stops_the_build(self):
        d = hub_repo()
        (d / "web/vendor/d3.min.js").write_text("// tampered\n")
        with self.assertRaises(SystemExit):
            site(d, link(extract(d)), Path(tempfile.mkdtemp()), "", "lab", {})


if __name__ == "__main__":
    unittest.main()
