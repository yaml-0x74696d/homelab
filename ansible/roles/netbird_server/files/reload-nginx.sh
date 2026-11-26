#!/bin/sh
# certbot deploy hook: a renewed cert is only used after a reload
exec systemctl reload nginx
