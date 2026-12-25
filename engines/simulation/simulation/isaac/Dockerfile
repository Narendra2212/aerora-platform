# NVIDIA Isaac Sim 6.1.0 container.
# NGC authentication is required before pulling the base image.
FROM nvcr.io/nvidia/isaac-sim:6.1.0

ENV ACCEPT_EULA=Y
ENV PRIVACY_CONSENT=Y
ENV PYTHONUNBUFFERED=1

WORKDIR /workspace/adp24
COPY simulation/isaac/ /workspace/adp24/simulation/isaac/
COPY simulation/common/ /workspace/adp24/simulation/common/
COPY simulation/configs/ /workspace/adp24/simulation/configs/

RUN mkdir -p /workspace/adp24/output
CMD ["bash", "-lc", "echo 'AD-P24 Isaac Sim worker ready' && ./isaac-sim.compatibility_check.sh --/app/quitAfter=10 --no-window"]
