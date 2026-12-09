# Kit base image 3: BBN. PRyMordial (Python/JAX) + PArthENoPE when available,
# else AlterBBN as the fallback named in WORKSTREAMS.md.
#
# PArthENoPE 3.0 is distributed on request (no scriptable download), so it is
# a build-arg: supply PARTHENOPE_URL and PARTHENOPE_SHA256 for a tarball you
# are allowed to use. AlterBBN 2.2 is always built (small, public, hashed).
FROM mambaorg/micromamba:2.3.3-ubuntu24.04@sha256:f90ebbd10a6dabe1ab87497babd33085d6cf743da6176cf6bf119b9431cdf251

USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential gfortran git ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

ARG ALTERBBN_URL=https://alterbbn.hepforge.org/downloads/alterbbn_v2.2.tgz
ARG ALTERBBN_SHA256=46b94253cde6afce15ddb9367fa454bac91b25c9a1d3412cc19e512ec3515c17
RUN set -eux; cd /tmp; curl -fsSL -o alterbbn.tgz "$ALTERBBN_URL"; \
    echo "$ALTERBBN_SHA256  alterbbn.tgz" | sha256sum -c -; \
    mkdir -p /opt/alterbbn && tar xzf alterbbn.tgz -C /opt/alterbbn --strip-components=1; \
    make -C /opt/alterbbn; rm alterbbn.tgz; chmod -R a+rX /opt/alterbbn

ARG PARTHENOPE_URL=""
ARG PARTHENOPE_SHA256=""
RUN if [ -n "$PARTHENOPE_URL" ]; then \
      set -eux; test -n "$PARTHENOPE_SHA256"; cd /tmp; \
      curl -fsSL -o parthenope.tgz "$PARTHENOPE_URL"; \
      echo "$PARTHENOPE_SHA256  parthenope.tgz" | sha256sum -c -; \
      mkdir -p /opt/parthenope && tar xzf parthenope.tgz -C /opt/parthenope --strip-components=1; \
      make -C /opt/parthenope; rm parthenope.tgz; chmod -R a+rX /opt/parthenope; \
    fi
USER $MAMBA_USER

COPY --chown=$MAMBA_USER:$MAMBA_USER environment.yml /tmp/env.yml
RUN micromamba install -y -n base -f /tmp/env.yml && micromamba clean -a -y
ARG MAMBA_DOCKERFILE_ACTIVATE=1

# PRyMordial ships its rate tables in the repo; pin the commit.
RUN git clone -q https://github.com/vallima/PRyMordial /opt/conda/share/PRyMordial \
    && git -C /opt/conda/share/PRyMordial checkout -q 725d8a8db3ad5ea2630580d825c9d0d69ed76533 \
    && rm -rf /opt/conda/share/PRyMordial/.git
ENV PYTHONPATH=/opt/conda/share/PRyMordial PATH=/opt/alterbbn:/opt/parthenope:$PATH \
    OMP_NUM_THREADS=4 MPLCONFIGDIR=/tmp HOME=/tmp
RUN python -c "import PRyM; print('PRyM ok')"
WORKDIR /work
