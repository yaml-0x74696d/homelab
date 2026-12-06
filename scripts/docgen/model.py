"""The objects. Extract fills them with plain string ids, link.py swaps the ids for objects."""
from dataclasses import dataclass, field


@dataclass(eq=False)
class Node:
    """a proxmox node"""
    name: str
    guests: list = field(default_factory=list)


@dataclass(eq=False)
class Host:
    """anything ansible or tofu knows by name: guest, node, bare metal"""
    name: str
    groups: list = field(default_factory=list)
    node: object = None        # Node, None for bare metal and the nodes themselves
    ip_var: str = ""           # the var in its inventory ansible_host, "{{ pod1_ip }}" -> pod1_ip
    os: str = ""               # guest_os in network.yml, "" when it's not there
    os_version: str = ""       # guest_os_version
    apps: list = field(default_factory=list)
    jobs: list = field(default_factory=list)


@dataclass(eq=False)
class Group:
    name: str
    hosts: list = field(default_factory=list)


@dataclass(eq=False)
class Route:
    host: str                  # subdomain, <domain> left out
    path: str = ""
    middlewares: list = field(default_factory=list)


@dataclass(eq=False)
class App:
    name: str
    hosts: list                # Host
    runtime: str = "podman"
    dir: str = ""              # ansible/apps/<app> when it exists
    routes: list = field(default_factory=list)
    allow_from: list = field(default_factory=list)   # App, Host or a source name from app_sources
    secrets: list = field(default_factory=list)      # names only, never values
    containers: list = field(default_factory=list)
    images: dict = field(default_factory=dict)       # container -> image
    tags: dict = field(default_factory=dict)         # container -> tag
    extra_ports: bool = False
    tier: object = None
    addhosts: list = field(default_factory=list)     # AddHost=<sub>. in its unit templates, templated ones left out
    jobs: list = field(default_factory=list)


@dataclass(eq=False)
class BackupJob:
    name: str
    host: object
    app: object = None
    by_name: bool = False      # app guessed from the job name, no app: key
    container: str = ""        # the container a dump job reads (container: key), "" for files


@dataclass(eq=False)
class Play:
    hosts: list                # Group or Host, from the hosts: pattern
    excluded: list = field(default_factory=list)
    roles: list = field(default_factory=list)       # roles: and include_role/import_role, in run order


@dataclass(eq=False)
class Playbook:
    name: str
    plays: list = field(default_factory=list)
    imports: list = field(default_factory=list)
    import_apps: list = field(default_factory=list)  # vars.app of the imports (site.yml -> deploy-app.yml)


@dataclass(eq=False)
class Adr:
    num: int
    title: str
    file: str
    status: str
    superseded_by: object = None   # Adr
    text: str = ""                 # for the word match on app names
    touches: list = field(default_factory=list)   # graph ids from its Touches: line, unchecked here


@dataclass
class Model:
    nodes: dict = field(default_factory=dict)
    hosts: dict = field(default_factory=dict)
    groups: dict = field(default_factory=dict)
    apps: dict = field(default_factory=dict)
    sources: set = field(default_factory=set)   # app_sources keys, firewall source names
    source_vars: dict = field(default_factory=dict)   # source -> the var its value names, "{{ edge_ip }}" -> edge_ip
    c4: dict = None                             # docs/generated/c4.json, None when it isn't there
    settings: dict = field(default_factory=dict)      # app_settings.yml, unrendered
    jobs: list = field(default_factory=list)
    playbooks: dict = field(default_factory=dict)
    adrs: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
