# Stage 1: Python Build
FROM python:3.15-slim AS python-builder
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src/ ./src/

RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get full-upgrade -y && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends gcc && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

RUN pip install --no-cache-dir --upgrade pip build
ARG APP_VERSION=0.0.0
ENV SETUPTOOLS_SCM_PRETEND_VERSION=${APP_VERSION}
RUN python -m build --wheel && \
    set -- /app/dist/*.whl && \
    pip install --no-cache-dir "$1[mysql,mariadb,postgresql]"

# Stage 2: Final Python Application
FROM python:3.15-slim
WORKDIR /app
# Install runtime system dependencies and upgrade to patch vulnerabilities
RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get full-upgrade -y && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libcurl4 && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Copy pre-built virtual environment from builder stage (no gcc in runtime image)
COPY --from=python-builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Create non-root runtime user and default mount directories
RUN groupadd --gid 1000 bsm && \
    useradd --uid 1000 --gid 1000 --home-dir /home/bsm --create-home --shell /bin/sh bsm && \
    mkdir -p /config /data && \
    chown -R bsm:bsm /app /config /data

# Set default environment variables
ENV HOST=0.0.0.0
ENV PORT=11325
ENV PUID=1000
ENV PGID=1000

# Expose ports (BSM Web UI/API + default Bedrock NetherNet TCP signaling & UDP gameplay)
EXPOSE 11325/tcp
EXPOSE 19132/tcp
EXPOSE 19132/udp

# Copy entrypoint script
COPY docker-entrypoint.sh /docker-entrypoint.sh
RUN chmod +x /docker-entrypoint.sh

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["/docker-entrypoint.sh", "healthcheck"]

# Entrypoint and Command to run the application
ENTRYPOINT ["/docker-entrypoint.sh"]
CMD ["start"]
