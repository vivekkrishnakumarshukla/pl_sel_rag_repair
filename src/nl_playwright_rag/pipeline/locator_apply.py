from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from rich.console import Console

from ..utils.fs import read_json

console = Console()


def apply_inspector_locators(output_dir: str | Path) -> dict[str, Any]:
    """Apply locator-catalog entries directly into src/pages/*.ts."""
    output_dir = Path(output_dir)
    catalog_path = output_dir / "locator-catalog" / "locator-catalog.json"
    contract_path = output_dir / "source-map" / "migration-contract.json"
    if not catalog_path.exists():
        raise FileNotFoundError(f"Missing locator catalog: {catalog_path}")
    if not contract_path.exists():
        raise FileNotFoundError(f"Missing migration contract: {contract_path}")

    catalog = read_json(catalog_path)
    contract = read_json(contract_path)
    page_file_by_class = {p.get("targetClass"): p.get("targetFile") for p in contract.get("pages", []) or []}
    updated: list[dict[str, Any]] = []

    for page_class, page_catalog in (catalog.get("pages") or {}).items():
        rel = page_catalog.get("targetFile") or page_file_by_class.get(page_class)
        if not rel:
            continue
        path = output_dir / rel
        if not path.exists():
            continue
        entries = [(name, entry) for name, entry in (page_catalog.get("locators") or {}).items() if entry.get("expression")]
        if not entries:
            continue
        text = path.read_text(encoding="utf-8")
        text = ensure_locator_import(text)
        text = ensure_inspector_blocks(text, str(page_class))
        text = replace_switch_cases(text, entries)
        text = replace_getters(text, entries)
        path.write_text(text, encoding="utf-8")
        updated.append({"pageClass": page_class, "targetFile": rel, "locatorCount": len(entries)})

    report = {"status": "applied", "updatedPages": updated, "pageLocatorLocation": "src/pages/*.ts"}
    console.print(report)
    return report


def ensure_locator_import(text: str) -> str:
    if "import { Locator, Page }" in text or "import { Page, Locator }" in text:
        return text
    return text.replace("import { Page } from '@playwright/test';", "import { Locator, Page } from '@playwright/test';")


def ensure_inspector_blocks(text: str, page_class: str) -> str:
    if "INSPECTOR_LOCATORS_START" in text and "INSPECTOR_GETTERS_START" in text:
        return text
    insert = """
  private inspectedLocator(locatorKey: string): Locator | undefined {
    switch (locatorKey) {
      // INSPECTOR_LOCATORS_START
      // INSPECTOR_LOCATORS_END
      default:
        return undefined;
    }
  }

  // INSPECTOR_GETTERS_START
  // INSPECTOR_GETTERS_END
"""
    last_brace = text.rfind("\n}")
    if last_brace == -1:
        raise RuntimeError(f"Cannot find end of class {page_class}")
    return text[:last_brace] + insert + text[last_brace:]


def replace_switch_cases(text: str, entries: list[tuple[str, dict[str, Any]]]) -> str:
    cases = "\n".join(
        f"      case '{escape_ts(name)}':\n        return {to_this_page_expression(str(entry.get('expression')))};"
        for name, entry in entries
    )
    return re.sub(
        r"      // INSPECTOR_LOCATORS_START[\s\S]*?      // INSPECTOR_LOCATORS_END",
        f"      // INSPECTOR_LOCATORS_START\n{cases}\n      // INSPECTOR_LOCATORS_END",
        text,
    )


def replace_getters(text: str, entries: list[tuple[str, dict[str, Any]]]) -> str:
    method_names = set(re.findall(r"\basync\s+([A-Za-z_$][\w$]*)\s*\(", text))
    getter_blocks = []
    for name, _ in entries:
        getter_name = to_identifier(name)
        if getter_name in method_names:
            getter_name = to_identifier(f"{getter_name}Locator")
        getter_blocks.append(
            f"  get {getter_name}(): Locator {{\n"
            f"    const locator = this.inspectedLocator('{escape_ts(name)}');\n"
            f"    if (!locator) throw new Error('Locator not configured: {escape_ts(name)}');\n"
            f"    return locator;\n"
            f"  }}"
        )
    getters = "\n\n".join(getter_blocks)
    return re.sub(
        r"  // INSPECTOR_GETTERS_START[\s\S]*?  // INSPECTOR_GETTERS_END",
        f"  // INSPECTOR_GETTERS_START\n{getters}\n  // INSPECTOR_GETTERS_END",
        text,
    )


def to_this_page_expression(expression: str) -> str:
    text = expression.strip()
    text = re.sub(r"^await\s+", "", text).rstrip(";")
    text = re.sub(r"^page\.", "this.page.", text)
    text = re.sub(r"^this\.page\.", "this.page.", text)
    return text


def to_identifier(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_$]", "_", value)
    if not re.match(r"^[A-Za-z_$]", cleaned):
        cleaned = f"locator_{cleaned}"
    return cleaned or "locator"


def escape_ts(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("'", "\\'")
