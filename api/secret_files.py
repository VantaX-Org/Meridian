"""Secrets from files (Docker secrets, Kubernetes secret volumes): the ``NAME_FILE`` convention.

For each variable in SECRET_ENV_NAMES, when ``NAME_FILE`` is set, the file's contents (trailing whitespace
dropped) become ``NAME`` in this process's environment, so every reader (pydantic Settings, os.getenv) sees it
and ``docker inspect`` does not. Without ``NAME_FILE`` the plain environment variable is used as before.

A configured file that is missing, unreadable or empty stops the process: a secret that was meant to come from a
file never silently falls back to something else. When both are set, the file wins and a warning names the
variable (never the value). Only the names below are read, so unrelated variables that happen to end in _FILE
(LICENCE_FILE, EWM_FLASH_PROFILE_FILE) are left alone.
"""
from __future__ import annotations

import logging
import os
from collections.abc import MutableMapping

logger = logging.getLogger("meridian.secret_files")

SECRET_ENV_NAMES = (
    "CREDENTIAL_MASTER_KEY", "CREDENTIAL_MASTER_KEY_PREV",
    "MERIDIAN_DATA_KEY", "MERIDIAN_DATA_KEY_PREVIOUS",
    "DATABASE_URL", "DATABASE_URL_SYNC", "DATABASE_URL_MIGRATE", "MERIDIAN_APP_PASSWORD",
    "REDIS_URL",
    "MINIO_SECRET_KEY", "MINIO_PASSWORD",
    "SMTP_PASSWORD", "MICROSOFT_CLIENT_SECRET", "RESEND_API_KEY",
    "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "AZURE_OPENAI_API_KEY", "GOOGLE_API_KEY", "CUSTOM_LLM_API_KEY",
    "OLLAMA_API_KEY",
    "STRIPE_API_KEY", "UPDATER_SHARED_SECRET", "LICENCE_SECRET", "ALETHEIA_TOKEN",
)


def load_secret_files(environ: MutableMapping[str, str] = os.environ) -> list[str]:
    """Set every allowlisted NAME from NAME_FILE. Returns the names loaded; raises RuntimeError on a bad file."""
    loaded = []
    for name in SECRET_ENV_NAMES:
        path = (environ.get(f"{name}_FILE") or "").strip()
        if not path:
            continue
        try:
            with open(path, encoding="utf-8") as f:
                value = f.read().rstrip()
        except OSError as e:
            raise RuntimeError(f"{name}_FILE points at {path}, which cannot be read ({type(e).__name__})") from None
        if not value:
            raise RuntimeError(f"{name}_FILE points at {path}, which is empty")
        if environ.get(name) not in (None, "", value):
            logger.warning(f"{name} is set both directly and through {name}_FILE; the file is used. "
                           f"Remove {name} from the environment.")
        environ[name] = value
        loaded.append(name)
    return loaded
