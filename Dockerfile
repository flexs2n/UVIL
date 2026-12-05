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
RUN curl -fsSL https://raw.githubusercontent.com/leanprover/elan/master/elan-init.sh \
    | sh -s -- -y --default-toolchain leanprover/lean4:v4.33.1 --no-modify-path

# Pin ESBMC v8.5 release (Linux x86_64)
ARG TARGETARCH
RUN if [ "$TARGETARCH" = "amd64" ] || [ "$(uname -m)" = "x86_64" ]; then \
      mkdir -p /opt/esbmc && \
      curl -fsSL -o /tmp/esbmc.zip \
        https://github.com/esbmc/esbmc/releases/download/v8.5/ESBMC-Linux-x86_64.zip && \
      unzip -q /tmp/esbmc.zip -d /opt/esbmc && \
      rm -f /tmp/esbmc.zip; \
    fi

WORKDIR /workspace
COPY pyproject.toml README.md LICENSE ./
COPY src ./src

RUN python3 -m venv /opt/venv && \
    /opt/venv/bin/pip install --no-cache-dir -e ".[dev]"

COPY . .

CMD ["python", "tools/repro_demo.py"]
