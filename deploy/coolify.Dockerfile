# What Coolify deploys on the VPS: the image that GitHub Actions already built and tested. Nothing is compiled or
# installed here, so a deploy costs the VPS a download and no build work.
# New version: put the full commit SHA of a green "Image" run below, push, then press Redeploy (docs/DEPLOY.md).
FROM ghcr.io/farisradifana/tiktok-operation:c9001b49ac56cccbea6a1a7e2d0ee6670f01d1fc
# Repeated from the root Dockerfile, because Coolify looks for the health check in this file.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4)"]
