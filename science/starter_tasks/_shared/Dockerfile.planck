# syntax=docker/dockerfile:1.7
# Environment for the baseline and class-vs-camb bundles: cobaya + CAMB + CLASS + clipy
# (cobaya runs the Planck 2018 clik likelihoods through clipy, pure Python; no clik build).
# Pinned: base image digest, every pip version, clipy commit (tag v0.16).
FROM python:3.11.14-slim-bookworm@sha256:65a93d69fa75478d554f4ad27c85c1e69fa184956261b4301ebaf6dbb0a3543d
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates build-essential \
      openmpi-bin libopenmpi-dev \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir \
      numpy==2.2.6 scipy==1.15.3 PyYAML==6.0.2 astropy==6.1.7 Cython==3.0.12 \
      cobaya==3.6.2 camb==1.6.5 Py-BOBYQA==1.5.0 getdist==1.7.7 mpi4py==4.0.3
# CLASS python wrapper, built from the sdist (no wheels are published)
RUN pip install --no-cache-dir classy==3.3.4.0
# clipy at the commit of tag v0.16 (the release cobaya 3.6.2 installs), placed where
# cobaya looks for it: <packages>/code/planck/clipy. run.sh links it into the scratch packages path.
ARG CLIPY_COMMIT=4260853bbc6a6e998896ef2b22b48161209562c5
RUN git clone https://github.com/CobayaSampler/clipy.git /opt/packages/code/planck/clipy \
 && cd /opt/packages/code/planck/clipy && git checkout --detach "$CLIPY_COMMIT" \
 && test "$(git rev-parse HEAD)" = "$CLIPY_COMMIT" && rm -rf .git
ENV PYTHONDONTWRITEBYTECODE=1 OMPI_ALLOW_RUN_AS_ROOT=1 OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1
WORKDIR /work
