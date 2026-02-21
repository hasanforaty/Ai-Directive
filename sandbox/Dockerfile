# Data-capable sandbox image for the agent (Phase: data-analysis agent).
#
# The agent runs code with NO network inside the container (sandbox.py), so any
# library it needs must be baked in here at build time. This image adds the
# common data-analysis stack on top of slim Python.
#
# Build:   docker build -t aidir-sandbox sandbox/
# Use:     set AIDIR_SANDBOX_IMAGE=aidir-sandbox (the app picks it up).
FROM python:3.11-slim

# Non-interactive matplotlib backend (no display in the container).
ENV MPLBACKEND=Agg \
    PIP_NO_CACHE_DIR=1

RUN pip install --no-cache-dir \
        pandas \
        numpy \
        matplotlib \
        scipy

# A non-root user; the sandbox also bind-mounts only the workspace at /work.
RUN useradd -m runner
USER runner
WORKDIR /work
