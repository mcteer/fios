# fios

LiteLLM proxy behind a Cloudflare-DNS-enabled Caddy, running as one Compose
project on OrbStack's Docker engine.

| Service | Image | Reachable from |
| --- | --- | --- |
| `caddy` | built from `./caddy` (Caddy 2.11.9 + `dns.providers.cloudflare`) | LAN, on **9443** |
| `litellm` | `ghcr.io/berriai/litellm:main-stable` | internal only, `litellm:4000` |
| `postgres` | `postgres:16-alpine` | internal only, `postgres:5432` |

Caddy is the only published service. LiteLLM, LibreChat, MongoDB, and Postgres
live on the private `fios` network and are reached by service name, so nothing
but the proxy is exposed.

## Why Caddy is built rather than pulled

The stock `caddy:2` image ships no DNS provider modules, so ACME DNS-01
challenges against Cloudflare cannot be configured with it at all.
`caddy/Dockerfile` uses the official `caddy:2-builder` image — which already
contains Go and xcaddy — to compile `github.com/caddy-dns/cloudflare` in.
Nothing is installed on the macOS host. The build fails loudly if the module
does not end up in the binary:

```dockerfile
RUN caddy list-modules | grep -q '^dns.providers.cloudflare$'
```

The module version is pinned (`CLOUDFLARE_DNS_VERSION`, currently v0.2.4).
Check for a newer one with:

```sh
curl -s https://proxy.golang.org/github.com/caddy-dns/cloudflare/@latest
```

## Setup

```sh
cp .env.example .env
# fill in LITELLM_MASTER_KEY and POSTGRES_PASSWORD, e.g.
#   openssl rand -hex 32   /   openssl rand -hex 24
chmod 600 .env

docker compose up -d --build
docker compose ps
```

`.env` is gitignored. `LITELLM_MASTER_KEY` is required — compose fails with
`set LITELLM_MASTER_KEY in .env` rather than starting an unauthenticated proxy.

## Reaching it from the LAN

OrbStack forwards published ports to `*` on macOS by default, so no extra
configuration is needed for LAN access. Verified on this host:

```sh
curl -s -o /dev/null -w '%{http_code}\n' http://192.168.4.10:9443/health/liveness
```

If a client on another machine cannot connect, check the macOS application
firewall first — it blocks incoming connections per-app and will prompt for
Docker or OrbStack on first use.

## Verifying

```sh
# Proxy is up (no auth needed on the health endpoints):
curl -s http://127.0.0.1:9443/health/liveness

# Auth is enforced — expect 401 without a key:
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:9443/v1/models

# Real completion through Caddy -> LiteLLM -> MLX-Serve:
curl -s http://127.0.0.1:9443/v1/chat/completions \
  -H "Authorization: Bearer $(grep LITELLM_MASTER_KEY .env | cut -d= -f2)" \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen4-35b-a3b","messages":[{"role":"user","content":"ping"}]}'
```

The last one is the check that matters: it exercises Caddy → LiteLLM →
MLX-Serve in one request.

Verified on this host on 2026-12-05:

| Check | Result |
| --- | --- |
| `127.0.0.1:9443/health/liveness` | HTTP 200 |
| `192.168.4.10:9443/health/liveness` (LAN address) | HTTP 200 |
| `/v1/models` without a key | HTTP 401 |
| `/v1/models` with the master key | HTTP 200 |
| Non-streaming completion | HTTP 200, `"pong"` in 0.36 s |
| Streaming completion over the LAN address | 32 SSE chunks, terminated by `data: [DONE]` |

The model ids in `litellm/config.yaml` contain both `/` and `@`
(`ddalcu/Qwen4-35B-A3B-MLX-Serve-8bit@fios-edge-a`). LiteLLM strips the
leading `openai/` provider prefix and passes the remainder through to the
OpenAI-compatible endpoint, and that was confirmed against a live request —
`host.docker.internal` also resolves correctly from inside the container.

## Backend topology

Backends are the two Mac Studios, reached **directly over the LAN**. Every
model is declared twice in `litellm/config.yaml` — once per Studio — under the
same `model_name`, which makes LiteLLM treat them as one model group and route
between them.

| Studio | Address | Role |
| --- | --- | --- |
| `fios-edge-a` | 192.168.4.11:11234 | M3 Ultra, 256 GB |
| `fios-edge-b` | 192.168.4.12:11234 | M3 Ultra, 256 GB |

Both Studios and `fios-core` run a local [`launchd` watchdog](docs/mlx-watchdog.md) for MLX-Serve. Each healthy 60-second check also refreshes the local MLX-Serve model catalog so new downloads can be advertised without a restart. The core host’s MLX-Serve listener remains loopback-only. The runbook records the deployed probe, restart policy, login requirements, and maintenance commands.

Both have static addresses. mDNS (`.local`) does **not** resolve from inside
the container — OrbStack's containers get no multicast DNS — so the IPs are
hardcoded rather than using hostnames.

### Why direct, and not through this host's MLX-Serve

This host also runs MLX-Serve and can proxy the Studios' models as
`<model>@fios-edge-a`. That route was measured and rejected:

| Route | Median wall time | Median prompt | Median generate |
| --- | ---: | ---: | ---: |
| direct to edge-a | 0.145 s | 11.4 ms | 105.3 ms |
| via this host's proxy | 0.150 s | 11.6 ms | 105.3 ms |

The extra hop costs nothing measurable, so performance is not the argument.
Direct wins on three other counts:

1. **Load balancing.** Two deployments per model group means LiteLLM can
   spread load and cool a sick Studio out of rotation. Through the local proxy
   LiteLLM sees one endpoint and MLX-Serve's own routing is opaque.
2. **No shared point of failure.** Restarting this host's MLX-Serve — which
   happened twice while building this — currently kills every LiteLLM request.
   Direct removes that coupling.
3. **Clean model ids.** `ddalcu/Qwen4-35B-A3B-MLX-Serve-8bit` rather than the
   `@fios-edge-a` suffixed form.

Verified working: 8 consecutive requests through LiteLLM all returned 200, and
edge-b went from no resident model to `Qwen4-35B-A3B-MLX-Serve-8bit` loaded,
which confirms traffic actually reached it rather than all landing on edge-a.

### Models

The chat model groups each have two Studio deployments. Native media models are
served directly by MLX-Serve through the Caddy routes and are not shown in the
LiteLLM chat Model Hub.

#### Native media models

Clients must include the matching `model` ID in each native media request:

| Capability | Model ID |
|---|---|
| Images | `Runpod/FLUX.2-klein-4B-mflux-4bit` |
| Video | `dgrauet/ltx-2.3-mlx-q4` |
| Voice/music | `mlx-community/Qwen3-TTS-12Hz-0.68-Base-8bit` |

The media routes load-balance across both Studios and never use the mini.

| `model_name` | Upstream id | Context |
| --- | --- | ---: |
| `aria` | `ddalcu/Qwen3.6-35B-A3B-MLX-Serve-4bit` | 262144 |
| `aria xhigh` | `ddalcu/DeepSeek-V4.1-Flash-1017-MLX-Serve-iQ-MLX-3.0bpw` | 1048576 |
| `qwen3.6-35b-a3b` | `ddalcu/Qwen3.6-35B-A3B-MLX-Serve-4bit` | 262144 |
| `qwen4-35b-a3b` | `ddalcu/Qwen4-35B-A3B-MLX-Serve-8bit` | 1048576 |
| `glm-5.3-flash` | `ddalcu/GLM-5.3-Flash-MLX-Serve-iQ-MLX-5.1bpw` | 1048576 |
| `deepseek-v4.1-flash` | `ddalcu/DeepSeek-V4.1-Flash-1017-MLX-Serve-iQ-MLX-3.0bpw` | 1048576 |
| `qwen3.8-flash-next-iq` | `ddalcu/Qwen3.8-Flash-Next-MLX-Serve-iQ-MLX-4.7bpw` | 262144 |
| `inkling-2-mini` | `ddalcu/Inkling-2-Mini-MLX-8bit` | 1048576 |
| `inkling-small-2bit` | `mlx-community/Inkling-Small-mlx-2bit` | 1048576 |

`inkling-small-2bit` is text-only; the Studios report no `vision` capability
for it. The others are vision-capable.

Context windows above are what the Studios advertise. Most report 1048576, but
that is the model's nominal maximum (`ctx_source: model_max`), not a measured
serving context — see the context-window probe in `~/Projects/dev-harness`.

### Auth is not currently enforced

Neither Studio requires a key today: `/v1/models` returns 200 with no
credentials. `MLX_EDGE_A_API_KEY` / `MLX_EDGE_B_API_KEY` are sent on every
request and simply ignored until auth is switched on with `--api-key` or the
`apiKey` preference. Until then, anything on the LAN can use both Studios.

### Known issue: edge-b's /v1/models is malformed

`http://192.168.4.12:11234/v1/models` returns 7786 bytes of JSON that does not
parse — consistently, not intermittently. A Python `json.JSONDecodeError` at
char 1185, where the serializer emits one closing brace too many before a
comma:

```
..."max_position_embeddings":1048576}},"window":1048576}}}},{"id":"ddalcu/...
```

**Chat completions on edge-b are unaffected** and verified working. This only
breaks the model-listing endpoint, so anything that enumerates models from
edge-b directly will fail, while LiteLLM — which takes its model list from
`config.yaml` — is unaffected. Worth reporting upstream.

### Media models are not routed here

FLUX.2-klein (image), LTX-Video 2.3 Q4 (video) and Qwen3-TTS (voice/music) are
not advertised by either Studio, so none is configured. When they appear, note
that LiteLLM's coverage is partial. It has routes for `/v1/images/generations`,
`/v1/images/edits`, `/v1/audio/speech` and `/v1/audio/transcriptions`, but **no
route at all** for MLX-Serve's `/v1/video/generations` or
`/v1/audio/music-generations`. Video and music generation would have to be
reached directly on the Studio, bypassing the gateway.

## Authentication

Two separate paths, and they behave differently:

| Path | Credential | Status |
| --- | --- | --- |
| Admin UI sign-in | database user email + password | works |
| Admin UI sign-in | `admin` / master key | **blocked** |
| API calls | `Authorization: Bearer <master key>` | works |

`litellm/config.yaml` sets `general_settings.disable_env_credential_login: true`.
That gates the UI login path only (`authenticate_user` in
`litellm/proxy/auth/login_utils.py`). It also kills the fallback that would
otherwise apply, because `UI_PASSWORD` is unset here — and when it is unset,
LiteLLM uses the master key *as* the UI password. So before this setting the
master key was a working UI credential, and now it is not.

API authentication never goes through that function, which is why the master
key still works with `curl`. That is the documented recovery route: if UI
sign-in is ever lost, the master key can still administer the proxy.

**Do not remove `LITELLM_MASTER_KEY` from `.env`.** It is the only credential
that survives a broken UI login, and it is also what `master_key` resolves to.
Removing it would leave no way back in short of editing the database directly.

Enabling this setting requires at least one user with an admin role *and* a
password, or nobody can sign in. Verified before enabling: `dmcteer@gmail.com`
with role `proxy_admin` and a password set.

## TLS

Port 9443 is conventionally HTTPS, but this currently serves plain HTTP,
because there is no domain or Cloudflare token yet. The module is compiled in
and waiting. To enable it:

1. Point a domain at this host through Cloudflare.
2. Put `CLOUDFLARE_DNS_API_TOKEN` in `.env`, scoped to Zone / DNS / Edit.
3. Replace the `:9443` block in `caddy/Caddyfile` with a hostname block using
   `tls { dns cloudflare {env.CLOUDFLARE_DNS_API_TOKEN} }`.

The exact block, and why DNS-01 is the only option here, is written out at the
bottom of `caddy/Caddyfile`. Set the Cloudflare record to DNS-only (grey
cloud): if it is proxied, the ACME challenge and the API traffic itself both
go through Cloudflare, which imposes its own body-size and idle-timeout limits
on long generations.

## Operations

```sh
docker compose logs -f caddy          # proxy access log
docker compose logs -f litellm        # proxy + upstream errors
docker compose restart litellm        # after editing litellm/config.yaml
docker compose build caddy            # after editing the Dockerfile or Caddyfile
docker compose down                   # stop; volumes (and the database) survive
docker compose down -v                # stop and DELETE the database
```

`docker compose up -d` does not reload `litellm/config.yaml` — restart the
service.

## Notes

- **Postgres is included deliberately.** LiteLLM's proxy keeps API keys, spend
  tracking and budgets in its database; without it those reset on every
  restart. `docker compose down -v` destroys it.
- **Upstream models are local.** `litellm/config.yaml` points at MLX-Serve on
  the macOS host. If that server is down, requests fail at LiteLLM rather than
  at Caddy. See `~/Projects/dev-harness` for the MLX-Serve fleet this depends
  on.
- **Long generations.** Caddy's read/write timeouts are raised to an hour and
  `flush_interval -1` disables buffering so streaming works. LiteLLM's own
  `request_timeout` is set to 3600 in the config to match.