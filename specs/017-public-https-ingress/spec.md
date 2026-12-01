# Spec 017 · Public HTTPS ingress and v1 release

**Status** — Planned for the public release phase, after Spec 016 qualifies authentication and authorization on private ingress.

An authorized user should be able to open `https://fios.mcteer.dev`, sign in, and stream a chat reply. The operator has configured Cloudflare dynamic DNS for that hostname.

## Ingress requirements

- Run Caddy as the HTTPS reverse proxy on fios-core. Route the public hostname to the authenticated fios application. Keep native controller bridges, Studio workers, model endpoints and Caddy’s administration endpoint private.
- Include the `dns.providers.cloudflare` module in the pinned Caddy build. Use ACME DNS-01 to issue and renew the hostname’s certificate. The existing DDNS updater manages the address record. Caddy manages the temporary certificate-challenge TXT records using a separate, runtime-injected token scoped to the authoritative zone with Zone Read and DNS Edit permissions. [Caddy DNS challenge](https://caddyserver.com/docs/automatic-https#dns-challenge) · [Cloudflare DNS module](https://github.com/caddy-dns/cloudflare)
- Decide at release planning whether Cloudflare should also proxy application traffic. The DNS-only option terminates browser TLS at Caddy. Enabling Cloudflare’s proxy adds Cloudflare as a processor of chat and upload traffic and requires an explicit privacy decision. If selected, use Full (strict) TLS to the origin. [Cloudflare origin TLS](https://developers.cloudflare.com/ssl/origin-configuration/ssl-modes/full-strict/)

## Release acceptance

Rehearse certificate issuance and renewal against an ACME staging service with ingress closed. Then verify the certificate hostname, challenge-record cleanup and continued DDNS operation. Before opening public traffic, disable bootstrap identity and verify anonymous denial, cross-user isolation, admin restrictions, credential revocation, backup restoration and rollback. Through the release proxy, verify sign-in, streamed replies and cancellation. Rehearse closing ingress while retaining local operator access.
