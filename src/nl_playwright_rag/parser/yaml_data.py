from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from ..pipeline.module_utils import infer_module_from_relpath


def scan_yaml_files(root: str | Path) -> list[dict]:
    root = Path(root)
    chunks: list[dict] = []
    for path in sorted(list(root.rglob("*.yaml")) + list(root.rglob("*.yml"))):
        rel = str(path.relative_to(root)).replace("\\", "/")
        text = path.read_text(encoding="utf-8", errors="ignore")
        try:
            data = yaml.safe_load(text) or {}
        except Exception as exc:
            data = {"__parse_error__": str(exc), "__raw__": text}
        chunks.append({
            "id": f"yaml::{rel}",
            "kind": "yaml_data_file",
            "file": rel,
            "className": None,
            "methodName": None,
            "annotations": [],
            "summary": f"YAML test data file {rel} with top-level keys: {list(data.keys()) if isinstance(data, dict) else type(data).__name__}",
            "text": text,
            "metadata": {"data": data, "module": infer_module_from_relpath(rel, None, "yaml_data_file")},
        })
    return chunks


def merge_yaml_data(chunks: list[dict]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for chunk in chunks:
        if chunk.get("kind") != "yaml_data_file":
            continue
        file_key = Path(chunk.get("file", "data")).stem
        data = chunk.get("metadata", {}).get("data", {})
        if isinstance(data, dict):
            for key, value in data.items():
                if key in merged:
                    merged[f"{file_key}_{key}"] = value
                else:
                    merged[key] = value
        else:
            merged[file_key] = data
    return merged
