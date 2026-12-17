#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
# The deployed playground in one command: secrets, build, start, wait, open.
#
#   docker/playground/run.sh            build (if needed) and start; prints the URL
#   docker/playground/run.sh logs       follow the server log
#   docker/playground/run.sh down       stop (data is kept)
#   docker/playground/run.sh reset      stop and DELETE all playground data (asks first)
#
# Secrets live in $NW_SECRETS_DIR (default ~/.node-wire/secrets). Missing ones are created:
# master_key (random) and admin_password (random, printed once, or $NW_ADMIN_PASSWORD).
# Existing secrets are never replaced: a new master key would make every saved secret unreadable.
#
# Options (environment): NW_SECRETS_DIR, NW_ADMIN_PASSWORD, NW_ALLOWED_CONNECTORS,
# NW_REST_TRUSTED_PROXY_HOPS, NW_PLAYGROUND_NO_OPEN=1 (don't open a browser).

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="$HERE/compose.yaml"
URL="http://localhost:8000/playground/"
WAIT_SECONDS=600

export NW_SECRETS_DIR="${NW_SECRETS_DIR:-$HOME/.node-wire/secrets}"

say() { printf '\033[1m%s\033[0m\n' "$*"; }
fail() { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }

compose() { docker compose -f "$COMPOSE_FILE" "$@"; }

check_docker() {
  command -v docker >/dev/null 2>&1 || fail "Docker isn't installed. Install Docker Desktop (or Docker Engine) first."
  docker compose version >/dev/null 2>&1 || fail "Docker Compose v2 isn't available ('docker compose')."
  docker info >/dev/null 2>&1 || fail "Docker isn't running. Start Docker Desktop (or the docker service) and try again."
}

random_b64() {
  # $1 bytes of randomness, base64
  if command -v openssl >/dev/null 2>&1; then openssl rand -base64 "$1"; else head -c "$1" /dev/urandom | base64; fi
}

ensure_secrets() {
  local dir="$NW_SECRETS_DIR"
  if [[ ! -d "$dir" ]]; then
    mkdir -p "$dir"
    chmod 700 "$dir"
    say "Created $dir for the playground's secrets."
  fi

  if [[ ! -s "$dir/master_key" ]]; then
    random_b64 32 > "$dir/master_key"
    say "Created a new master key: $dir/master_key"
    echo "  Back it up somewhere safe. Without it, secrets saved in the playground can't be read."
  else
    local len
    len="$(tr -d '[:space:]' < "$dir/master_key" | wc -c | tr -d ' ')"
    [[ "$len" == 44 ]] || fail "$dir/master_key doesn't look like a key (expected 'openssl rand -base64 32' output). Fix or move it; it is never replaced automatically."
  fi

  if [[ ! -s "$dir/admin_password" ]]; then
    local pw="${NW_ADMIN_PASSWORD:-}"
    local generated=0
    if [[ -z "$pw" ]]; then
      pw="$(random_b64 24 | tr -d '/+=\n' | cut -c1-24)"
      generated=1
    fi
    (( ${#pw} >= 12 )) || fail "NW_ADMIN_PASSWORD must be at least 12 characters."
    printf '%s' "$pw" > "$dir/admin_password"
    if (( generated )); then
      say "Created the first admin's password: $dir/admin_password"
      echo "  Sign in as 'admin' with:  $pw"
    fi
  fi

  # Only the container's start-up (root) reads these; it then hides them from everything the
  # playground runs, builds included.
  chmod 600 "$dir/master_key" "$dir/admin_password"
}

wait_healthy() {
  local id status waited=0
  id="$(compose ps -q playground)"
  [[ -n "$id" ]] || fail "The container didn't start. See: $0 logs"
  printf 'Waiting for the playground to be ready'
  while (( waited < WAIT_SECONDS )); do
    status="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id" 2>/dev/null || echo gone)"
    case "$status" in
      healthy) echo; return 0 ;;
      unhealthy|exited|dead|gone)
        echo
        compose logs --tail 40 playground >&2 || true
        fail "The playground didn't start (status: $status). The log is above." ;;
    esac
    printf '.'
    sleep 3
    waited=$(( waited + 3 ))
  done
  echo
  fail "Still not ready after ${WAIT_SECONDS}s. See: $0 logs"
}

open_browser() {
  [[ -n "${NW_PLAYGROUND_NO_OPEN:-}" ]] && return 0
  if command -v open >/dev/null 2>&1; then open "$URL" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL" >/dev/null 2>&1 || true
  fi
}

# Build from the files git knows (tracked, plus new files that aren't ignored, so uncommitted
# edits are in): local leftovers such as build output or git-ignored connectors never reach the
# image. Outside a git checkout, fall back to the plain build (Dockerfile.dockerignore applies).
# Sorted, because Docker misreads a tar whose first entry is a Dockerfile as a Dockerfile; and
# COPYFILE_DISABLE stops macOS tar adding ._ metadata files (ignored by GNU tar).
build_image() {
  local root
  root="$(cd "$HERE/../.." && pwd)"
  if git -C "$root" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    (
      cd "$root"
      git ls-files -z --cached --others --exclude-standard \
        | while IFS= read -r -d '' f; do [[ -e "$f" ]] && printf '%s\0' "$f"; done \
        | sort -z \
        | COPYFILE_DISABLE=1 tar --null -T - -cf -
    ) | docker build -f docker/playground/Dockerfile -t node-wire-playground:latest -
  else
    compose build
  fi
}

up() {
  check_docker
  ensure_secrets
  say "Building and starting the playground (the first build takes a few minutes)…"
  build_image
  compose up -d
  wait_healthy
  say "The playground is running: $URL"
  echo "  Sign in as 'admin' (password in $NW_SECRETS_DIR/admin_password), then set up two-factor with an authenticator app."
  echo "  Logs: $0 logs    Stop: $0 down"
  open_browser
}

reset() {
  check_docker
  read -r -p "Delete ALL playground data (users, circuits, chats, saved secrets)? Type 'delete' to confirm: " answer
  [[ "$answer" == "delete" ]] || { echo "Cancelled."; exit 0; }
  compose down -v
  say "Data deleted. The secrets in $NW_SECRETS_DIR are kept; the next start creates the admin again."
}

case "${1:-up}" in
  up) up ;;
  logs) check_docker; compose logs -f playground ;;
  down) check_docker; compose down; say "Stopped. Data is kept; start again with: $0" ;;
  reset) reset ;;
  -h|--help|help) sed -n '4,17p' "$0" | sed 's/^# \{0,1\}//' ;;
  *) fail "Unknown command '$1'. Use: up, logs, down, reset." ;;
esac
