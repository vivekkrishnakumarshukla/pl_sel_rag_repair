from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable


def ensure_dir(path: str | Path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def write_json(path: str | Path, data: Any) -> None:
    p = Path(path)
    ensure_dir(p.parent)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def append_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> None:
    p = Path(path)
    ensure_dir(p.parent)
    with p.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def safe_name(value: str, fallback: str = "Generated") -> str:
    value = re.sub(r"[^A-Za-z0-9_ -]", " ", value or "")
    value = re.sub(r"\s+", " ", value).strip()
    if not value:
        return fallback
    parts = re.split(r"[ _-]+", value)
    return "".join(part[:1].upper() + part[1:] for part in parts if part)


def camel_name(value: str, fallback: str = "generated") -> str:
    pascal = safe_name(value, fallback=fallback.capitalize())
    return pascal[:1].lower() + pascal[1:] if pascal else fallback


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    i = 2
    while True:
        candidate = path.with_name(f"{stem}_{i}{suffix}")
        if not candidate.exists():
            return candidate
        i += 1
