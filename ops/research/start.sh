#!/bin/sh
set -eu

# Docker provides this container-local stub on a user-defined bridge.
# Refuse startup if libc would contact another nameserver directly.
awk '/^[[:space:]]*nameserver[[:space:]]/ { all++; if ($2 == "127.0.0.11") expected++ }
     END { exit !(all == 1 && expected == 1) }' /etc/resolv.conf
test "$FIOS_READER_UID" -gt 0
test "$FIOS_READER_GID" -gt 0
/usr/sbin/nft -f /app/egress.nft
exec /usr/bin/setpriv --reuid "$FIOS_READER_UID" --regid "$FIOS_READER_GID" \
    --clear-groups --inh-caps -all --ambient-caps -all --bounding-set -all --no-new-privs \
    /usr/local/bin/python -I -B /app/reader.py
