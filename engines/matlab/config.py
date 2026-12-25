"""
config.py

Central configuration, sourced from environment variables with sane
defaults -- no hardcoded paths scattered through the other modules, no
API keys in source (Phase 38).

Everything here has an environment-variable override so this works both
for local interactive use and for CI/scripted runs.
"""

import os
from dataclasses import dataclass

try:
    from dotenv import load_dotenv
    load_dotenv()  # picks up a local .env file if present; no-op otherwise
except ImportError:
    pass  # python-dotenv is optional -- plain environment variables still work fully without it


@dataclass
class Config:
    model_path: str = os.environ.get("AERORA_MODEL_PATH", "")
    backup_dir: str = os.environ.get("AERORA_BACKUP_DIR", "./backups")
    evidence_dir: str = os.environ.get("AERORA_EVIDENCE_DIR", "./evidence")
    log_dir: str = os.environ.get("AERORA_LOG_DIR", "./logs")
    task_registry_path: str = os.environ.get("AERORA_TASK_REGISTRY", "./task_registry.json")

    # CLAUDE_MODEL takes priority if set (matches the fast-track setup's
    # PowerShell check); AERORA_CLAUDE_MODEL remains as the original
    # namespaced fallback; only fall back to a literal default if neither
    # is set. Never invent/guess a different model ID than what's configured.
    claude_model: str = os.environ.get("CLAUDE_MODEL") or os.environ.get("AERORA_CLAUDE_MODEL", "claude-sonnet-4-6")
    max_tool_turns: int = int(os.environ.get("AERORA_MAX_TOOL_TURNS", "40"))
    api_max_retries: int = int(os.environ.get("AERORA_API_MAX_RETRIES", "5"))
    api_retry_max_wait_s: int = int(os.environ.get("AERORA_API_RETRY_MAX_WAIT", "60"))

    matlab_startup_options: str = os.environ.get("AERORA_MATLAB_STARTUP_OPTIONS", "")
    simulation_timeout_s: int = int(os.environ.get("AERORA_SIM_TIMEOUT_S", "300"))
    task_timeout_s: int = int(os.environ.get("AERORA_TASK_TIMEOUT_S", "1800"))
    session_timeout_s: int = int(os.environ.get("AERORA_SESSION_TIMEOUT_S", "14400"))

    # Never store a real API key here. anthropic.Anthropic() reads
    # ANTHROPIC_API_KEY from the environment directly -- this config
    # deliberately does not surface or echo it anywhere.

    def validate(self):
        problems = []
        if not self.model_path:
            problems.append("AERORA_MODEL_PATH is not set and no --model-path was given.")
        if self.max_tool_turns < 1:
            problems.append("AERORA_MAX_TOOL_TURNS must be >= 1.")
        if not os.environ.get("ANTHROPIC_API_KEY"):
            problems.append("ANTHROPIC_API_KEY is not set in the environment.")
        if problems:
            raise ValueError("Configuration problems: " + "; ".join(problems))
        return self


def load_config(model_path_override: str = None) -> Config:
    cfg = Config()
    if model_path_override:
        cfg.model_path = model_path_override
    for d in (cfg.backup_dir, cfg.evidence_dir, cfg.log_dir):
        os.makedirs(d, exist_ok=True)
    return cfg
