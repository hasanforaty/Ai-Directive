#!/usr/bin/env bash
# Build the data-capable sandbox image used by the data-analysis agent.
# Run once (and after editing the Dockerfile). Then set AIDIR_SANDBOX_IMAGE=aidir-sandbox.
set -e
cd "$(dirname "$0")"
DOCKER_BUILDKIT=0 docker build -t aidir-sandbox .
echo "Built aidir-sandbox. Set AIDIR_SANDBOX_IMAGE=aidir-sandbox to use it."
