#!/usr/bin/env bash
# step 2 on ctl-0: pgbackrest from tls to ssh (tim: no ca to manage)
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ~/k8s-outputs
exec > >(tee ~/k8s-outputs/92-step2-pgbackrest-ssh.txt) 2>&1
S=sandbox
# guide: the key may only run pgbackrest, ssh passes the remote command line in SSH_ORIGINAL_COMMAND
restrict='no-agent-forwarding,no-X11-forwarding,no-port-forwarding,command="/usr/bin/pgbackrest ${SSH_ORIGINAL_COMMAND#* }"'

echo "== keys"
pubS=$(ssh "$S" 'sudo bash -s -- pgbackrest /home/pgbackrest' < ssh-keys.sh)
declare -A pub hk
for n in 1 2 3; do pub[$n]=$(ssh "pg-$n" 'sudo bash -s -- postgres /var/lib/pgsql' < ssh-keys.sh); done
# host keys over ctl-0's own verified sessions, so no trust-on-first-use between the hosts
hkS=$(ssh "$S" 'cut -d" " -f1,2 /etc/ssh/ssh_host_ed25519_key.pub' </dev/null)
for n in 1 2 3; do hk[$n]=$(ssh "pg-$n" 'cut -d" " -f1,2 /etc/ssh/ssh_host_ed25519_key.pub' </dev/null); done

echo "== authorized_keys + known_hosts"
{ for n in 1 2 3; do echo "$restrict ${pub[$n]}"; done; } | ssh "$S" 'sudo -u pgbackrest tee /home/pgbackrest/.ssh/authorized_keys >/dev/null && sudo chmod 600 /home/pgbackrest/.ssh/authorized_keys'
{ for n in 1 2 3; do echo "pg-$n ${hk[$n]}"; done; } | ssh "$S" 'sudo -u pgbackrest tee /home/pgbackrest/.ssh/known_hosts >/dev/null'
for n in 1 2 3; do
  echo "$restrict $pubS" | ssh "pg-$n" 'sudo -u postgres tee /var/lib/pgsql/.ssh/authorized_keys >/dev/null && sudo chmod 600 /var/lib/pgsql/.ssh/authorized_keys && sudo restorecon -R /var/lib/pgsql/.ssh'
  echo "sandbox $hkS" | ssh "pg-$n" 'sudo -u postgres tee /var/lib/pgsql/.ssh/known_hosts >/dev/null'
done

echo "== configs: tls options out, ssh users in"
ssh "$S" "sudo sed -i -E '/^(tls-server-|pg[0-9]+-host-(type|ca-file|cert-file|key-file|user)=|# tls server)/d; s/^(pg([0-9]+)-host=.*)\$/\1\npg\2-host-user=postgres/' /etc/pgbackrest/pgbackrest.conf" </dev/null
for n in 1 2 3; do
  ssh "pg-$n" "sudo sed -i -E '/^(tls-server-|repo1-host-(type|ca-file|cert-file|key-file|user)=|# tls server)/d; s/^(repo1-host=sandbox)\$/\1\nrepo1-host-user=pgbackrest/' /etc/pgbackrest/pgbackrest.conf" </dev/null
done

echo "== tls server, certs, ca and port 8432 gone"
off='sudo systemctl disable -q --now pgbackrest; sudo rm -f /etc/systemd/system/pgbackrest.service; sudo systemctl daemon-reload; sudo rm -rf /etc/pgbackrest/cert'
ssh "$S" "$off; [ -f /etc/pgbackrest-ca/cipher.pass ] && sudo install -m 600 /etc/pgbackrest-ca/cipher.pass /root/pg-lab-cipher.pass; sudo rm -rf /etc/pgbackrest-ca; echo \"sandbox: \$(sudo grep -cE '^(tls|pg[0-9]-host-type)' /etc/pgbackrest/pgbackrest.conf) tls lines left, cipher copy \$(sudo test -f /root/pg-lab-cipher.pass && echo kept)\"" </dev/null
for n in 1 2 3; do
  ssh "pg-$n" "$off; sudo firewall-cmd -q --permanent --zone=pg --remove-port=8432/tcp; sudo firewall-cmd -q --reload; echo \"pg-$n: \$(sudo grep -cE '^(tls|repo1-host-type)' /etc/pgbackrest/pgbackrest.conf) tls lines left, 8432 open: \$(sudo firewall-cmd --zone=pg --query-port=8432/tcp)\"" </dev/null || true
done

echo "== ssh both ways: forced command + key exchange"
for n in 1 2 3; do
  ssh "$S" "sudo -u pgbackrest ssh -v postgres@pg-$n pgbackrest version 2>&1 | grep -E 'kex: algorithm|^pgBackRest' | sed 's/^/sandbox -> pg-$n: /'" </dev/null
  ssh "pg-$n" "sudo -u postgres ssh -v pgbackrest@sandbox pgbackrest version 2>&1 | grep -E 'kex: algorithm|^pgBackRest' | sed 's/^/pg-$n -> sandbox: /'" </dev/null
done

echo "== check + incremental backup over ssh"
br='sudo -u pgbackrest pgbackrest --stanza=pg-lab'
ssh "$S" "$br check --log-level-console=info" </dev/null | cut -c1-200
ssh "$S" "$br --type=incr backup --log-level-console=info" </dev/null | grep -E 'backup (start|stop)|new backup label|backup size|command end' | cut -c1-200
ssh "$S" "$br info" </dev/null | tail -6
for n in 1 2 3; do
  ssh "pg-$n" "echo \"pg-$n: \$(sudo -iu postgres psql -Atc \"select case when pg_is_in_recovery() then 'replica' else 'leader: archived ' || archived_count || ', failed ' || failed_count || ', last failed ' || coalesce(last_failed_time::text, '-') end from pg_stat_archiver\"), avc today: \$(sudo ausearch --input-logs -m avc -ts today 2>/dev/null | grep -c denied || true), logs: \$(sudo ls /var/log/pgbackrest | tr '\n' ' ')\"" </dev/null
done
