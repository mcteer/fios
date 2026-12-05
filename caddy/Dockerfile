# Caddy with the Cloudflare DNS module compiled in.
#
# The stock caddy:2 image has no DNS provider modules, so ACME DNS-01
# challenges against Cloudflare cannot be configured with it. The official
# builder image already contains Go and xcaddy, so nothing has to be
# installed on the host.
#
# Build:  docker compose build caddy
FROM --platform=$BUILDPLATFORM caddy:2-builder AS builder

# Pinned so rebuilds are reproducible. Check with:
#   curl -s https://proxy.golang.org/github.com/caddy-dns/cloudflare/@latest
ARG CLOUDFLARE_DNS_VERSION=v0.2.4

RUN xcaddy build \
    --with github.com/caddy-dns/cloudflare@${CLOUDFLARE_DNS_VERSION} \
    --output /usr/bin/caddy

FROM caddy:2-alpine

COPY --from=builder /usr/bin/caddy /usr/bin/caddy

# Fails the build loudly if the module did not make it into the binary.
RUN caddy list-modules | grep -q '^dns.providers.cloudflare$'

# Match the stock caddy:2 image. Overriding CMD here with something like
# ["version"] silently turns the proxy into a container that prints its
# version and exits, which compose then restarts forever.
ENTRYPOINT ["caddy"]
CMD ["run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]