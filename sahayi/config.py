"""Settings from environment variables, with an optional .env file in the project folder."""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IST = timezone(timedelta(hours=5, minutes=30))


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    db_path: Path
    kb_dir: Path
    api_key: str
    model: str
    embedder: str            # hash | sentence-transformers | voyage
    staff_key: str
    today: date
    port: int
    shop_name: str = "Nadan Pantry"
    max_steps: int = 6
    owner_key: str = "owner-demo"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3-flash-preview"

    @property
    def mode(self) -> str:
        """'claude' when an Anthropic key is set, else 'gemini' when a Gemini key is set, otherwise the scripted demo model."""
        if self.api_key:
            return "claude"
        return "gemini" if self.gemini_api_key else "demo"


def load_settings(**overrides) -> Settings:
    data_dir = Path(os.environ.get("SAHAYI_DATA_DIR", ROOT / "data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    today_text = os.environ.get("SAHAYI_TODAY", "")
    s = Settings(
        db_path=Path(os.environ.get("SAHAYI_DB", data_dir / "sahayi.sqlite")),
        kb_dir=Path(os.environ.get("SAHAYI_KB_DIR", ROOT / "sahayi" / "kb")),
        api_key=os.environ.get("ANTHROPIC_API_KEY", ""),
        model=os.environ.get("SAHAYI_MODEL", "claude-sonnet-5-5"),
        embedder=os.environ.get("SAHAYI_EMBEDDER", "hash"),
        staff_key=os.environ.get("SAHAYI_STAFF_KEY", "staff-demo"),
        today=date.fromisoformat(today_text) if today_text else datetime.now(IST).date(),
        port=int(os.environ.get("PORT", "8000")),
        owner_key=os.environ.get("SAHAYI_OWNER_KEY", "owner-demo"),
        gemini_api_key=os.environ.get("GEMINI_API_KEY", ""),
        gemini_model=os.environ.get("GEMINI_MODEL", "gemini-3-flash-preview"),
    )
    return replace(s, **overrides) if overrides else s
