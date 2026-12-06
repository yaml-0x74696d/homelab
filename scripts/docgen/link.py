"""Swap the names for objects. A name that points nowhere is an error: that's the drift check."""


def link(m):
    err = m.errors.append

    for h in m.hosts.values():
        if isinstance(h.node, str):
            h.node = m.nodes[h.node]
            h.node.guests.append(h)
    for g in m.groups.values():
        g.hosts = [m.hosts[h] for h in g.hosts]

    for a in m.apps.values():
        hosts = []
        for h in a.hosts:
            if h in m.hosts:
                hosts.append(m.hosts[h])
                m.hosts[h].apps.append(a)
            else:
                err(f"apps.yml: {a.name} runs on {h}, no such host")
        a.hosts = hosts
        froms = []
        for s in a.allow_from:
            # app_sources first: `netbird` there is pod-2 (the routing peer), not the netbird app
            if s in m.sources:
                froms.append(s)
            elif s in m.apps:
                froms.append(m.apps[s])
            else:
                err(f"apps.yml: {a.name} allow_from {s}, not in app_sources or apps")
        a.allow_from = froms

    for j in m.jobs:
        if j.host not in m.hosts:
            err(f"host_vars/{j.host}.yml: pbs job {j.name} on a host the inventory doesn't know")
            continue
        j.host = m.hosts[j.host]
        j.host.jobs.append(j)
        if j.app is not None:
            if j.app in m.apps:
                j.app = m.apps[j.app]
                j.app.jobs.append(j)
            else:
                err(f"host_vars/{j.host.name}.yml: pbs job {j.name} app {j.app}, no such app")
                j.app = None

    for pb in m.playbooks.values():
        for play in pb.plays:
            refs = []
            for n in play.hosts:
                if n in m.groups:
                    refs.append(m.groups[n])
                elif n in m.hosts:
                    refs.append(m.hosts[n])
                elif n != "localhost":
                    err(f"playbooks/{pb.name}: hosts {n}, no such group or host")
            play.hosts = refs
        for imp in pb.imports:
            if imp not in m.playbooks:
                err(f"playbooks/{pb.name}: imports {imp}, no such playbook")

    for a in m.adrs.values():
        if a.superseded_by:
            num = int(a.superseded_by[:4])
            a.superseded_by = m.adrs.get(num)
            if a.superseded_by is None:
                err(f"docs/adr/{a.file}: superseded by {num}, no such adr")
    return m
