# syntax=docker/dockerfile:1.7
# Environment for the bao-bbn and bbn-omegab-dpg bundles: cobaya + CAMB + PRyMordial.
# Pinned: base image digest, every pip version, PRyMordial commit.
FROM python:3.11.14-slim-bookworm@sha256:65a93d69fa75478d554f4ad27c85c1e69fa184956261b4301ebaf6dbb0a3543d
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir \
      numpy==2.2.6 scipy==1.15.3 PyYAML==6.0.2 numba==0.61.2 \
      cobaya==3.6.2 camb==1.6.5 Py-BOBYQA==1.5.0 getdist==1.7.7
ARG PRYM_COMMIT=725d8a8db3ad5ea2630580d825c9d0d69ed76533
RUN git clone https://github.com/vallima/PRyMordial.git /opt/PRyMordial \
 && cd /opt/PRyMordial && git checkout --detach "$PRYM_COMMIT" \
 && test "$(git rev-parse HEAD)" = "$PRYM_COMMIT" && rm -rf .git
ENV H0E_PRYM_DIR=/opt/PRyMordial PYTHONDONTWRITEBYTECODE=1
WORKDIR /work
