#!/usr/bin/env bash
# step 2 prep on a pg vm (alma 10 v2), run as root: base config, hosts, firewalld, watchdog, pgdg packages
# ends with a v2 check: every binary has to run on the v2 cpu
# needs /tmp/node-files/
set -euo pipefail

PGDG_REPO=https://download.postgresql.org/pub/repos/yum/reporpms/EL-10-x86_64/pgdg-redhat-repo-latest.noarch.rpm
# the sandbox (pgadmin, databasus, pgbackrest repo) sits on the lan, routed in without snat
SANDBOX=sandbox

bash /tmp/node-files/install.sh

# etcd and patroni talk by name, not through dns
# proxmox's cloud-init user-data has manage_etc_hosts: true, so /etc/hosts is rebuilt from the template on every boot.
# the lines go into the template (survives reboots) and into the live file
for f in /etc/cloud/templates/hosts.redhat.tmpl /etc/hosts; do
  for i in 1 2 3; do grep -q "^10.10.0.1$((3 + i)) pg-$i\$" $f || echo "10.10.0.1$((3 + i)) pg-$i" >> $f; done
done

# zone pg: the lab net + the sandbox. 5432 postgres, 8008 patroni rest, 2379/2380 etcd
dnf -y -q install firewalld
systemctl enable -q --now firewalld
f="firewall-cmd -q --permanent"
# rerun-safe: the zone may exist already
$f --new-zone=pg 2>/dev/null || true
$f --zone=pg --add-source=10.10.0.0/24 --add-source=$SANDBOX/32
$f --zone=pg --add-service=ssh
$f --zone=pg --add-port={5432,8008,2379,2380}/tcp
$f --zone=public --remove-service=cockpit --remove-service=dhcpv6-client
firewall-cmd -q --reload

# watchdog for patroni's fencing, owner set once the postgres user exists (below)
echo i6300esb > /etc/modules-load.d/watchdog.conf
modprobe i6300esb
echo 'KERNEL=="watchdog*", OWNER="postgres", GROUP="postgres", MODE="0600"' > /etc/udev/rules.d/61-watchdog.rules
restorecon /etc/modules-load.d/watchdog.conf /etc/udev/rules.d/61-watchdog.rules

# pgdg builds its el10 binaries for x86-64-v3 (postgres: "CPU ISA level is lower than required" on these v2 vms)
# so postgres + psycopg2 come from alma's v2 appstream, pgdg only for patroni (noarch) and etcd (go, runs on v2)
dnf -y -q install "$PGDG_REPO"
for r in $(dnf repolist all 2>/dev/null | awk '/^pgdg1[0-9] / {print $1}'); do dnf config-manager --set-disabled "$r"; done
extras=$(dnf repolist all 2>/dev/null | awk '/pgdg-rhel10-extras/ {print $1; exit}')
[ -n "$extras" ] && dnf config-manager --set-enabled "$extras"
dnf config-manager --save --setopt='pgdg-common.exclude=postgresql* python3-psycopg2* libpq5*'
# pgdg libpq5 replaces alma libpq and is v3 too, keep alma's
dnf -y -q remove 'postgresql18*PGDG*' 'python3-psycopg2-*PGDG*' 2>/dev/null || true
# swap refuses (conflicting requests), only psycopg2 needs libpq.so.5 and patroni is stopped
if rpm -q libpq5 >/dev/null 2>&1; then rpm -e --nodeps libpq5; fi
dnf -y -q install libpq
dnf -y -q install postgresql18-server postgresql18-contrib python3-psycopg2 patroni patroni-etcd etcd
PG_BIN=$(dirname "$(rpm -ql postgresql18-server | grep -m1 '/bin/postgres$')")
echo "$(hostname): postgres binaries in $PG_BIN"

udevadm trigger --action=add && udevadm settle
echo "$(hostname): $(rpm -q --qf '%{name}-%{version} %{arch}  ' postgresql18-server python3-psycopg2 patroni etcd)"
echo "$(hostname): watchdog $(ls -l /dev/watchdog | awk '{print $3":"$4}'), selinux $(getenforce)"

# the v2 check: a v3 binary dies with SIGILL (exit 132) on this cpu
for bin in "$PG_BIN/postgres" /usr/bin/etcd; do
  if out=$("$bin" --version 2>&1); then echo "$(hostname): ok $out"; else echo "$(hostname): FAIL $bin rc=$? $out"; fi
done
# --version barely runs any code, a throwaway initdb runs a real chunk of postgres
d=$(mktemp -d); chown postgres: "$d"
if sudo -u postgres "$PG_BIN/initdb" -D "$d/data" >/dev/null 2>&1; then echo "$(hostname): ok initdb"; else echo "$(hostname): FAIL initdb rc=$?"; fi
rm -rf "$d"
# import alone runs no libpq code, parse_dsn does
python3 -c 'import patroni, psycopg2.extensions as e; e.parse_dsn("host=x")' && echo "$(hostname): ok patroni $(patroni --version 2>&1)"
