# Hosted image: Streamlit dashboard (public, port 8501) + Governance API (loopback only, port 8800).
# Built by wrangler in GitHub Actions and run on Cloudflare Containers (see cloudflare/ and docs/DEPLOY.md).
# No secrets are baked in: database URLs and API keys arrive at runtime from Worker secrets.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements-deploy.txt .
RUN pip install -r requirements-deploy.txt

COPY .streamlit ./.streamlit
COPY dashboard ./dashboard
COPY src/__init__.py ./src/__init__.py
COPY src/db ./src/db
COPY src/api ./src/api
COPY deploy/start.sh ./deploy/start.sh

RUN useradd --create-home --uid 10001 app && chmod 0755 deploy/start.sh
USER app

EXPOSE 8501
CMD ["./deploy/start.sh"]
