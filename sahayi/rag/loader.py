"""Read markdown documents with a small front-matter block (title, updated, audience)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class Doc:
    id: str
    title: str
    updated: str
    audience: str      # public: customers may see it. staff: internal only.
    path: str
    body: str


def parse(path: Path) -> Doc:
    raw = path.read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    body = raw
    if raw.startswith("---\n"):
        end = raw.find("\n---\n", 4)
        if end != -1:
            for line in raw[4:end].splitlines():
                key, _, value = line.partition(":")
                meta[key.strip()] = value.strip()
            body = raw[end + 5:]
    audience = meta.get("audience", "public")
    if audience not in ("public", "staff"):
        raise ValueError(f"{path.name}: audience must be public or staff, got {audience!r}")
    return Doc(id=path.stem, title=meta.get("title", path.stem.replace("-", " ").title()), updated=meta.get("updated", ""),
               audience=audience, path=path.name, body=body.strip())


def load_dir(kb_dir: Path) -> list[Doc]:
    return [parse(p) for p in sorted(kb_dir.glob("*.md"))]
