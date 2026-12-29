# ─────────────────────────────────────────────────────────────
# NodeGarden Frontend — Dockerfile
#
# Two stages: Node builds the React/Vite SPA, nginx serves it and proxies
# /api and /ws to the Hub.
#
# BUILD CONTEXT: the REPOSITORY ROOT, not ./frontend.
#
#   docker build -f frontend/Dockerfile .
#
# The root is the context so this image can carry the project's one LICENSE
# file rather than a second copy kept in sync by hand. See the root
# .dockerignore.
#
# Multi-arch: built for linux/amd64 and linux/arm64 from this one Dockerfile.
# The browser bundle itself is architecture-independent — what differs
# between the two images is only the nginx runtime underneath it, which is
# why there is no per-architecture frontend build and must not become one.
# ─────────────────────────────────────────────────────────────

FROM node:22-alpine AS build
WORKDIR /app
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine

ARG NODEGARDEN_VERSION=0.0.0-dev
ARG NODEGARDEN_REVISION=unknown

LABEL org.opencontainers.image.title="NodeGarden Frontend" \
      org.opencontainers.image.description="NodeGarden web UI and reverse proxy" \
      org.opencontainers.image.version="${NODEGARDEN_VERSION}" \
      org.opencontainers.image.revision="${NODEGARDEN_REVISION}" \
      org.opencontainers.image.source="https://github.com/nodegarden-org/NodeGarden" \
      org.opencontainers.image.url="https://nodegarden.org" \
      org.opencontainers.image.vendor="NodeGarden" \
      org.opencontainers.image.licenses="AGPL-3.0-only"

COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html

# ── License and third-party notices ───────────────────────────
# Served, not merely present. This image is the network-facing half of an
# AGPL-3.0-only application, so the license it is offered under is reachable
# from the thing offering it, at /LICENSE.txt.
#
# The Inter font's OFL text already ships at /fonts/inter/OFL.txt — Vite
# emits everything under public/ into dist/ — so it is not copied again here.
# THIRD_PARTY_LICENSES.md is what says which components those notices cover.
COPY LICENSE /usr/share/nginx/html/LICENSE.txt
COPY frontend/THIRD_PARTY_LICENSES.md /usr/share/nginx/html/THIRD_PARTY_LICENSES.md

EXPOSE 8080
