from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

GENERIC_PARTS = {
    "src", "main", "test", "tests", "java", "resources", "resource",
    "page", "pages", "pageobject", "pageobjects", "objects", "object",
    "screen", "screens", "ui", "ui_base", "base", "core", "common",
    "commons", "framework", "fw", "support", "supports", "helper", "helpers",
    "util", "utils", "utility", "utilities", "config", "configs", "configuration",
    "data", "testdata", "test-data", "yaml", "yml", "api", "db", "database",
}
PACKAGE_PREFIX_PARTS = {
    "com", "org", "net", "io", "in", "co", "uk", "qa", "automation", "testautomation", "company",
    "demo", "app", "apps", "application", "project", "product",
}
ROOT_MODULE = "root"
SHARED_MODULES = {"shared", "common", "core", "support", "framework", "base", "ui-base", "api", "db", "database", ROOT_MODULE}


def normalize_module_name(value: object | None) -> str:
    text = str(value or "").strip()
    if not text:
        return ROOT_MODULE
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", text)
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return text or ROOT_MODULE


def module_display_name(module: object | None) -> str:
    module_name = normalize_module_name(module)
    if module_name == ROOT_MODULE:
        return "Root"
    return " ".join(part.capitalize() for part in module_name.split("-"))


def infer_module_from_relpath(rel_path: str, class_name: str | None = None, kind: str | None = None) -> str:
    """Infer a useful business module from a real-world Java/YAML path.

    This is intentionally best-effort. It prefers explicit folder structure such as
    tests/orders/OrderTest.java or src/pages/login/LoginPage.java, then falls back
    to class names like LoginJourneyTest -> login-journey.
    """
    rel = str(rel_path or "").replace("\\", "/")
    parts = [p for p in Path(rel).parts if p and p not in {".", ".."}]
    lower_parts = [p.lower() for p in parts]

    # Prefer the folder immediately after a test grouping directory.
    for marker in ("tests", "test", "e2e", "regression", "smoke", "modules", "features"):
        if marker in lower_parts:
            idx = lower_parts.index(marker)
            for candidate in parts[idx + 1 : -1]:
                normalized = normalize_module_name(candidate)
                if normalized not in GENERIC_PARTS and normalized not in PACKAGE_PREFIX_PARTS:
                    return normalized

    # Prefer folders adjacent to page/screen roots.
    for marker in ("pages", "page", "pageobjects", "pageobject", "screens", "screen"):
        if marker in lower_parts:
            idx = lower_parts.index(marker)
            for candidate in parts[idx + 1 : -1]:
                normalized = normalize_module_name(candidate)
                if normalized not in GENERIC_PARTS and normalized not in PACKAGE_PREFIX_PARTS:
                    return normalized
            for candidate in reversed(parts[:idx]):
                normalized = normalize_module_name(candidate)
                if normalized not in GENERIC_PARTS and normalized not in PACKAGE_PREFIX_PARTS:
                    return normalized

    # If there is a meaningful folder after src/main/java package prefixes, use it.
    for candidate in parts[:-1]:
        normalized = normalize_module_name(candidate)
        if normalized not in GENERIC_PARTS and normalized not in PACKAGE_PREFIX_PARTS:
            return normalized

    # Fallback to class/file name, preserving enough detail for module filtering.
    stem = Path(rel).stem
    base = class_name or stem
    base = re.sub(r"(Test|Tests|IT|E2E|Page|Screen|View|Steps|StepDef|StepDefinitions)$", "", base)
    normalized_base = normalize_module_name(base)
    if normalized_base and normalized_base != ROOT_MODULE:
        return normalized_base
    if kind in {"support_file", "support_method"}:
        return "support"
    return ROOT_MODULE


def chunk_module(chunk: dict[str, Any]) -> str:
    metadata = chunk.get("metadata", {}) if isinstance(chunk.get("metadata"), dict) else {}
    return normalize_module_name(metadata.get("module") or chunk.get("module") or infer_module_from_relpath(str(chunk.get("file") or ""), chunk.get("className"), chunk.get("kind")))


def module_matches(candidate: object | None, requested: object | None) -> bool:
    if requested is None or str(requested).strip() == "":
        return True
    return normalize_module_name(candidate) == normalize_module_name(requested)


def contract_modules(contract: dict[str, Any]) -> list[dict[str, Any]]:
    modules: dict[str, dict[str, Any]] = {}
    specs_by_module: dict[str, set[str]] = {}
    for test in contract.get("tests", []) or []:
        name = normalize_module_name(test.get("module"))
        item = modules.setdefault(name, {"module": name, "displayName": module_display_name(name), "testCount": 0, "pageCount": 0, "specCount": 0, "functionalTestcaseCount": 0})
        item["testCount"] += 1
        item["functionalTestcaseCount"] += 1
        specs_by_module.setdefault(name, set()).add(str(test.get("targetSpec") or ""))
    for name, specs in specs_by_module.items():
        if name in modules:
            modules[name]["specCount"] = len({s for s in specs if s})
    for page in contract.get("pages", []) or []:
        name = normalize_module_name(page.get("module"))
        item = modules.setdefault(name, {"module": name, "displayName": module_display_name(name), "testCount": 0, "pageCount": 0, "specCount": 0, "functionalTestcaseCount": 0})
        item["pageCount"] += 1
    return sorted(modules.values(), key=lambda item: (item["module"] == ROOT_MODULE, item["module"]))


def assert_module_exists(contract: dict[str, Any], module: object | None) -> str:
    module_name = normalize_module_name(module)
    available = {m["module"] for m in contract_modules(contract)}
    if module_name not in available:
        available_text = ", ".join(sorted(available)) or "<none>"
        raise ValueError(f"Module '{module_name}' was not found in the migration contract. Available modules: {available_text}")
    return module_name


def filter_contract_for_module(contract: dict[str, Any], module: object | None) -> dict[str, Any]:
    if module is None or str(module).strip() == "":
        return contract
    module_name = assert_module_exists(contract, module)
    filtered = copy.deepcopy(contract)
    tests = [t for t in contract.get("tests", []) or [] if module_matches(t.get("module"), module_name)]

    needed_page_classes: set[str] = set()
    needed_page_files: set[str] = set()
    for test in tests:
        for called in test.get("calledPageMethods", []) or []:
            if called.get("targetPage"):
                needed_page_classes.add(str(called.get("targetPage")))
            if called.get("targetFile"):
                needed_page_files.add(str(called.get("targetFile")))

    pages: list[dict[str, Any]] = []
    for page in contract.get("pages", []) or []:
        page_module = normalize_module_name(page.get("module"))
        target_class = str(page.get("targetClass") or "")
        target_file = str(page.get("targetFile") or "")
        if page_module == module_name or target_class in needed_page_classes or target_file in needed_page_files or page_module in SHARED_MODULES:
            pages.append(copy.deepcopy(page))

    filtered["pages"] = pages
    filtered["tests"] = copy.deepcopy(tests)
    filtered["moduleFilter"] = module_name
    filtered["modules"] = contract_modules(filtered)
    filtered["counts"] = {
        **(filtered.get("counts") or {}),
        "pageFiles": len(pages),
        "testMethods": len(tests),
        "moduleFiltered": True,
    }
    filtered["rules"] = list(filtered.get("rules", [])) + [
        f"Module filter is active: only source tests belonging to module '{module_name}' should produce NL and Playwright spec outputs."
    ]
    return filtered



def normalize_source_file(value: object | None) -> str:
    """Normalize a user supplied Java file path for matching against contract/chunk rel paths."""
    text = str(value or "").strip().replace('\\', '/')
    text = re.sub(r"^\./+", "", text)
    # Keep relative semantics. Absolute paths are matched by suffix against scanned relative files.
    text = re.sub(r"/+", "/", text)
    return text.strip('/')


def source_file_matches(candidate: object | None, requested: object | None) -> bool:
    """Return True if a scanned relative source file matches a requested path.

    Supports exact relative path, suffix path, and basename matching. Basename matching may
    intentionally match multiple files when duplicate Java class names exist; users can pass
    a longer relative path to disambiguate.
    """
    cand = normalize_source_file(candidate)
    req = normalize_source_file(requested)
    if not cand or not req:
        return False
    if cand == req:
        return True
    if cand.endswith('/' + req) or req.endswith('/' + cand):
        return True
    return Path(cand).name.lower() == Path(req).name.lower()


def source_files_match(candidate: object | None, requested_files: list[str] | tuple[str, ...] | set[str] | None) -> bool:
    if not requested_files:
        return True
    return any(source_file_matches(candidate, item) for item in requested_files)


def java_file_bucket_name(source_file: object | None) -> str:
    """Stable folder name for file-scoped outputs/reports."""
    rel = normalize_source_file(source_file)
    if not rel:
        return ROOT_MODULE
    stem = re.sub(r"[^A-Za-z0-9]+", "-", rel.replace('.java', '')).strip('-').lower()
    return stem or ROOT_MODULE


def filter_contract_for_source_files(contract: dict[str, Any], source_files: list[str] | None) -> dict[str, Any]:
    """Filter the strict contract to source Java test files.

    This is deliberately file-oriented, not module-oriented. It selects tests whose
    sourceFile matches one of the requested Java files, then keeps only referenced
    pages plus shared/support pages needed by those tests.
    """
    if not source_files:
        return contract
    requested = [normalize_source_file(item) for item in source_files if str(item).strip()]
    filtered = copy.deepcopy(contract)
    tests = [t for t in contract.get('tests', []) or [] if source_files_match(t.get('sourceFile'), requested)]

    needed_page_classes: set[str] = set()
    needed_page_files: set[str] = set()
    for test in tests:
        for called in test.get('calledPageMethods', []) or []:
            if called.get('targetPage'):
                needed_page_classes.add(str(called.get('targetPage')))
            if called.get('targetFile'):
                needed_page_files.add(str(called.get('targetFile')))

    pages: list[dict[str, Any]] = []
    for page in contract.get('pages', []) or []:
        target_class = str(page.get('targetClass') or '')
        target_file = str(page.get('targetFile') or '')
        page_module = normalize_module_name(page.get('module'))
        if (source_files_match(page.get('sourceFile'), requested)
                or target_class in needed_page_classes
                or target_file in needed_page_files
                or page_module in SHARED_MODULES):
            pages.append(copy.deepcopy(page))

    filtered['pages'] = pages
    filtered['tests'] = copy.deepcopy(tests)
    filtered['sourceFileFilter'] = requested
    filtered['modules'] = contract_modules(filtered)
    filtered['counts'] = {
        **(filtered.get('counts') or {}),
        'pageFiles': len(pages),
        'testMethods': len(tests),
        'sourceFileFiltered': True,
    }
    filtered['rules'] = list(filtered.get('rules', [])) + [
        'Source-file filter is active: only source tests from the requested Java file(s) should produce NL and Playwright spec outputs.'
    ]
    return filtered

def flow_module(flow: dict[str, Any]) -> str:
    return normalize_module_name(flow.get("module") or flow.get("sourceModule"))
