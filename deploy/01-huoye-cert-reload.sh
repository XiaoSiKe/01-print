#!/bin/sh
set -eu
if [ "${RENEWED_LINEAGE:-}" = /etc/letsencrypt/live/print.01aiedu.com ]; then
    /usr/sbin/nginx -t
    /bin/systemctl reload nginx
fi
