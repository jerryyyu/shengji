# Supply digest-pinned linux/amd64 python:3.12-slim and uv images at build time.
ARG PYTHON_IMAGE
ARG UV_IMAGE
FROM ${UV_IMAGE} AS uv
FROM ${PYTHON_IMAGE} AS native
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app/server
COPY server/pyproject.toml server/uv.lock server/setup.py ./
COPY server/shengji ./shengji
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev
RUN uv sync --frozen --no-install-project \
    && .venv/bin/python setup.py build_ext --inplace \
    && uv sync --frozen --no-dev --no-install-project

FROM ${PYTHON_IMAGE}
WORKDIR /app/server
COPY --from=native /app/server/.venv ./.venv
COPY server/shengji ./shengji
COPY --from=native /app/server/shengji/engine/_fast*.so ./shengji/engine/
COPY --from=native /app/server/shengji/ai/_cwv_math*.so /app/server/shengji/ai/_endgame_fast*.so ./shengji/ai/
COPY --from=native /app/server/shengji/train/_pv_fast*.so /app/server/shengji/train/_reply_fast*.so ./shengji/train/
COPY server/releases/r57.json ./releases/
COPY dev/s171/c2_busy.py dev/s171/c2_pace.py dev/s171/c2_transfer.py /app/dev/s171/
RUN SHENGJI_FAST=1 PYTHONPATH=/app/server:/app/dev/s171 .venv/bin/python -c \
    "import c2_busy, c2_transfer; c2_busy.require_all_native('image'); c2_busy.releases.load(57)"
ARG REVISION
LABEL org.opencontainers.image.revision=${REVISION}
