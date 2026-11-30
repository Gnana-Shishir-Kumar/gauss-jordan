# Gauss-Jordan Agent: Streamlit UI (Peptide atlas, Oncology briefs), the CLIs, and the weekly peptide watcher, in one
# image. Keys come from the environment at runtime (never baked into the image).
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.12.5 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first (cached layer), then the project itself.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY app ./app
COPY scripts ./scripts
RUN uv sync --frozen --no-dev

# Peptide data ships as seed data. At start the entrypoint copies it onto the /data volume (never overwriting what is
# already there), and /app/results and /app/evals point at the volume, so the published atlas, watch reports, lessons
# ledger and search snapshots survive restarts and redeploys.
COPY results ./seed/results
COPY evals ./seed/evals
COPY docker/entrypoint.sh /usr/local/bin/gauss-entrypoint
RUN chmod 0755 /usr/local/bin/gauss-entrypoint \
    && ln -s /data/results /app/results && ln -s /data/evals /app/evals

ENV PATH="/app/.venv/bin:$PATH" \
    RESEARCH_DB_PATH=/data/research.db

# Run as a non-root user; everything the agent writes lives on the /data volume.
RUN useradd --create-home --uid 1000 agent && mkdir -p /data && chown agent:agent /data
USER agent
VOLUME ["/data"]

EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health', timeout=4)"

ENTRYPOINT ["gauss-entrypoint"]
CMD ["streamlit", "run", "app/streamlit_app.py", \
     "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true", \
     "--browser.gatherUsageStats=false"]
