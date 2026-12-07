# Reproducible UVIL environment with pinned Python, Z3, Lean 4 (elan), and ESBMC
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    ELAN_HOME=/opt/elan \
    PATH="/opt/elan/bin:/opt/esbmc/bin:/opt/venv/bin:${PATH}"

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        git \
        make \
        python3 \
        python3-venv \
        python3-pip \
        unzip \
        xz-utils \
    && rm -rf /var/lib/apt/lists/*

# Pin Lean 4 toolchain via elan (leanprover/lean4:v4.33.1)
ARG ELAN_INIT_VERSION=master
RUN curl --proto '=https' --tlsv1.2 -fsSL \
        "https://raw.githubusercontent.com/leanprover/elan/${ELAN_INIT_VERSION}/elan-init.sh" \
    | sh -s -- -y --default-toolchain leanprover/lean4:v4.33.1 --no-modify-path

# Pin ESBMC v8.5 release (Linux x86_64)
ARG TARGETARCH
ARG ESBMC_SHA256="6ca6ea531ce680924145fd3058fc3a22a8485153dea0ccd7e4a213cf59da230a"
RUN if [ "$TARGETARCH" = "amd64" ] || [ "$(uname -m)" = "x86_64" ]; then \
      mkdir -p /opt/esbmc && \
      curl --proto '=https' --tlsv1.2 -fsSL -o /tmp/esbmc.zip \
        https://github.com/esbmc/esbmc/releases/download/v8.5/esbmc-linux.zip && \
      echo "${ESBMC_SHA256}  /tmp/esbmc.zip" | sha256sum -c - && \
      unzip -q /tmp/esbmc.zip -d /opt/esbmc && \
      rm -f /tmp/esbmc.zip; \
    fi

RUN useradd --create-home --shell /bin/bash uvil && \
    mkdir -p /workspace && chown -R uvil:uvil /workspace /opt/elan

WORKDIR /workspace
COPY --chown=uvil:uvil pyproject.toml README.md LICENSE ./
COPY --chown=uvil:uvil src ./src

RUN python3 -m venv /opt/venv && \
    /opt/venv/bin/pip install --no-cache-dir -e ".[dev]" && \
    chown -R uvil:uvil /opt/venv

COPY --chown=uvil:uvil . .

USER uvil

CMD ["python", "tools/repro_demo.py"]
