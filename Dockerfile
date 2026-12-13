# syntax=docker/dockerfile:1.7
# 底座固定到 digest，避免上游 latest 漂移导致补丁失效。
# 该镜像已包含 Camoufox 的 Firefox 二进制（约 1.64GB 压缩体积），不重复安装。
FROM ghcr.io/gauravsuman007/camoufox-turnstile-solver@sha256:245d58688883c23516b75afae5f38f888925646ef0f42769492d25d5259fb853

LABEL org.opencontainers.image.title="turnstile-solver"
LABEL org.opencontainers.image.description="Patched Turnstile sidecar"
LABEL org.opencontainers.image.source="https://github.com/JaylenMar/turnstile-solver"
LABEL org.opencontainers.image.base.name="ghcr.io/gauravsuman007/camoufox-turnstile-solver@sha256:245d58688883c23516b75afae5f38f888925646ef0f42769492d25d5259fb853"

# 只替换入口文件；上游的 CMD 仍是 uvicorn server:app --host 0.0.0.0 --port 8000。
COPY server_patched.py /app/server.py
