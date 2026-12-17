#!/usr/bin/env bash
# step 2 on ctl-0: three patroni vms from the alma 10 v2 template, ssh names, host keys, upgrade + reboot
# usage: bash vms.sh
set -euo pipefail

TEMPLATE=9003
MEM=1536
DISK=20G
GW=10.10.0.1
DNS=<router>

# vm id 184-186 = pg-1..3 = 10.10.0.14-16
for i in 1 2 3; do
  id=$((183 + i))
  ssh pve-3 "qm clone $TEMPLATE $id --name pg-$i && \
    qm set $id --cores 2 --memory $MEM --balloon $MEM --net0 virtio,bridge=k8s,firewall=0 \
      --ipconfig0 ip=10.10.0.1$((3 + i))/24,gw=$GW --nameserver $DNS && \
    qm disk resize $id scsi0 $DISK && qm start $id"
done
ssh pve-3 'qm list | grep pg-'

# ssh names on ctl-0, only added once
for i in 1 2 3; do
  grep -q "^Host pg-$i\$" ~/.ssh/config || printf '\nHost pg-%s\n  HostName 10.10.0.1%s\n  User tim\n' "$i" "$((3 + i))" >> ~/.ssh/config
done

# wait for cloud-init's sshd, then take the new host keys
for i in 1 2 3; do
  ip=10.10.0.1$((3 + i))
  ssh-keygen -R "$ip" >/dev/null 2>&1 || true
  for t in $(seq 1 30); do
    ssh -o StrictHostKeyChecking=accept-new -o ConnectTimeout=3 "pg-$i" true 2>/dev/null && break
    sleep 5
  done
  ssh "pg-$i" 'echo "$(hostname): $(cat /etc/redhat-release)"'
done

# upgrade + reboot one after another, the ssh drop on reboot is expected
for i in 1 2 3; do
  ssh "pg-$i" 'sudo dnf -y -q upgrade && sudo systemctl reboot' || true
done
echo "upgrades done, vms rebooting"
