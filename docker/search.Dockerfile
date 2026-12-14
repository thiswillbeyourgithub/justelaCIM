# Runtime of justelaCIM's `search` service (server/search.py): Python plus its two
# dependencies, nothing else.
#
# The code is NOT copied in: docker-compose.yml bind-mounts ../server read-only
# at /app and the index at /index, so a deploy that changes the ranking only
# restarts the container. The image changes only when Python or a dependency
# does. The two dependencies are pinned in requirements-search.txt (dependabot
# bumps them); the Python minor version is pinned because numpy wheels follow it.
#
# The service is stdlib HTTP, so the healthcheck in docker-compose.yml uses
# python's urllib rather than adding curl or wget to the image.
FROM python:3.13-slim

COPY requirements-search.txt /tmp/requirements-search.txt
RUN pip install --no-cache-dir -r /tmp/requirements-search.txt

# Read-only root filesystem: never try to write .pyc files next to the mounted
# code, and flush logs straight to `docker logs`.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
CMD ["python", "/app/search.py"]
