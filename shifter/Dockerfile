# shifter-780m: pure-Vulkan LLM engine for the Radeon 780M (Mesa RADV, no ROCm).
ARG DEBIAN_TAG=trixie-slim
ARG SHIFTER_REF=39d364651808908d2157614e93500992a6b6e28f
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.14.0

FROM ${UV_IMAGE} AS uv
FROM debian:${DEBIAN_TAG} AS build
ARG SHIFTER_REF
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential git ca-certificates make glslc libvulkan-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
RUN git init . \
    && git remote add origin https://github.com/busterwood/shifter-780m.git \
    && git fetch --depth 1 origin ${SHIFTER_REF} \
    && git checkout --detach FETCH_HEAD
RUN make -j"$(nproc)" build/engine build/spv/.stamp

FROM debian:${DEBIAN_TAG}
RUN apt-get update && apt-get install -y --no-install-recommends \
      libvulkan1 mesa-vulkan-drivers python3 python3-venv curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /uvx /bin/
WORKDIR /opt/shifter
COPY --from=build /src/pyproject.toml /src/uv.lock ./
ENV UV_PYTHON_DOWNLOADS=never
RUN uv sync --frozen --no-dev --no-cache --python /usr/bin/python3
COPY --from=build /src/serve.py /src/compaction.py ./
COPY --from=build /src/shifter_serve ./shifter_serve
COPY --from=build /src/tools ./tools
COPY --from=build /src/vocab ./vocab
COPY --from=build /src/build/engine ./build/engine
COPY --from=build /src/build/spv ./build/spv

# Writable HOME for the disk prefix cache (~/.cache/shifter-780m), used with a named volume.
RUN mkdir -p /cache && chmod 777 /cache
ENV HOME=/cache
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8000/v1/models || exit 1
ENTRYPOINT [".venv/bin/python", "serve.py"]
