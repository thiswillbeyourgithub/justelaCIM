# Caddy with the caddy-ratelimit plugin, for justelaCIM's `web` service.
#
# The stock caddy:2-alpine has no rate-limit module, and /api/search needs a
# per-IP limit: every search costs the encoder that justelesRCP shares with its
# sibling sites real CPU, so a flood here slows them all. Caddy is rebuilt with
# the plugin by xcaddy, then the single binary is dropped onto the SAME alpine
# base the stock image uses, so the entrypoint, the wget healthcheck and the
# binary's NET_BIND_SERVICE file capability behave exactly as in the stock image.
#
# Same recipe as ../justelesRCP/docker/web.Dockerfile (whose header explains the
# IPv6 egress trap of building on the VPS): kept as a copy because a Dockerfile
# cannot import another repo's, so bump both together.
#
# Nothing is COPYed from the build context (the Caddyfile, the entrypoint and the
# site are bind mounts, see docker-compose.yml), so a deploy never needs a new
# image: only a Caddy or plugin bump does. Both are pinned so a rebuild is
# reproducible. deploy.sh therefore skips this build unless --rebuild-web is
# given, and on a first deploy tags justelesrcp-web as justelacim-web instead:
# keep the two pins equal to justelesRCP's so that shortcut stays exact.
ARG CADDY_VERSION=2.11.9

FROM caddy:${CADDY_VERSION}-builder-alpine AS builder
# A commit, not a tag: v0.1.0 is the plugin's only tag and `ipv6_prefix` (used by
# docker/Caddyfile) came after it.
RUN xcaddy build \
	--with github.com/mholt/caddy-ratelimit@5625512f24f6f59d6f64fb3aafe5eecff0b286db

FROM caddy:${CADDY_VERSION}-alpine
COPY --from=builder /usr/bin/caddy /usr/bin/caddy
