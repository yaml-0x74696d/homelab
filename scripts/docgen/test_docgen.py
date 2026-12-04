"""Tests on a small fake repo in a temp dir. Run: python3 -m unittest discover -s scripts/docgen"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from extract import extract, pattern  # noqa: E402
from link import link  # noqa: E402
from render import adr_lines, graph, place, playbook_table, what_runs_warnings  # noqa: E402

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
    "ansible/playbooks/site.yml": "---\n- import_playbook: one.yml\n",
    "docs/adr/0001-first.md": "# 1. First thing\n\nStatus: Superseded by [0002](0002-second.md)\n",
    "docs/adr/0002-second.md": "# 2. Second thing\n\nStatus: Accepted\n",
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
        self.assertEqual(rows[0], "| `site.yml` | the imported ones | the lot | by hand |")
        # new row, no shared prefix and first by name: in front of the closest known row
        self.assertEqual(rows[1], "| `banner.yml` | `all`, `pod_vms` | from banner.yml | by hand |")
        self.assertEqual(rows[2], "| `one.yml` | `pod_vms` | hand text | Semaphore |")
        self.assertNotIn("gone.yml", "\n".join(rows))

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

    def test_what_runs_warnings(self):
        readme = "## What runs\n\n| Group | App | Host | Purpose |\n|---|---|---|---|\n| x | Web | pod-1 | y |\n\n## Next\n"
        w = "\n".join(what_runs_warnings(model(), readme))
        self.assertIn("web runs on pod-2", w)
        self.assertIn("no row for gate", w)

    def test_graph_is_deterministic_and_has_no_private_values(self):
        a, b = graph(model()), graph(model())
        self.assertEqual(a, b)
        self.assertNotIn(SECRET, a)
        g = json.loads(a)
        self.assertIn({"from": "app:web", "to": "host:pod-2", "kind": "runs_on"}, g["edges"])


if __name__ == "__main__":
    unittest.main()
