# round 6 teardown on each node: k3s out, k3s-selinux back in, reboot. run as root
set -u
# the uninstaller also runs `dnf remove k3s-selinux`, so the policy comes back below
/usr/local/bin/k3s-uninstall.sh > /tmp/uninstall-r5.log 2>&1; echo "$(hostname) uninstall rc=$? selinux=$(rpm -q k3s-selinux)"
rm -rf /var/log/pods/* /var/log/containers/*
# same check as round 5: testing key, stop if the signature is off
rpm_url=https://github.com/k3s-io/k3s-selinux/releases/download/v1.7.testing.5/k3s-selinux-1.7-5.el10.noarch.rpm
curl -fsSLo /tmp/k3s-selinux.rpm "$rpm_url"
rpm --import https://rpm-testing.rancher.io/public.key
if ! rpm -K /tmp/k3s-selinux.rpm | grep -q "digests signatures OK"; then
  echo "$(hostname): k3s-selinux signature NOT OK, stopping"; exit 1
fi
dnf -y -q install /tmp/k3s-selinux.rpm && echo "$(hostname) $(rpm -q k3s-selinux) leftovers: $(ls /etc/rancher /var/lib/rancher /usr/local/bin/k3s 2>&1 | grep -vc 'No such')"
systemctl reboot
