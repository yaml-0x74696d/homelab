# build: the work box next to ctl-1 (ADR 0061). git, pre-commit, ansible, tofu, nix and the k8s kit's
# image builds. reached from ctl-1 with ssh -A, so no key lives here. the admin's files (work clone, ssh
# names, syncthing folders, vault prompt) come from ansible: playbooks/deploy-build.yml
{ config, facts, lib, pkgs, ... }:
let
  lanPrefix = lib.last (lib.splitString "/" facts.lan_cidr);
  admin = facts.admin_user;
  proxy = "http://${facts.squid_ip}:${toString facts.squid_port}";
  # app_settings.yml has it as a jinja string, nix doesn't render jinja
  netbirdFqdn = "nb.${facts.domain}";
  # lab nets behind a pve node (private.yml), e.g. the k8s lab. empty = none
  extraRoutes = facts.build_extra_routes or [ ];
  registrySources = lib.unique (lib.concatMap (r: [ r.dest r.via ]) extraRoutes);
in
{
  imports = [
    ../base/time.nix
    ../base/logging.nix
    ../base/hardening.nix
    ../base/aide.nix
    ../base/fastfetch.nix
    ../base/metrics.nix
  ];

  boot.loader.grub = { enable = true; efiSupport = false; };   # disko provides the device (EF02 partition)
  boot.loader.timeout = 1;
  # serial0 is a socket (tofu): qm terminal 198. systemd puts a getty on ttyS0 by itself
  boot.kernelParams = [ "console=tty0" "console=ttyS0,115200" ];
  # repair shell when ssh is gone (ctl-1 dead, no key). pve root reaches grub anyway, ssh stays key-only
  services.getty.autologinUser = "root";
  boot.initrd.availableKernelModules = [ "virtio_pci" "virtio_scsi" "sd_mod" "sr_mod" "ahci" "xhci_pci" ];

  networking.hostName = "build";
  networking.useNetworkd = true;
  networking.useDHCP = false;

  systemd.network.networks."10-lan" = {
    matchConfig.Driver = "virtio_net";
    address = [ "${facts.build_ip}/${lanPrefix}" ];
    networkConfig = {
      Gateway = facts.gateway_ip;
      DNS = [ facts.dns_ip facts.gateway_ip ];
    };
    routes = map (r: { Destination = r.dest; Gateway = r.via; }) extraRoutes;
  };

  # tofu's netbird provider: the router doesn't loop the wan address back
  networking.hosts.${facts.netbird_ip} = [ netbirdFqdn ];

  # out through squid only (squid_clients.build). nix-daemon picks these up too
  networking.proxy = {
    default = proxy;
    noProxy = lib.concatStringsSep "," ([ "localhost" "127.0.0.1" facts.lan_cidr ".${facts.domain}" ] ++ map (r: r.dest) extraRoutes);
  };

  system.autoUpgrade = {
    dates = facts.build_upgrade_time;
    randomizedDelaySec = facts.build_upgrade_delay;
    rebootWindow = facts.build_reboot_window;
  };

  # ctl-1 forwards its agent (ssh -A), the base says no
  services.openssh.settings.AllowAgentForwarding = lib.mkForce true;

  # bash login shells skip the build role's ~/.bashrc
  programs.bash.loginShellInit = ''
    if [[ $- == *i* && $USER == ${lib.escapeShellArg admin} && -r "$HOME/.bashrc" ]]; then
      . "$HOME/.bashrc"
    fi
  '';

  users.users.${admin} = {
    # admin_ssh_pubkeys come from the base, ctl-1's key on top in case it isn't in there
    openssh.authorizedKeys.keys = lib.optional ((facts.ctl1_ssh_pubkey or "") != "") facts.ctl1_ssh_pubkey;
  };

  # root podman for bootc-image-builder, nothing else. podman as root is root in practice (ADR 0061)
  security.sudo.extraRules = [{
    users = [ admin ];
    commands = [{ command = "/run/current-system/sw/bin/podman"; options = [ "NOPASSWD" "SETENV" ]; }];
  }];
  security.sudo.extraConfig = ''
    Defaults:${admin} env_keep += "http_proxy https_proxy no_proxy HTTP_PROXY HTTPS_PROXY NO_PROXY"
  '';
  virtualisation.podman.enable = true;
  virtualisation.containers.enable = true;
  boot.kernelModules = [ "loop" ];

  # no quiet build without the sandbox
  nix.settings.sandbox-fallback = false;
  nix.settings.allowed-users = [ admin ];

  environment.systemPackages = with pkgs; [
    # controller tools (roles/ctl_tools' list on debian)
    git gh gnupg pinentry-tty ansible just pre-commit jq curl opentofu tmux
    netcat-openbsd   # the github ProxyCommand (nc -X connect)
    # the k8s kit
    skopeo buildah qemu_kvm kubectl kubernetes-helm rsync
    (python3.withPackages (ps: [ ps.pyyaml ]))   # ansible's python on this box + the kit's scripts/cfg.py
  ];

  # gpg-agent for the tofu passphrase only, no ssh support (the forwarded agent does that)
  programs.gnupg.agent = { enable = true; pinentryPackage = pkgs.pinentry-tty; enableSSHSupport = false; };

  # syncthing with ctl-1 only, folders + devices over the api (roles/ctl_tools)
  services.syncthing = {
    enable = true;
    user = admin;
    group = "users";
    dataDir = "/home/${admin}";
    configDir = "/home/${admin}/.local/state/syncthing";
    openDefaultPorts = false;
    overrideDevices = false;   # ansible owns devices and folders
    overrideFolders = false;
  };
  networking.firewall.extraInputRules = ''
    ip saddr ${facts.ctl1_ip} tcp dport ${toString facts.syncthing_port} accept
  '' + lib.concatMapStrings (s: ''
    ip saddr ${s} tcp dport ${toString facts.build_registry_port} accept
  '') registrySources;

  # plain-http registry for the k8s lab's bootc upgrades (kit: os.insecure_registries). lab nets only, they may
  # arrive snat'ed as their pve node, so the gateways too
  virtualisation.oci-containers = {
    backend = "podman";
    containers.registry = {
      image = facts.build_registry_image;
      ports = [ "${facts.build_ip}:${toString facts.build_registry_port}:5000" ];
      volumes = [ "/var/lib/registry:/var/lib/registry" ];
    };
  };
  systemd.services.podman-registry = {
    environment = config.networking.proxy.envVars;   # the first pull, through squid
    serviceConfig.StateDirectory = "registry";
  };

  # the forwarded agent's link moves every login, known_hosts learns every host the admin reaches
  homelab.aideExcludes = [ "/home/${admin}/\\.ssh/agent\\.sock$" "/home/${admin}/\\.ssh/known_hosts$" ];

  zramSwap.enable = true;   # oom cushion next to image builds, no disk swap

  # set to the release you first install; don't bump casually
  system.stateVersion = "26.11";
}
