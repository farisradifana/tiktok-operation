# Hosted image: Streamlit dashboard (public, port 8501) + Governance API (loopback only, port 8800)
# + n8n with the governance workflow (loopback only, port 5678).
# Built and run on the owner's VPS by Coolify (see docs/DEPLOY.md).
# No secrets are baked in: database URLs and API keys arrive at runtime from Coolify's environment variables.
# n8n is installed with Node 22 in its own stage, then copied (with the node binary) into the Python image.
FROM node:22-bookworm-slim AS n8n
ARG N8N_VERSION=2.35.7
RUN npm install -g --omit=dev "n8n@${N8N_VERSION}" && npm cache clean --force

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY --from=n8n /usr/local/bin/node /usr/local/bin/node
COPY --from=n8n /usr/local/lib/node_modules/n8n /usr/local/lib/node_modules/n8n
RUN ln -s ../lib/node_modules/n8n/bin/n8n /usr/local/bin/n8n

WORKDIR /app
COPY requirements-deploy.txt .
RUN pip install -r requirements-deploy.txt

COPY .streamlit ./.streamlit
COPY dashboard ./dashboard
COPY src/__init__.py ./src/__init__.py
COPY src/db ./src/db
COPY src/api ./src/api
COPY n8n/tiktok-governance-intelligence.workflow.json ./n8n/tiktok-governance-intelligence.workflow.json
COPY deploy/start.sh deploy/n8n_bootstrap.py ./deploy/

RUN useradd --create-home --uid 10001 app && chmod 0755 deploy/start.sh
USER app

EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4)"]
CMD ["./deploy/start.sh"]
