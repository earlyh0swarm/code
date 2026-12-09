# Kit base image 1: cobaya + CAMB + CLASS + Planck PR3/PR4 likelihood code.
# Likelihood *data* is not baked in: bundles list it in data_manifest.json so
# it is sha256-verified per run and cached by hash (api.md section 7). Point
# cobaya at it with `packages_path: /data/cobaya_packages` or explicit paths.
#
# Planck PR3 clik likelihoods: the native clik C/Fortran library is optional
# (build-arg WITH_NATIVE_CLIK=1 plus CLIK_URL/CLIK_SHA256), because the PLA
# download endpoint is not reliably scriptable. By default the image ships
# clipy (pure-Python reader of the same .clik files), which cobaya uses for
# planck_2018_* likelihoods when the native module is absent.
# PR4: planck_2020_hillipop / planck_2020_lollipop (pip) and cobaya's native
# CamSpec NPIPE likelihood.
FROM mambaorg/micromamba:2.3.3-ubuntu24.04@sha256:f90ebbd10a6dabe1ab87497babd33085d6cf743da6176cf6bf119b9431cdf251

USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential gfortran ca-certificates curl libcfitsio-dev liblapack-dev \
    && rm -rf /var/lib/apt/lists/*
USER $MAMBA_USER

COPY --chown=$MAMBA_USER:$MAMBA_USER environment.yml /tmp/env.yml
RUN micromamba install -y -n base -f /tmp/env.yml && micromamba clean -a -y
ARG MAMBA_DOCKERFILE_ACTIVATE=1

RUN pip install --no-cache-dir \
        cobaya==3.6.2 camb==2.0.5 classy==3.4.5.0 getdist==1.7.7 iminuit==2.33.0 \
        planck-2020-hillipop==4.3.1 planck-2020-lollipop==4.1.2 clipy-like==0.15 \
    && python -c "import cobaya, camb, classy, clipy; print(cobaya.__version__, camb.__version__)"

# Optional native clik (PR3 COM_Likelihood_Code-v3.0_R3.10). Fails closed on a
# hash mismatch; skipped unless explicitly requested.
ARG WITH_NATIVE_CLIK=0
ARG CLIK_URL=""
ARG CLIK_SHA256=""
RUN if [ "$WITH_NATIVE_CLIK" = "1" ]; then \
      set -eux; test -n "$CLIK_URL" && test -n "$CLIK_SHA256"; \
      mkdir -p /opt/conda/share/clik && cd /tmp && curl -fsSL -o clik.tgz "$CLIK_URL"; \
      echo "$CLIK_SHA256  clik.tgz" | sha256sum -c -; \
      tar xzf clik.tgz && cd code/plc_3.0/plc-3.1 && \
      ./waf configure --install_all_deps --prefix=/opt/conda/share/clik && ./waf install; \
      rm -rf /tmp/clik.tgz /tmp/code; \
    fi

ENV OMP_NUM_THREADS=4 MPLCONFIGDIR=/tmp HOME=/tmp
WORKDIR /work
