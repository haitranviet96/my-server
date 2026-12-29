FROM caddy:builder AS builder

RUN --mount=type=cache,target=/go/pkg,sharing=locked \
    xcaddy build \
    --with github.com/caddy-dns/cloudflare \
    --with github.com/mholt/caddy-dynamicdns

FROM caddy:latest

COPY --from=builder /usr/bin/caddy /usr/bin/caddy
# A runner's checkout and temporary directory disappear after deployment.
COPY Caddyfile /etc/caddy/Caddyfile
