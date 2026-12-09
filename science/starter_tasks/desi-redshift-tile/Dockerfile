# syntax=docker/dockerfile:1.7
# Environment for desi-redshift-tile: Redrock with the DESI I/O stack. Pinned to tag commits.
# Not built by WS7 (no Docker daemon was available); install_risk high until WS4 builds it.
FROM python:3.11.14-slim-bookworm@sha256:65a93d69fa75478d554f4ad27c85c1e69fa184956261b4301ebaf6dbb0a3543d
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates build-essential \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 PyYAML==6.0.2 astropy==6.1.7 numba==0.61.2 fitsio==1.4.2 healpy==1.18.1 h5py==3.12.1 requests==2.32.3
ARG DESIUTIL=7c554407877b8657c049cc8f8523cc4f9ff8d006
ARG DESITARGET=b7572d79bacd26384142a4aa9b75711c24d291b6
ARG DESISPEC=4942e2b96fcf9bf7d0e5ef6c19877f134558f8e7
ARG REDROCK=c228bedf330a8ad526dbddf1ded954532960ade6
ARG TEMPLATES=96dc3efbe6fe57e95444c0cbaf06fb4aa49e1ee3
RUN pip install --no-cache-dir --no-deps \
      "git+https://github.com/desihub/desiutil.git@${DESIUTIL}" \
      "git+https://github.com/desihub/desitarget.git@${DESITARGET}" \
      "git+https://github.com/desihub/desispec.git@${DESISPEC}" \
      "git+https://github.com/desihub/redrock.git@${REDROCK}"
RUN git clone https://github.com/desihub/redrock-templates.git /opt/redrock-templates \
 && cd /opt/redrock-templates && git checkout --detach "$TEMPLATES" && rm -rf .git
ENV RR_TEMPLATE_DIR=/opt/redrock-templates PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1
WORKDIR /work
