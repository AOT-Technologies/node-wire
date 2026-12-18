#!/bin/sh
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
# Start the deployed playground so that nothing it runs later can read its keys.
#
# Started as root (compose.yaml and kubernetes.yaml do this), it copies the two mounted secrets
# into a private folder owned by the app user, then drops to that user for good: no capabilities,
# no way back (no_new_privs). The server reads the copies once and deletes them, and marks itself
# non-dumpable, so builds (which run the generator and the tests it writes, as the same user)
# find no key on disk and can't read it from the server's memory. The mounted originals must be
# mode 600 so only root can read them.
#
# Started as a non-root user (the image's default USER), it runs the server directly on the
# mounted files: it works, but without that isolation.

set -eu

APP_USER=app
KEYS=/run/nw-keys
MASTER_SRC="${NW_PLAYGROUND_MASTER_KEY_FILE:-/run/secrets/nw_playground_master_key}"
ADMIN_SRC="${NW_PLAYGROUND_ADMIN_PASSWORD_FILE:-/run/secrets/nw_playground_admin_password}"

# The connectors to offer: NW_ALLOWED_CONNECTORS when set to something, else the image's list.
# (An empty value would allow none, and compose passes an unset variable through as empty.)
if [ -z "${NW_ALLOWED_CONNECTORS:-}" ]; then
  export NW_ALLOWED_CONNECTORS="${NW_PLAYGROUND_DEFAULT_CONNECTORS:-}"
fi

if [ "$(id -u)" != 0 ]; then
  echo "nw-playground: started as $(id -un); builds can read the mounted secrets (start as root for isolation)" >&2
  exec "$@"
fi

mkdir -p "$KEYS"
# A restarted container can find the folder from its last start, already given to the app user
# (a Kubernetes emptyDir outlives container restarts), maybe with copies a crashed server never
# read. Take it back first: root has CAP_CHOWN but no CAP_FOWNER, so it can only chmod what it
# owns. Without this, every restart fails here and the pod crash-loops until it is recreated.
chown 0:0 "$KEYS"
chmod 700 "$KEYS"  # before giving it away, for the same reason
rm -f "$KEYS/master_key" "$KEYS/admin_password"
chown "$APP_USER:$APP_USER" "$KEYS"

# Copy, then mode, then owner: once chowned, root (without CAP_FOWNER) can no longer chmod it.
private_copy() {
  cp "$1" "$2"
  chmod 400 "$2"
  chown "$APP_USER:$APP_USER" "$2"
}

umask 077
if [ -f "$MASTER_SRC" ]; then
  private_copy "$MASTER_SRC" "$KEYS/master_key"
  export NW_PLAYGROUND_MASTER_KEY_FILE="$KEYS/master_key"
fi
if [ -f "$ADMIN_SRC" ]; then
  private_copy "$ADMIN_SRC" "$KEYS/admin_password"
  export NW_PLAYGROUND_ADMIN_PASSWORD_FILE="$KEYS/admin_password"
fi
export NW_PLAYGROUND_CONSUME_SECRET_FILES=1

# A copy of a world-readable original would protect nothing: say so loudly.
for f in "$MASTER_SRC" "$ADMIN_SRC"; do
  if [ -f "$f" ] && [ -n "$(find -L "$f" -perm -o=r 2>/dev/null)" ]; then
    echo "nw-playground: WARNING $f is readable by every user; make it mode 600 on the host" >&2
  fi
done

exec setpriv --reuid="$APP_USER" --regid="$APP_USER" --init-groups \
  --no-new-privs --inh-caps=-all --bounding-set=-all -- "$@"
