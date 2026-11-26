# Decisions

Format: status, context, decision, consequences.

## Rules

- An ADR is for a real trade-off: a reasonable engineer could have chosen differently, or it is costly to undo
- Where an app runs and small ops details go into the docs (`apps.md` and the like), not into an ADR
- An accepted ADR is a frozen record. It isn't rewritten to refresh wording
- A changed decision gets a new ADR that supersedes the old one, the old one gets `Status: Superseded by` plus a link to the new one
- The docs carry the current state, the ADRs carry why it was chosen

- [1. OpenTofu and cloud-init for VMs](0001-tofu-and-cloud-init-for-vms.md)
- [2. One generic role for all apps](0002-generic-docker-app-role.md) (superseded by 21)
- [3. NetBird instead of port forwards](0003-netbird-instead-of-port-forwards.md)
- [4. mergerfs instead of ZFS](0004-mergerfs-instead-of-zfs.md) (superseded by 43)
- [5. prevent_destroy on stateful VMs](0005-prevent-destroy-on-stateful-vms.md)
- [6. `:latest` images, notify-only updates](0006-latest-images-notify-only.md) (superseded by 21)
- [7. group_vars as the single source of truth](0007-group-vars-single-source-of-truth.md)
- [8. NixOS for the NetBird VM only](0008-nixos-for-the-dmz-box.md) (superseded by 35)
- [9. AIDE with manual accept](0009-aide-with-manual-accept.md)
- [10. LAN DNS behind a service IP](0010-lan-dns-on-a-service-ip.md)
- [11. Proxmox as the hypervisor](0011-proxmox-as-hypervisor.md)
- [12. No Kubernetes](0012-no-kubernetes.md) (superseded by 33)
- [13. PBS file-level backups, VMs are cattle](0013-pbs-file-level-backups.md)
- [14. Authentik as the identity provider](0014-authentik-as-idp.md)
- [15. TLS only via DNS-01, no port 80 from the WAN](0015-tls-via-dns-01.md) (superseded by 34)
- [16. ansible-vault for secrets](0016-ansible-vault-for-secrets.md)
- [17. SMB from the storage LXC to the pod VMs](0017-smb-shares-to-docker-vms.md)
- [18. Filter published container ports in DOCKER-USER](0018-docker-user-port-filtering.md) (superseded by 26)
- [19. ntfy.sh as the single alert channel](0019-ntfy-single-alert-channel.md)
- [20. Same checks locally and in CI](0020-same-checks-locally-and-in-ci.md)
- [21. Podman quadlets instead of Docker](0021-podman-quadlets.md)
- [22. Central logging with rsyslog over RELP](0022-central-logging-relp.md) (superseded by 43)
- [23. chrony with NTS for time sync](0023-chrony-with-nts.md)
- [24. OS updates through one Ansible run](0024-ansible-run-os-updates.md)
- [25. Debian 13 for the guests until the CPUs have x86-64-v3](0025-debian-guests-until-x86-64-v3.md) (superseded by 45)
- [26. ufw as the guest firewall, also for Podman](0026-ufw-as-guest-firewall.md)
- [27. Gatus for uptime checks, generated from the apps map](0027-gatus-generated-from-apps-map.md)
- [28. IoT gateway LXC: MQTT hub, firmware pulled from the gateway, one shared user without TLS](0028-iot-gateway-lxc.md)
- [29. The IoT WiFi card moves into the gateway LXC](0029-wifi-card-in-the-gateway.md)
- [30. Home Assistant as a HAOS VM on pve-3](0030-haos-vm-on-pve-3.md)
- [31. Semaphore on a single-board computer as the always-on runner](0031-semaphore-on-a-single-board-computer.md)
- [32. Edge VM: Traefik and AdGuard Home on NixOS, routes from the apps map](0032-edge-vm-traefik-adguard-on-nixos.md)
- [33. No Kubernetes](0033-no-kubernetes.md)
- [34. TLS only via DNS-01, no port 80 from the WAN](0034-tls-via-dns-01.md)
- [35. NixOS for the NetBird VM and edge](0035-nixos-for-netbird-and-edge.md) (superseded by 48)
- [36. AI assistant in a sandbox without access to the lab](0036-ai-assistant-in-a-sandbox.md)
- [37. Actual Budget on pod-2, login only through Authentik](0037-actual-budget-on-pod-2.md)
- [38. Linkding, Memos and Excalidraw on pod-3](0038-linkding-memos-excalidraw-on-pod-3.md)
- [39. Syncthing between ctl-0 and ctl-1](0039-syncthing-between-ctl-0-and-ctl-1.md)
- [40. What a VPN peer may reach is NetBird policy, in code](0040-netbird-policy-as-code.md)
- [41. Grafana dashboards as code, provisioned by Ansible](0041-grafana-dashboards-as-code.md)
- [42. AIDE accepts package upgrades by itself, after checking them](0042-aide-auto-accept-after-package-upgrades.md)
- [43. Central logging with rsyslog over RELP, and Loki for searching it](0043-central-logging-and-loki.md)
- [43. Pool on one disk, PBS on the pool disk](0043-pool-on-one-disk-pbs-on-the-pool-disk.md)
- [44. Second backup copy on a mirrored USB bay](0044-second-backup-copy-on-a-mirrored-usb-bay.md)
- [45. Full-disk encryption with TPM2 and Secure Boot](0045-full-disk-encryption-with-tpm2-and-secure-boot.md)
- [46. pod-3 on Rocky Linux 10, the other guests stay Debian](0046-pod-3-on-rocky-linux-10.md)
- [47. SearXNG egress through Mullvad](0047-searxng-egress-through-mullvad.md)
- [48. Squid egress proxy for guests whose egress can be enforced from outside](0048-squid-egress-proxy.md)
- [49. NixOS for edge](0049-nixos-for-edge.md)
- [50. NetBird VM on Rocky Linux 9](0050-netbird-vm-on-rocky-linux-9.md)
- [51. CrowdSec on the NetBird VM](0051-crowdsec-on-the-netbird-vm.md)
