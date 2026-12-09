# Kit base image 2: desilike + pyrecon + pycorr (+ cosmoprimo for theory).
# The cosmodesi packages are not on PyPI; they are pinned to commits.
FROM mambaorg/micromamba:2.3.3-ubuntu24.04@sha256:f90ebbd10a6dabe1ab87497babd33085d6cf743da6176cf6bf119b9431cdf251

USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential gfortran git ca-certificates libgsl-dev libfftw3-dev \
    && rm -rf /var/lib/apt/lists/*
USER $MAMBA_USER

COPY --chown=$MAMBA_USER:$MAMBA_USER environment.yml /tmp/env.yml
RUN micromamba install -y -n base -f /tmp/env.yml && micromamba clean -a -y
ARG MAMBA_DOCKERFILE_ACTIVATE=1

# Corrfunc (pair counts behind pycorr) is built with OpenMP from the cosmodesi fork.
RUN pip install --no-cache-dir \
      "git+https://github.com/cosmodesi/cosmoprimo@2f79e82ce6c98b2b7b88bdfc42fb505876f38d26#egg=cosmoprimo[class,camb,astropy,extras]" \
      "git+https://github.com/cosmodesi/pyrecon@c9b60a631fec39828da2cbed2ce2de5e98eb10ac#egg=pyrecon[extras]" \
      "git+https://github.com/cosmodesi/pycorr@eaac8808c0866422b09bfa7351a39eb79607afd4#egg=pycorr[corrfunc]" \
      "git+https://github.com/cosmodesi/desilike@4c77845a48fe444b1e8f7f4ce406072071b0ed01#egg=desilike" \
      iminuit==2.33.0 getdist==1.7.7 \
    && python -c "import desilike, pyrecon, pycorr, cosmoprimo; print('ok')"

ENV OMP_NUM_THREADS=4 MPLCONFIGDIR=/tmp HOME=/tmp
WORKDIR /work
