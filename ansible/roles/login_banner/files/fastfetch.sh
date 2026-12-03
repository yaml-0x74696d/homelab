# managed by ansible (roles/login_banner)
# interactive logins only, don't break scp/rsync/sftp
case $- in *i*) ;; *) return ;; esac
command -v fastfetch >/dev/null && fastfetch
