#!/bin/zsh

set -euo pipefail
# SELF: inside a function zsh sets $0 to the function name, so keep the script path.
SELF="${0:A}"
cd "${SELF:h}"

# Deploy justelaCIM to the VPS, without going through GitHub.
#
# How the site is served (docker/docker-compose.yml): two hardened containers in
# ~/docker/justelacim on the VPS. `justelacim` (Caddy) serves the static tree
# dist/www on 127.0.0.1:8654 and proxies /api/search to `justelacim-search`
# (server/search.py), which holds dist/index and embeds each query through
# justelesRCP's encoder on the shared `justeles-embed` docker network. TLS and the
# public name cim.olicorne.org are the host reverse proxy's job.
#
# What is shipped, mirrored on the VPS under ~/docker/justelacim/:
#   docker/      compose file, Caddyfile, entrypoint, Dockerfiles (not docker/.env:
#                the VPS keeps its own, created from env.example on first deploy)
#   server/      the search service, bind-mounted into its container
#   dist/www/    the site, rebuilt here first (scripts/build_site.py, about 1 min)
#   dist/index/  the search index (scripts/build_index.py, NOT rebuilt here: it
#                needs the vectors baked on the GPU)
#
# Required in the environment (never written in the repo):
#   VPS_USERNAME  ssh user on the VPS
#   VPS_IP        VPS host or IP
#   VPS_PORT      ssh port
# Optional:
#   SITE_URL            public URL checked at the end (default https://cim.olicorne.org)
#   DEPLOY_ALLOW_DIRTY  1 to deploy despite Syncthing conflict files
#
# Flags:
#   --no-build     ship dist/www as it is instead of rebuilding it
#   --rebuild-web  also rebuild the `web` (Caddy) image with xcaddy; only needed
#                  after a Caddy or caddy-ratelimit bump in docker/web.Dockerfile
#   -h, --help     this help
#
# Written by Claude Code (Opus 5.5).

REMOTE_DIR="docker/justelacim"
WEB=justelacim
SEARCH=justelacim-search
PORT=8654

usage() {
  sed -n '/^# Deploy justelaCIM/,/^# Written by/p' "$SELF" | sed 's/^# \{0,1\}//'
}

build=1
rebuild_web=0
for arg in "$@"; do
  case "$arg" in
    --no-build) build=0 ;;
    --rebuild-web) rebuild_web=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "deploy.sh: unexpected argument: $arg" >&2; usage >&2; exit 2 ;;
  esac
done

: "${VPS_USERNAME:?set VPS_USERNAME (see --help)}"
: "${VPS_IP:?set VPS_IP (see --help)}"
: "${VPS_PORT:?set VPS_PORT (see --help)}"
SITE_URL="${SITE_URL:-https://cim.olicorne.org}"

# Syncthing conflict copies (`foo.sync-conflict-20261214-...`) mean the tree is
# mid-sync: refuse outright, since shipping one serves a stray or half-synced
# file. find rather than git, because a copy inside ignored dist/ is shipped too.
sync_conflicts="$(find . -path ./.git -prune -o -path ./data -prune -o -name '*.sync-conflict-*' -print)"
if [[ -n "$sync_conflicts" && "${DEPLOY_ALLOW_DIRTY:-0}" != 1 ]]; then
  echo "deploy: ABORT, Syncthing conflict files present (the tree is likely mid-sync):" >&2
  echo "$sync_conflicts" | sed 's/^/  /' >&2
  echo "deploy: resolve them, or re-run with DEPLOY_ALLOW_DIRTY=1 to override." >&2
  exit 1
fi

# A dirty tree means the site about to go live is in no commit. Refused, not
# asked: the fix (commit) is one command, and a deploy is never urgent enough
# to ship something unrecorded. Ignored files (dist/, docker/.env) do not show.
dirty="$(git status --porcelain)"
if [[ -n "$dirty" ]]; then
  echo "deploy: ABORT, the git tree is not clean:" >&2
  echo "$dirty" | sed 's/^/  /' >&2
  echo "deploy: commit or stash these first." >&2
  exit 1
fi

if (( build )); then
  echo "deploy: rebuilding dist/www (scripts/build_site.py)"
  uv run scripts/build_site.py
fi
for need in dist/www/index.html dist/www/llms.txt dist/index; do
  [[ -e "$need" ]] || { echo "deploy: ABORT, $need is missing; build the site and the index first." >&2; exit 1; }
done
# The version the visitor will see must be the committed one: a dist/www built
# before the last bump would announce the old version (and skip "What's new").
local_version="$(grep -o '__APP_VERSION__ = "[^"]*"' web/version.js)"
built_version="$(grep -o '__APP_VERSION__ = "[^"]*"' dist/www/version.js)"
if [[ "$local_version" != "$built_version" ]]; then
  echo "deploy: ABORT, dist/www has $built_version but web/version.js has $local_version; rebuild." >&2
  exit 1
fi

# SSH connection multiplexing: the first call opens a master connection that
# every later ssh/rsync reuses, so the key passphrase is asked once per deploy.
SSH_CTRL_DIR="$(mktemp -d -t deploy-ssh.XXXXXX)"
SSH_CTRL_SOCK="$SSH_CTRL_DIR/ctl"
SSH_OPTS=(-o "ControlMaster=auto" -o "ControlPath=$SSH_CTRL_SOCK" -o "ControlPersist=yes")
cleanup_ssh() {
  ssh -o "ControlPath=$SSH_CTRL_SOCK" -O exit _ 2>/dev/null || true
  rm -rf "$SSH_CTRL_DIR"
}
trap cleanup_ssh EXIT

# Open the master explicitly, and offer to retry instead of crashing: a passphrase
# prompt left waiting past the server's LoginGraceTime ends in "Connection
# closed". ssh exits 255 only on connection or auth errors; anything else aborts.
open_ssh_master() {
  local rc reply
  while true; do
    rc=0
    ssh "${SSH_OPTS[@]}" -p "$VPS_PORT" "$VPS_USERNAME@$VPS_IP" true || rc=$?
    if (( rc == 0 )); then
      return 0
    elif (( rc != 255 )); then
      echo "deploy: ssh failed (exit $rc), aborting." >&2
      exit 1
    fi
    read -r "reply?SSH connection failed (timed-out passphrase prompt?). Retry? [Y/n] " || reply=n
    if [[ "$reply" == [nN] ]]; then
      echo "deploy: aborted." >&2
      exit 1
    fi
  done
}
remote() {
  ssh "${SSH_OPTS[@]}" -p "$VPS_PORT" "$VPS_USERNAME@$VPS_IP" "$@"
}
open_ssh_master

# --checksum: mtimes are rewritten by every build, so size+mtime would resend all
# 100k pages each time. --delay-updates parks the changed files and renames them
# all at the end, and --delete-after removes old ones only then, so a visitor never
# gets a new page with an old script mid-deploy. dist/www is bind-mounted live.
# The extra args come before the default excludes: rsync keeps the first rule that
# matches, so a caller can --include a dotfile.
sync() { # local dir, remote dir (relative to REMOTE_DIR), extra rsync args...
  local src=$1 dst=$2
  shift 2
  echo "\ndeploy: syncing $src -> ~/${REMOTE_DIR}/$dst"
  rsync -rz --checksum --delete-after --delay-updates "$@" --exclude '.*' --exclude '__pycache__' \
    -e "ssh ${SSH_OPTS[*]} -p ${VPS_PORT}" \
    --rsync-path="mkdir -p ${REMOTE_DIR}/$dst && rsync" \
    "$src/" "${VPS_USERNAME}@${VPS_IP}:${REMOTE_DIR}/$dst/"
}
# docker/.env is the VPS's own (analytics ids, ports): never sent, never deleted.
# docker/.dockerignore is sent: it keeps that .env out of the image build context
# and lets requirements-search.txt in.
sync docker docker --exclude '.env' --include '.dockerignore'
sync server server
sync dist/index dist/index
sync dist/www dist/www

echo "\ndeploy: building the images and (re)starting the containers"
# First deploy: docker/.env from the template (every key has a sane default,
# analytics included: the template names the shared umami instance). The shared
# network is normally created by justelesRCP's deploy.sh; creating it here when
# missing is harmless and lets this site deploy first (search then answers 503
# until the encoder exists).
#
# Only `search` is rebuilt on every deploy. The `web` image is just Caddy plus the
# caddy-ratelimit plugin (everything it serves is a bind mount), and building it
# means xcaddy downloading a few hundred Go modules on the VPS, which is slow
# (about 8 min) and fragile: a first deploy died on a transient
#   reading https://sum.golang.org/tile/...: stream error: ...; INTERNAL_ERROR
# So, like justelesRCP's deploy.sh, `web` is rebuilt only with --rebuild-web.
# When its image is missing (first deploy), it is seeded from justelesrcp-web,
# which docker/web.Dockerfile documents as the same recipe (same Caddy release,
# same plugin commit), and built only if that image is missing too. `up
# --no-build` then guarantees compose never starts an xcaddy build on its own.
if (( rebuild_web )); then
  web_image="sudo docker compose build --pull web"
else
  web_image="if sudo docker image inspect justelacim-web >/dev/null 2>&1; then :; \
    elif sudo docker image inspect justelesrcp-web >/dev/null 2>&1; then \
      echo 'deploy: seeding the web image from justelesrcp-web (same Caddy and plugin)' && \
      sudo docker tag justelesrcp-web justelacim-web; \
    else sudo docker compose build --pull web; fi"
fi
remote "cd ~/${REMOTE_DIR}/docker && \
  { [ -f .env ] || { cp env.example .env && echo 'deploy: created docker/.env from env.example; check APP_UID and APP_GID match the VPS user.'; }; } && \
  { sudo docker network inspect justeles-embed >/dev/null 2>&1 || sudo docker network create justeles-embed; } && \
  { ${web_image}; } && \
  sudo docker compose build --pull search && \
  sudo docker compose up -d --force-recreate --no-build"

# The search container loads a 375 MB index before it answers (start_period 60s
# in the compose healthcheck), so wait for both to report healthy, up to 2 min.
echo "\ndeploy: waiting for both containers to be healthy"
healthy=0
for attempt in {1..24}; do
  states="$(remote "sudo docker inspect -f '{{.Name}} {{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' $WEB $SEARCH" || true)"
  if [[ "$(echo "$states" | grep -c ' running healthy$')" == 2 ]]; then
    healthy=1
    break
  fi
  if echo "$states" | grep -q -E ' (restarting|exited|dead)'; then
    break
  fi
  sleep 5
done
echo "$states" | sed 's/^/  /'
if (( ! healthy )); then
  echo "deploy: ERROR, not healthy. Recent logs:" >&2
  remote "sudo docker logs --tail 40 $WEB 2>&1; echo ---; sudo docker logs --tail 40 $SEARCH 2>&1" >&2
  exit 1
fi

# Healthy containers do not prove the public URL serves this tree (a stale proxy
# cache, a wrong mount, the wrong host). Compare a few files as served with the
# local ones, with a browser User-Agent because the Caddyfile hands Markdown to
# curl. Then one search by code (no encoder) and one by words (through it).
# Warnings, not failures: the deploy itself is done.
echo "\ndeploy: checking that ${SITE_URL} serves the local files"
served_hash() {
  curl -sf --compressed --max-time 30 -A 'Mozilla/5.0 (justelaCIM deploy.sh check)' \
    "$SITE_URL/$1" | sha256sum | cut -d' ' -f1 || true
}
live_ok=0
for attempt in 1 2 3 4 5; do
  bad=()
  for f in index.html version.js site.js cim10/F32.1.html cim11/6A70.1.html; do
    [[ "$(served_hash "${f%.html}")" == "$(sha256sum "dist/www/$f" | cut -d' ' -f1)" ]] || bad+=("$f")
  done
  (( ${#bad} == 0 )) && { live_ok=1; break; }
  echo "  attempt $attempt: the served copy differs for ${bad[*]}, retrying in 5s"
  sleep 5
done
(( live_ok )) && echo "OK: ${SITE_URL} serves the local files" \
  || echo "WARN: ${SITE_URL} does not serve the local dist/www (${bad[*]}); check the reverse proxy."
search_check() { # label, query string
  local code
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 30 -A 'Mozilla/5.0' "$SITE_URL/api/search?$2")"
  [[ "$code" == 200 ]] && echo "OK: search $1" || echo "WARN: search $1 answered $code"
}
search_check "by code" "q=F32.1&v=cim10"
search_check "by words (encoder)" "q=anxiete&v=cim11"

echo "\ndeploy: done. Served on 127.0.0.1:${PORT} on the VPS, behind the reverse proxy."
