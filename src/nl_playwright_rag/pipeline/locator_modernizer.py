from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rich.console import Console

from ..utils.fs import ensure_dir, read_json, write_json
from .contract import load_contract
from .locator_apply import apply_inspector_locators
from .module_utils import filter_contract_for_module, normalize_module_name

console = Console()

CATALOG_VERSION = "2.0-playwright-native-locator-modernizer"


def seed_playwright_locators(
    workspace: str | Path,
    output_dir: str | Path,
    *,
    module: str | None = None,
    apply: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    """Create Playwright-native locator seeds from the migration contract.

    Important: this does not translate Java/Selenium locators into TS.  It uses
    the old locator names/values only as weak semantic evidence, then creates
    Playwright-native expressions such as getByRole/getByLabel/getByTestId.
    The authenticated crawler / inspector can later verify and replace these
    seeds with exact live-DOM locators.
    """
    workspace = Path(workspace)
    output_dir = Path(output_dir)
    contract = filter_contract_for_module(load_contract(workspace), module)
    catalog_path = output_dir / "locator-catalog" / "locator-catalog.json"
    ensure_dir(catalog_path.parent)

    if catalog_path.exists():
        catalog = read_json(catalog_path)
    else:
        catalog = {"version": CATALOG_VERSION, "pages": {}}
    catalog["version"] = CATALOG_VERSION
    catalog.setdefault("pages", {})

    created = 0
    preserved = 0
    pages_updated: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc).isoformat()

    for page in contract.get("pages", []) or []:
        page_class = str(page.get("targetClass") or "")
        target_file = str(page.get("targetFile") or "")
        if not page_class or not target_file:
            continue
        page_bucket = catalog["pages"].setdefault(page_class, {
            "sourceFile": page.get("sourceFile"),
            "targetFile": target_file,
            "url": "",
            "locators": {},
        })
        page_bucket["targetFile"] = target_file
        page_bucket["sourceFile"] = page.get("sourceFile")
        locators = page_bucket.setdefault("locators", {})

        targets = build_targets(page)
        page_created = 0
        for target in targets:
            name = target["name"]
            existing = locators.get(name)
            if existing and existing.get("expression") and not force:
                preserved += 1
                continue
            expression, note, confidence = playwright_expression_for_target(target)
            locators[name] = {
                "expression": expression,
                "source": "modernized",
                "count": None,
                "confidence": confidence,
                "note": note,
                "updatedAt": now,
                "candidates": candidate_expressions_for_target(target),
            }
            created += 1
            page_created += 1
        if page_created:
            pages_updated.append({"pageClass": page_class, "targetFile": target_file, "locatorSeeds": page_created})

    write_json(catalog_path, catalog)
    report = {
        "status": "seeded",
        "module": normalize_module_name(module) if module else None,
        "catalog": str(catalog_path),
        "createdOrUpdated": created,
        "preservedExisting": preserved,
        "pages": pages_updated,
        "appliedToPageFiles": False,
        "rule": "Old locator metadata is treated as semantic evidence only. Generated TS uses Playwright-native locator APIs.",
    }

    if apply:
        apply_report = apply_inspector_locators(output_dir)
        report["appliedToPageFiles"] = True
        report["applyReport"] = apply_report

    write_json(output_dir / "locator-catalog" / "locator-modernization-report.json", report)
    return report


def build_targets(page: dict[str, Any]) -> list[dict[str, Any]]:
    by_name: dict[str, dict[str, Any]] = {}
    for locator in page.get("locators", []) or []:
        name = str(locator.get("name") or "").strip()
        if not name:
            continue
        by_name[name] = {
            "name": name,
            "locator": locator,
            "methodHints": [],
            "summary": "",
        }

    for method in page.get("sourceMethods", []) or []:
        method_name = str(method.get("targetName") or method.get("sourceName") or "")
        if not method_name:
            continue
        used = [str(x) for x in method.get("locatorsUsed", []) or []]
        for locator_name in used:
            if locator_name in by_name:
                by_name[locator_name].setdefault("methodHints", []).append(method_name)
        if not used and not is_low_value_method(method_name):
            inferred = infer_locator_name(method_name)
            by_name.setdefault(inferred, {
                "name": inferred,
                "locator": {},
                "methodHints": [method_name],
                "summary": str(method.get("summary") or ""),
            })

    return [by_name[key] for key in sorted(by_name)]


def is_low_value_method(name: str) -> bool:
    return bool(re.match(r"^(open|performAction|get[A-Z]?|set[A-Z]?|is[A-Z]?|wait[A-Z]?)", name or ""))


def infer_locator_name(method_name: str) -> str:
    cleaned = re.sub(r"^(click|tap|press|choose|select|enter|fill|type|set|verify|assert|check|get)", "", method_name, flags=re.I)
    cleaned = cleaned[:1].lower() + cleaned[1:] if cleaned else ""
    if re.search(r"click|submit|button|login|save|add|remove|continue|next|back|cancel|search", method_name, re.I):
        return cleaned if re.search(r"button|link", cleaned, re.I) else f"{cleaned or method_name}Button"
    if re.search(r"enter|fill|type|input|set", method_name, re.I):
        return cleaned if re.search(r"input|field|textbox", cleaned, re.I) else f"{cleaned or method_name}Input"
    if re.search(r"verify|assert|check|message|title|error|success|text", method_name, re.I):
        return cleaned if cleaned else f"{method_name}Text"
    return cleaned or f"{method_name}Target"


def playwright_expression_for_target(target: dict[str, Any]) -> tuple[str, str, float]:
    candidates = candidate_expressions_for_target(target)
    if not candidates:
        phrase = phrase_for_target(target)
        return f"this.page.getByText(/{regex_escape(phrase)}/i).first()", "generic visible text seed", 0.45
    # Seed with a small Playwright-native fallback chain. Inspector/crawler can
    # later replace this with the unique best live-DOM locator.
    primary = candidates[0]
    if len(candidates) == 1:
        return primary, "single Playwright-native locator seed", confidence_for_expression(primary, target)
    chain = primary
    for candidate in candidates[1:4]:
        chain = f"{chain}.or({to_locator_argument(candidate)})"
    return f"{chain}.first()", "Playwright-native locator seed chain; verify with inspector/crawler", min(0.86, confidence_for_expression(primary, target) + 0.05)


def candidate_expressions_for_target(target: dict[str, Any]) -> list[str]:
    phrase = phrase_for_target(target)
    rx = regex_escape(phrase)
    test_id = test_id_for_target(target)
    loc = target.get("locator") or {}
    how = str(loc.get("how") or "").strip()
    value = str(loc.get("value") or "").strip()
    context = f"{target.get('name','')} {' '.join(target.get('methodHints') or [])} {how} {value}"

    out: list[str] = []
    if re.search(r"checkbox|checkBox|chk", context, re.I):
        out.append(f"this.page.getByRole('checkbox', {{ name: /{rx}/i }})")
    if re.search(r"radio", context, re.I):
        out.append(f"this.page.getByRole('radio', {{ name: /{rx}/i }})")
    if re.search(r"select|dropdown|combo|listbox", context, re.I):
        out.append(f"this.page.getByRole('combobox', {{ name: /{rx}/i }})")
    if how in {"linkText", "partialLinkText"} or re.search(r"link|menu|navigate", context, re.I):
        link_text = value or phrase
        out.append(f"this.page.getByRole('link', {{ name: /{regex_escape(link_text)}/i }})")
    if re.search(r"button|btn|submit|login|signin|save|add|remove|continue|next|back|cancel|search|logout|signout|close", context, re.I):
        out.append(f"this.page.getByRole('button', {{ name: /{rx}/i }})")
    if re.search(r"input|field|textbox|txt|username|userName|password|email|search|phone|date|amount|name|enter|fill|type|set", context, re.I):
        out.append(f"this.page.getByLabel(/{rx}/i)")
        out.append(f"this.page.getByPlaceholder(/{rx}/i)")
    if test_id:
        out.append(f"this.page.getByTestId('{ts_string(test_id)}')")
    if re.search(r"message|title|label|badge|count|error|success|heading|text|verify|assert|check|displayed", context, re.I):
        if re.search(r"heading|title", context, re.I):
            out.append(f"this.page.getByRole('heading', {{ name: /{rx}/i }})")
        out.append(f"this.page.getByText(/{rx}/i)")
    if not out:
        out.extend([
            f"this.page.getByRole('button', {{ name: /{rx}/i }})",
            f"this.page.getByLabel(/{rx}/i)",
            f"this.page.getByText(/{rx}/i)",
        ])
    return unique(out)


def to_locator_argument(expression: str) -> str:
    text = expression.strip()
    return re.sub(r"^this\.page\.", "this.page.", text)


def confidence_for_expression(expression: str, target: dict[str, Any]) -> float:
    if "getByRole" in expression:
        return 0.81
    if "getByLabel" in expression:
        return 0.79
    if "getByPlaceholder" in expression:
        return 0.73
    if "getByTestId" in expression:
        return 0.76
    if "getByText" in expression:
        return 0.66
    return 0.50


def phrase_for_target(target: dict[str, Any]) -> str:
    loc = target.get("locator") or {}
    name = str(target.get("name") or "").strip()
    value = clean_locator_value(str(loc.get("value") or ""))
    if str(loc.get("how") or "") in {"linkText", "partialLinkText"} and value:
        return value
    name_words = split_words(name)
    if name_words:
        return " ".join(unique(name_words)[:3])
    words: list[str] = []
    for item in target.get("methodHints", []):
        words.extend(split_words(str(item)))
    if value and not looks_structural(value):
        words.extend(split_words(value))
    cleaned = " ".join(unique(words)[:4]).strip()
    return cleaned or humanize(name) or "target"


def test_id_for_target(target: dict[str, Any]) -> str:
    loc = target.get("locator") or {}
    raw = " ".join(str(loc.get(k) or "") for k in ("value", "raw"))
    extracted = extract_data_test(raw)
    if extracted:
        return extracted
    how = str(loc.get("how") or "")
    value = clean_locator_value(str(loc.get("value") or ""))
    if how in {"id", "name"} and value and re.search(r"test|data|qa|automation|e2e", value, re.I):
        return value
    return to_test_id(str(target.get("name") or ""))


def extract_data_test(value: str) -> str:
    patterns = [
        r"data-(?:testid|test|pw|qa)\s*=\s*['\"]([^'\"]+)['\"]",
        r"\[data-(?:testid|test|pw|qa)\s*=\s*['\"]([^'\"]+)['\"]\]",
        r"@data-(?:testid|test|pw|qa)\s*=\s*['\"]([^'\"]+)['\"]",
    ]
    for pattern in patterns:
        m = re.search(pattern, value, flags=re.I)
        if m:
            return m.group(1).strip()
    return ""


def clean_locator_value(value: str) -> str:
    value = re.sub(r"^xpath=", "", value, flags=re.I).strip()
    value = re.sub(r"^css=", "", value, flags=re.I).strip()
    value = re.sub(r"[#.\[\]'\"=:_/\\]+", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value


def looks_structural(value: str) -> bool:
    return bool(re.search(r"//|/html|\[\d+\]|>|\.|#|@|\(|\)|::", value))


def split_words(value: str) -> list[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", value)
    text = re.sub(r"[^A-Za-z0-9]+", " ", text)
    stop = {"input", "button", "field", "text", "page", "locator", "element", "btn", "txt", "link", "label", "enter", "click", "tap", "press", "get", "set", "fill", "type", "verify", "assert", "check", "perform", "action"}
    return [w.lower() for w in text.split() if len(w) > 1 and w.lower() not in stop]


def humanize(value: str) -> str:
    return " ".join(split_words(value)).strip()


def to_test_id(value: str) -> str:
    words = split_words(value)
    return "-".join(words) if words else "target"


def regex_escape(value: str) -> str:
    text = value or "target"
    return re.escape(text).replace("/", r"\/")


def ts_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out
