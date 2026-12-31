# What Coolify deploys on the VPS: the image that GitHub Actions already built and tested. Nothing is compiled or
# installed here, so a deploy costs the VPS a download and no build work.
# The "Image" run on GitHub Actions writes the SHA below, and Coolify deploys each change of this file (docs/DEPLOY.md).
FROM ghcr.io/farisradifana/tiktok-operation:996cf63e06997d8201a6cf1008acba9431919618
# Repeated from the root Dockerfile, because Coolify looks for the health check in this file.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4)"]
