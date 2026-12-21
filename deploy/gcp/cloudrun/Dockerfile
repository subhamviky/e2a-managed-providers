# syntax=docker/dockerfile:1
# Cloud Run image for the JWT-authenticated A2A finance specialist (hands-on example,
# synthetic data, not production). Build from the repository root for linux/amd64:
#   docker build --platform linux/amd64 -f deploy/gcp/cloudrun/Dockerfile -t IMAGE .
# Base image pinned by tag and digest (digest read from Docker Hub on 2026-12-20).
FROM python:3.12.16-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8080

WORKDIR /app

# Every dependency is pinned with a hash; nothing is resolved at build time.
COPY deploy/gcp/cloudrun/requirements.txt /tmp/requirements.txt
RUN pip install --require-hashes --no-deps --only-binary=:all: -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

# Only the modules the authenticated server imports (see Dockerfile.dockerignore).
# Files stay owned by root and are read-only to the runtime user.
COPY examples/concrete_agents/a2a_cloud_run.py \
     examples/concrete_agents/a2a_sdk_specialist.py \
     examples/concrete_agents/a2a_asgi_auth.py \
     examples/concrete_agents/jwt_gateway.py \
     examples/concrete_agents/verified_gateway_adapter.py \
     examples/concrete_agents/authorized_finance_execution.py \
     examples/concrete_agents/trusted_identity.py \
     examples/concrete_agents/capability_routing.py \
     examples/concrete_agents/agents.py \
     examples/concrete_agents/tenants.py \
     examples/concrete_agents/endpoint_validation.py \
     /app/examples/concrete_agents/

USER 10001:10001
EXPOSE 8080
# Fail-closed: refuses to start without the HTTPS public URL and the JWT settings.
CMD ["python", "-m", "examples.concrete_agents.a2a_cloud_run"]
