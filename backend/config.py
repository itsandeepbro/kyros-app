"""Runtime configuration for the J.A.R.V.I.S. backend.

Everything is optional: the server still starts with no API keys and reports
which capabilities are degraded.  Configuration is read from (in order):
  1. real environment variables
  2. <project>/.env
  3. <backend>/.env

Only the Python standard library is used, so this runs on Termux/Android
without pip installs.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = Path(__file__).resolve().parent
DEFAULT_DB = PROJECT_ROOT / "data" / "jarvis.db"


def _load_env_file(path: Path) -> None:
    """Tiny .env loader: KEY=VALUE, # comments, optional quotes."""
    if not path.is_file():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _load_environment() -> None:
    for candidate in (
        PROJECT_ROOT / ".env",
        BACKEND_DIR / ".env",
        Path.home() / ".jarvis.env",
    ):
        _load_env_file(candidate)


_load_environment()


def _env(*names: str, default: Optional[str] = None) -> Optional[str]:
    for name in names:
        value = os.environ.get(name)
        if value is not None and value.strip() != "":
            return value.strip()
    return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _path_list(value: str) -> List[Path]:
    out: List[Path] = []
    for piece in value.replace(",", os.pathsep).split(os.pathsep):
        piece = piece.strip()
        if piece:
            out.append(Path(os.path.expanduser(piece)).resolve())
    return out


@dataclass(frozen=True)
class Config:
    project_root: Path = PROJECT_ROOT
    www_dir: Path = PROJECT_ROOT / "www"
    db_path: Path = Path(
        os.path.expanduser(os.environ.get("JARVIS_DB") or str(DEFAULT_DB))
    )

    host: str = os.environ.get("JARVIS_HOST", "127.0.0.1")
    port: int = _env_int("JARVIS_PORT", 8765)
    api_token: Optional[str] = _env("JARVIS_API_TOKEN")

    # --- providers (failover order: Gemini -> OpenRouter -> Groq -> Ollama)
    gemini_api_key: Optional[str] = _env(
        "GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_API_KEY"
    )
    gemini_model: str = _env("GEMINI_MODEL", default="gemini-2.5-flash") or "gemini-2.5-flash"

    openrouter_api_key: Optional[str] = _env("OPENROUTER_API_KEY")
    openrouter_model: str = (
        _env("OPENROUTER_MODEL", default="openai/gpt-4o-mini") or "openai/gpt-4o-mini"
    )

    groq_api_key: Optional[str] = _env("GROQ_API_KEY")
    groq_model: str = (
        _env("GROQ_MODEL", default="llama-3.3-70b-versatile")
        or "llama-3.3-70b-versatile"
    )

    ollama_base_url: str = (
        _env("OLLAMA_BASE_URL", default="http://127.0.0.1:11434")
        or "http://127.0.0.1:11434"
    ).rstrip("/")
    ollama_model: str = _env("OLLAMA_MODEL", default="llama3.1") or "llama3.1"
    ollama_enabled: bool = _env_bool("JARVIS_OLLAMA_ENABLED", True)

    request_timeout: float = _env_float("JARVIS_REQUEST_TIMEOUT", 75.0)

    # --- GitHub / auto-shorts-clipper
    github_token: Optional[str] = _env("GITHUB_TOKEN", "GH_TOKEN")
    github_repo: str = (
        _env("JARVIS_GITHUB_REPO", default="itsandeepbro/auto-shorts-clipper")
        or "itsandeepbro/auto-shorts-clipper"
    )
    github_workflow: str = (
        _env("JARVIS_GITHUB_WORKFLOW", default="sk_clipz.yml") or "sk_clipz.yml"
    )
    github_api: str = "https://api.github.com"

    # --- OpenCode delegation
    opencode_bin: str = _env("JARVIS_OPENCODE_BIN", default="opencode") or "opencode"
    opencode_timeout: int = _env_int("JARVIS_OPENCODE_TIMEOUT", 900)
    opencode_auto_approve: bool = _env_bool("JARVIS_OPENCODE_AUTO", True)
    opencode_model: Optional[str] = _env("JARVIS_OPENCODE_MODEL")
    opencode_agent: Optional[str] = _env("JARVIS_OPENCODE_AGENT")
    workspace_roots: List[Path] = field(
        default_factory=lambda: _path_list(
            _env(
                "JARVIS_WORKSPACES",
                default=(
                    f"{PROJECT_ROOT}{os.pathsep}"
                    f"{Path.home() / 'storage/shared/AntigemProjects'}{os.pathsep}"
                    f"{Path.home() / '.gemini/antigravity-cli/scratch'}"
                ),
            )
            or str(PROJECT_ROOT)
        )
    )

    # --- scheduler / briefing
    briefing_enabled: bool = _env_bool("JARVIS_BRIEFING_ENABLED", True)
    briefing_hour: int = _env_int("JARVIS_BRIEFING_HOUR", 7)
    briefing_minute: int = _env_int("JARVIS_BRIEFING_MINUTE", 30)
    briefing_news_query: str = (
        _env(
            "JARVIS_BRIEFING_NEWS_QUERY",
            default="artificial intelligence and technology news today",
        )
        or "artificial intelligence and technology news today"
    )
    timezone_name: str = _env("JARVIS_TIMEZONE", default="Asia/Kolkata") or "Asia/Kolkata"
    scheduler_tick: int = _env_int("JARVIS_SCHEDULER_TICK", 30)

    @property
    def timezone(self):
        try:
            return ZoneInfo(self.timezone_name)
        except Exception:
            return None  # datetime's local timezone

    def providers_configured(self) -> dict:
        return {
            "gemini": bool(self.gemini_api_key),
            "openrouter": bool(self.openrouter_api_key),
            "groq": bool(self.groq_api_key),
            "ollama": self.ollama_enabled,
        }


CONFIG = Config()
