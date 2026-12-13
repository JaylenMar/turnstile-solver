# turnstile-solver

Thin image layer over the upstream Camoufox-based Turnstile sidecar.

- Base: `ghcr.io/gauravsuman007/camoufox-turnstile-solver` pinned by digest
- Replaces `/app/server.py` with the patched server in this repository
- Keeps `/healthz` and `/solve`
- Built for `linux/amd64`

## Pull

```bash
docker pull ghcr.io/jaylenmar/turnstile-solver:1.1.0
```

## Run

```bash
docker run -d --name turnstile-solver --restart unless-stopped \
  -p 8193:8000 ghcr.io/jaylenmar/turnstile-solver:1.1.0
```

Health check:

```bash
curl http://127.0.0.1:8193/healthz
# {"status":"ok"}
```

## Build locally

```bash
docker build -t turnstile-solver:1.1.0 .
```

The base image contains the Camoufox Firefox binary; the derived layer only adds
the patched `server.py`.
