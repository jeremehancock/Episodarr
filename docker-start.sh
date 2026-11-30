#!/bin/sh
# Container start-up: make the data folder belong to PUID:PGID (default 1000:1000), then run the
# given command as that user. Episodarr itself never runs as root.
set -e

PUID="${PUID:-1000}"
PGID="${PGID:-1000}"
DATA="${CACHE_DIR:-/data}"

case "$PUID$PGID" in
  *[!0-9]*)
    echo "Episodarr cannot start: PUID and PGID must be numbers (use the output of id -u and id -g)." >&2
    exit 1 ;;
esac
if [ "$PUID" = 0 ] || [ "$PGID" = 0 ]; then
  echo "Episodarr cannot start: PUID and PGID must not be 0 (root). Use the output of id -u and id -g." >&2
  exit 1
fi

if [ "$(id -u)" = 0 ]; then
  mkdir -p "$DATA"
  chown "$PUID:$PGID" "$DATA"
  # Files from an older install (or another user) become the owner's too.
  find "$DATA" -mindepth 1 \( ! -user "$PUID" -o ! -group "$PGID" \) -exec chown -h "$PUID:$PGID" {} +
  exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups env HOME=/tmp "$@"
fi
exec "$@"
