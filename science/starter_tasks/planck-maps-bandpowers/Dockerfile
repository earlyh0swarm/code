# syntax=docker/dockerfile:1.7
# Environment for planck-maps-bandpowers: NaMaster + healpy. Not built by WS7.
FROM python:3.11.14-slim-bookworm@sha256:65a93d69fa75478d554f4ad27c85c1e69fa184956261b4301ebaf6dbb0a3543d
RUN pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 PyYAML==6.0.2 astropy==6.1.7 healpy==1.18.1 pymaster==2.6
ENV PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=4
WORKDIR /work
