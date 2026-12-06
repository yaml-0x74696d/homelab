# managed by ansible (roles/login_banner)
# sourced from /etc/profile.d, no shebang
# shellcheck shell=sh
# interactive logins only, don't break scp/rsync/sftp
case $- in *i*) ;; *) return ;; esac
command -v fastfetch >/dev/null && fastfetch
