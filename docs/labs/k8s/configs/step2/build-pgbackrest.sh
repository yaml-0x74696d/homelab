#!/usr/bin/env bash
# on pg-1 as tim: rebuild pgdg's pgbackrest srpm for x86-64-v2 (pgdg's el10 build needs v3)
# same version as the sandbox gets from pgdg apt, repo host and db hosts must match exactly
set -euo pipefail
V=2.60.1
BASE=https://download.postgresql.org/pub/repos/yum/srpms/common/redhat

sudo dnf -y -q install rpm-build dnf-plugins-core binutils
cd ~
srpm=$(ls pgbackrest-$V-*.src.rpm 2>/dev/null | head -1 || true)
if [ -z "$srpm" ]; then
  # pgdg rebuilds per el minor, the srpm can sit in the major or the minor dir
  for dir in rhel-10-x86_64 rhel-10.3-x86_64; do
    for rel in 1PGDG.rhel10.3 1PGDG.rhel10; do
      curl -fsSLO "$BASE/$dir/pgbackrest-$V-$rel.src.rpm" 2>/dev/null && { srpm=pgbackrest-$V-$rel.src.rpm; break 2; }
    done
  done
fi
[ -n "$srpm" ] || { echo "no srpm for $V found under $BASE"; exit 1; }
rpm -K "$srpm"
rm -rf ~/rpmbuild && rpm -i "$srpm" 2>/dev/null
spec=~/rpmbuild/SPECS/pgbackrest.spec
# pgdg spec vs alma names: the pg dev package and postgresql-libs are libpq(-devel) here, libpq5 is pgdg's libpq
sed -i -E 's/postgresql%\{pgmajorversion\}-devel/libpq-devel/g; s/\blibpq5-devel\b/libpq-devel/g; s/^(Requires:\s+)postgresql-libs\b/\1libpq/; s/^(Requires:.*)\blibpq5\b/\1libpq/' "$spec"
# on rhel the spec links pgdg's own libssh2 (/usr/pgdg-libssh2, an x86_64 = v3 build, baked in as rpath).
# turn those two rhel branches off, so it builds against epel's v2 libssh2 and requires it by soname
perl -0pi -e 's/%if 0%\{\?rhel\}\n(%global __requires_exclude[^\n]*\n)%endif/%if 0\n$1%endif/; s/%if 0%\{\?rhel\}\n(BuildRequires:\s+pgdg-srpm-macros[^\n]*?) pgdg-libssh2-devel\n(Requires:\s+pgdg-libssh2[^\n]*)\n%else\n(BuildRequires:\s+libssh2-devel)\n%endif/$1\n$3/' "$spec"
# %build passes pgdg's libssh2 dir as -L / rpath / pkg-config path via %{pgdg_libssh2instdir}.
# drop the rpath, point the rest at /usr (epel's libssh2), show the lines before and after
echo "== spec lines with pgdg_libssh2instdir:"; grep -n 'pgdg_libssh2instdir' "$spec" | cut -c1-200 || true
perl -pi -e 's/\s*-Wl,-rpath[,=]%\{pgdg_libssh2instdir\}\/lib64//g; s/%\{pgdg_libssh2instdir\}/\/usr/g' "$spec"
echo "== after:"; grep -nE 'rpath|/usr/lib64/pkgconfig|-L/usr/lib64' "$spec" | cut -c1-200 || true
# pgdg-srpm-macros only supplies %{pgmajorversion} here, defined on the rpmbuild line instead
sed -i -E 's/^(BuildRequires:\s+)pgdg-srpm-macros[^\n]*$/\1rpm-build/' "$spec"
sudo dnf -y -q remove pgdg-libssh2 pgdg-libssh2-devel pgdg-srpm-macros 2>/dev/null || true
grep -nE '^(Build)?Requires' "$spec"
echo "pgdg-libssh2 still named in the spec: $(grep -n 'pgdg-libssh2' "$spec" | tr '\n' ' ')"
sudo dnf -y -q builddep -D "pgmajorversion 18" "$spec"
rpmbuild -bb --nocheck -D "pgmajorversion 18" "$spec" > ~/rpmbuild.log 2>&1 || { tail -30 ~/rpmbuild.log; exit 1; }
rpm=$(ls ~/rpmbuild/RPMS/*/pgbackrest-$V-*.rpm | head -1)
echo "built: $rpm"
d=$(mktemp -d); (cd "$d" && rpm2cpio "$rpm" | cpio -id --quiet ./usr/bin/pgbackrest && readelf -n usr/bin/pgbackrest | grep -i "isa needed"; readelf -d usr/bin/pgbackrest | grep -iE "rpath|runpath|libssh2" || true); rm -rf "$d"
