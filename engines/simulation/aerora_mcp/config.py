import os
from dataclasses import dataclass

@dataclass(frozen=True)
class Config:
    profile: str = os.getenv("AERORA_AWS_PROFILE", "aerora-adp24")
    region: str = os.getenv("AERORA_AWS_REGION", "us-east-1")
    instance_id: str = os.getenv(
        "AERORA_WORKER_INSTANCE",
        "i-049bfc8c905599866"
    )
    bucket: str = os.getenv(
        "AERORA_S3_BUCKET",
        "aerora-adp24-273709947018-us-east-1"
    )
    remote_root: str = os.getenv(
        "AERORA_REMOTE_ROOT",
        "/opt/dlami/nvme/adp24/workspace/adp24-sim"
    )
    remote_cache: str = os.getenv(
        "AERORA_CACHE_ROOT",
        "/opt/dlami/nvme/adp24/isaac-cache"
    )

CFG = Config()
