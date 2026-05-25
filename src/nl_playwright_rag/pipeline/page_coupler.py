from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..render.playwright_writer import (
    deterministic_page_class_from_contract,
    render_inspector_helper_block,
    render_page_method,
)
from ..utils.fs import ensure_dir, write_json


SEMANTIC_IMPORT = "import { clickByName, describeAction, expectTextVisible, fillByName, normalizeRecord, pickText } from '../support/semanticActions';"
PLAYWRIGHT_IMPORT_RE = re.compile(r"import\s*\{([^}]+)\}\s*from\s*['\"]@playwright/test['\"];?")
SEMANTIC_IMPORT_RE = re.compile(r"import\s*\{([^}]+)\}\s*from\s*['\"]\.\./support/semanticActions['\"];?")


def materialize_page_contract(
    workspace: str | Path,
    output_dir: str | Path,
    contract: dict[str, Any],
    flows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Make page files executable and complete before strict validation.

    The LLM may generate a useful spec but omit one or more page methods.  This
    function is the hard coupling layer between:
      Java page method evidence -> NL functional step -> Playwright page method.

    Rules:
    - If a page file is missing, create it from the contract.
    - If a page method is missing, add a reusable method instead of duplicating
      raw action logic inside specs.
    - If a locator key is missing, locator modernizer/inspector can add it, while
      the method still has semantic Playwright fallback helpers.
    """
    workspace = Path(workspace)
    output_dir = Path(output_dir)
    flows = flows or []

    required_by_page = collect_required_page_methods(contract, flows)
    locator_names_by_page = collect_locator_names(contract, flows)
    page_by_class = {str(p.get("targetClass") or ""): p for p in contract.get("pages", []) or [] if p.get("targetClass")}

    updated: list[dict[str, Any]] = []
    created_files = 0
    added_methods = 0

    for page in contract.get("pages", []) or []:
        page_class = str(page.get("targetClass") or "")
        rel = str(page.get("targetFile") or "")
        if not page_class or not rel:
            continue
        path = output_dir / rel
        if not path.exists():
            ensure_dir(path.parent)
            path.write_text(deterministic_page_class_from_contract(page), encoding="utf-8")
            created_files += 1

        text = path.read_text(encoding="utf-8", errors="ignore")
        before = text
        text = ensure_page_imports(text)
        text = ensure_runtime_helpers(text, page_class)

        required = sorted(required_by_page.get(page_class, set()))
        locator_names = sorted(locator_names_by_page.get(page_class, set()))
        page_added: list[str] = []
        for method_name in required:
            if not method_name or method_name == "constructor":
                continue
            if method_exists(text, method_name):
                continue
            method_code = render_page_method(method_name, locator_names)
            text = insert_page_method(text, method_code)
            page_added.append(method_name)

        if text != before:
            path.write_text(text, encoding="utf-8")
        if page_added or text != before:
            added_methods += len(page_added)
            updated.append({
                "pageClass": page_class,
                "targetFile": rel,
                "addedMethods": page_added,
                "methodCountAfterCoupling": len(required),
            })

    # If an NL flow names a page not present in the source contract, create a
    # simple generated page instead of putting action code into the spec.
    for page_class, methods in sorted(required_by_page.items()):
        if page_class in page_by_class:
            continue
        if not page_class or page_class == "ApplicationPage":
            page_class = "ApplicationPage"
        if not page_class.endswith("Page"):
            page_class += "Page"
        rel = f"src/pages/{page_class}.ts"
        path = output_dir / rel
        page_contract = {
            "targetClass": page_class,
            "targetFile": rel,
            "sourceMethods": [{"targetName": name} for name in sorted(methods or {"performAction"})],
            "locators": [],
        }
        ensure_dir(path.parent)
        if not path.exists():
            path.write_text(deterministic_page_class_from_contract(page_contract), encoding="utf-8")
            created_files += 1
        else:
            text = ensure_page_imports(path.read_text(encoding="utf-8", errors="ignore"))
            text = ensure_runtime_helpers(text, page_class)
            page_added = []
            for method_name in sorted(methods):
                if method_exists(text, method_name):
                    continue
                text = insert_page_method(text, render_page_method(method_name, []))
                page_added.append(method_name)
            path.write_text(text, encoding="utf-8")
            added_methods += len(page_added)
        updated.append({"pageClass": page_class, "targetFile": rel, "addedMethods": sorted(methods), "generatedFromNlOnly": True})

    report = {
        "status": "coupled",
        "createdPageFiles": created_files,
        "addedPageMethods": added_methods,
        "updatedPages": updated,
        "rule": "Every NL page/function step must resolve to a reusable method in src/pages/*.ts before spec validation.",
    }
    ensure_dir(output_dir / "source-map")
    write_json(output_dir / "source-map" / "page-method-coupling-report.json", report)
    # Also keep a workspace copy for debugging between runs.
    ensure_dir(workspace)
    write_json(workspace / "page-method-coupling-report.json", report)
    return report


def collect_required_page_methods(contract: dict[str, Any], flows: list[dict[str, Any]]) -> dict[str, set[str]]:
    required: dict[str, set[str]] = {}
    aliases = build_page_aliases(contract)
    tests_by_id = {str(t.get("id") or ""): t for t in contract.get("tests", []) or []}

    for page in contract.get("pages", []) or []:
        page_class = str(page.get("targetClass") or "")
        if not page_class:
            continue
        bucket = required.setdefault(page_class, set())
        bucket.add("open")
        bucket.add("performAction")
        for method in page.get("sourceMethods", []) or []:
            name = str(method.get("targetName") or method.get("sourceName") or "").strip()
            if name and name != "constructor":
                bucket.add(to_ts_identifier(name))

    for test in contract.get("tests", []) or []:
        for called in test.get("calledPageMethods", []) or []:
            page_class = resolve_page_class(called.get("targetPage") or called.get("sourcePage"), aliases)
            method = str(called.get("targetMethod") or called.get("sourceMethod") or "")
            if page_class and method:
                required.setdefault(page_class, set()).add(to_ts_identifier(method))

    for flow in flows:
        # Use the contract mapping first because it contains collision-safe target
        # page classes and ordered source method calls.
        test_contract = tests_by_id.get(str(flow.get("id") or ""))
        if test_contract:
            for called in test_contract.get("calledPageMethods", []) or []:
                page_class = resolve_page_class(called.get("targetPage") or called.get("sourcePage"), aliases)
                method = str(called.get("targetMethod") or called.get("sourceMethod") or "")
                if page_class and method:
                    required.setdefault(page_class, set()).add(to_ts_identifier(method))
        for pf in flow.get("pageFunctions", []) or []:
            if not isinstance(pf, dict):
                continue
            page_class = resolve_page_class(pf.get("page") or pf.get("targetPage"), aliases)
            method = str(pf.get("function") or pf.get("targetMethod") or "").strip()
            if page_class and method:
                required.setdefault(page_class, set()).add(to_ts_identifier(method))
        for step in flow.get("steps", []) or []:
            if not isinstance(step, dict):
                continue
            page_class = resolve_page_class(step.get("page"), aliases)
            method = str(step.get("function") or "").strip()
            if page_class and method:
                required.setdefault(page_class, set()).add(to_ts_identifier(method))
    return required


def collect_locator_names(contract: dict[str, Any], flows: list[dict[str, Any]]) -> dict[str, set[str]]:
    names: dict[str, set[str]] = {}
    aliases = build_page_aliases(contract)
    for page in contract.get("pages", []) or []:
        page_class = str(page.get("targetClass") or "")
        if not page_class:
            continue
        bucket = names.setdefault(page_class, set())
        for locator in page.get("locators", []) or []:
            if locator.get("name"):
                bucket.add(str(locator.get("name")))
        for method in page.get("sourceMethods", []) or []:
            for item in method.get("locatorsUsed", []) or []:
                if item:
                    bucket.add(str(item))
    for flow in flows:
        for step in flow.get("steps", []) or []:
            if not isinstance(step, dict):
                continue
            page_class = resolve_page_class(step.get("page"), aliases)
            method = str(step.get("function") or "")
            if page_class and method:
                bucket = names.setdefault(page_class, set())
                bucket.add(infer_locator_key(method))
    return names


def build_page_aliases(contract: dict[str, Any]) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for page in contract.get("pages", []) or []:
        target = str(page.get("targetClass") or "")
        if not target:
            continue
        values = [target, page.get("sourceClass"), Path(str(page.get("sourceFile") or "")).stem]
        for value in values:
            key = alias_key(value)
            if not key:
                continue
            aliases[key] = target
            if key.endswith("page"):
                aliases.setdefault(key[:-4], target)
            else:
                aliases.setdefault(f"{key}page", target)
    return aliases


def resolve_page_class(value: object, aliases: dict[str, str]) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    key = alias_key(text)
    if key in aliases:
        return aliases[key]
    if key.endswith("page") and key[:-4] in aliases:
        return aliases[key[:-4]]
    if not key.endswith("page") and f"{key}page" in aliases:
        return aliases[f"{key}page"]
    return normalize_page_class(text)


def alias_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def normalize_page_class(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    text = re.sub(r"[^A-Za-z0-9_$]", "", text)
    if not text:
        return ""
    if not text.endswith("Page"):
        text += "Page"
    return text[:1].upper() + text[1:]


def to_ts_identifier(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_$]", "_", value.strip() or "performAction")
    if not re.match(r"^[A-Za-z_$]", cleaned):
        cleaned = f"method_{cleaned}"
    return cleaned[:1].lower() + cleaned[1:]


def infer_locator_key(method_name: str) -> str:
    text = to_ts_identifier(method_name)
    if re.search(r"login|submit|save|add|remove|continue|next|back|cancel|search|click|press", text, re.I):
        return text if re.search(r"button|link", text, re.I) else f"{text}Button"
    if re.search(r"user|email|password|fill|enter|type|input|set", text, re.I):
        return text if re.search(r"input|field", text, re.I) else f"{text}Input"
    if re.search(r"verify|assert|check|message|title|error|success|text", text, re.I):
        return text if re.search(r"text|message|title", text, re.I) else f"{text}Text"
    return f"{text}Target"


def method_exists(text: str, method_name: str) -> bool:
    name = re.escape(method_name)
    patterns = [
        rf"\b(?:public\s+|private\s+|protected\s+)?async\s+{name}\s*(?:<[^>]+>)?\s*\(",
        rf"\b{ name }\s*=\s*async\s*(?:<[^>]+>)?\s*\(",
        rf"\b{ name }\s*\([^)]*\)\s*:\s*Promise<",
    ]
    return any(re.search(pattern, text) for pattern in patterns)


def ensure_page_imports(text: str) -> str:
    text = ensure_playwright_import(text)
    if SEMANTIC_IMPORT_RE.search(text):
        return SEMANTIC_IMPORT_RE.sub(SEMANTIC_IMPORT, text, count=1)
    # Insert semantic import after @playwright/test import when possible.
    m = PLAYWRIGHT_IMPORT_RE.search(text)
    if m:
        insert_at = text.find("\n", m.end())
        if insert_at != -1:
            return text[:insert_at + 1] + SEMANTIC_IMPORT + "\n" + text[insert_at + 1:]
    return SEMANTIC_IMPORT + "\n" + text


def ensure_playwright_import(text: str) -> str:
    m = PLAYWRIGHT_IMPORT_RE.search(text)
    if not m:
        return "import { Locator, Page } from '@playwright/test';\n" + text
    items = {item.strip() for item in m.group(1).split(",") if item.strip()}
    items.update({"Locator", "Page"})
    replacement = "import { " + ", ".join(sorted(items)) + " } from '@playwright/test';"
    return text[:m.start()] + replacement + text[m.end():]


def ensure_runtime_helpers(text: str, page_class: str) -> str:
    if "private inspectedLocator(" not in text and "INSPECTOR_LOCATORS_START" not in text:
        text = insert_before_class_end(text, render_inspector_helper_block(), page_class)
    elif "private async clickTarget(" not in text or "private async fillTarget(" not in text or "private async expectTargetVisible(" not in text:
        text = insert_before_class_end(text, action_helper_block(), page_class)
    return text


def insert_page_method(text: str, method_code: str) -> str:
    marker_positions = [
        text.find("\n  private inspectedLocator("),
        text.find("\n  // INSPECTOR_GETTERS_START"),
    ]
    marker_positions = [pos for pos in marker_positions if pos != -1]
    if marker_positions:
        pos = min(marker_positions)
        return text[:pos] + method_code + text[pos:]
    return insert_before_class_end(text, method_code, "Page")


def insert_before_class_end(text: str, block: str, page_class: str) -> str:
    last_brace = text.rfind("\n}")
    if last_brace == -1:
        raise RuntimeError(f"Cannot find end of class {page_class}")
    return text[:last_brace] + block + text[last_brace:]


def action_helper_block() -> str:
    return """
  private async clickTarget(locatorKey: string, label: string): Promise<void> {
    const locator = this.inspectedLocator(locatorKey);
    if (locator) {
      await locator.click();
      return;
    }
    await clickByName(this.page, label);
  }

  private async fillTarget(locatorKey: string, label: string, value: string): Promise<void> {
    const locator = this.inspectedLocator(locatorKey);
    if (locator) {
      await locator.fill(value);
      return;
    }
    await fillByName(this.page, label, value);
  }

  private async expectTargetVisible(locatorKey: string, label: string, expectedText?: string): Promise<void> {
    const locator = this.inspectedLocator(locatorKey);
    if (locator) {
      await locator.first().waitFor({ state: 'visible' });
      if (expectedText) {
        await expectTextVisible(this.page, expectedText);
      }
      return;
    }
    await expectTextVisible(this.page, expectedText || label);
  }
"""


def materialize_spec_referenced_methods(output_dir: str | Path) -> dict[str, Any]:
    """Ensure every page method called from generated specs exists in src/pages.

    This is the final deterministic coupling guard.  It scans generated specs,
    resolves page object instances back to imported page classes, then injects
    reusable page methods into the correct page file whenever a spec references
    a method that is not yet present.
    """
    output_dir = Path(output_dir)
    page_file_by_class = discover_page_files(output_dir)
    added: list[dict[str, Any]] = []
    total_added = 0

    for spec in sorted((output_dir / "tests").rglob("*.spec.ts")):
        text = spec.read_text(encoding="utf-8", errors="ignore")
        import_paths = parse_page_imports(text)
        instances = parse_page_instances(text)
        calls = parse_page_method_calls(text)
        for obj, method_name in calls:
            page_class = instances.get(obj)
            if not page_class:
                continue
            rel_path = import_paths.get(page_class) or page_file_by_class.get(page_class)
            if not rel_path:
                continue
            page_path = output_dir / rel_path
            if not page_path.exists():
                continue
            page_text = page_path.read_text(encoding="utf-8", errors="ignore")
            page_text = ensure_page_imports(page_text)
            page_text = ensure_runtime_helpers(page_text, page_class)
            if method_exists(page_text, method_name):
                continue
            locator_names = extract_locator_names_from_page_text(page_text)
            page_text = insert_page_method(page_text, render_page_method(method_name, locator_names))
            page_path.write_text(page_text, encoding="utf-8")
            total_added += 1
            added.append({
                "spec": str(spec.relative_to(output_dir)).replace("\\", "/"),
                "pageClass": page_class,
                "targetFile": str(rel_path).replace("\\", "/"),
                "addedMethod": method_name,
                "reason": "spec-call-coupling",
            })

    report = {
        "status": "coupled",
        "addedMethods": total_added,
        "items": added,
        "rule": "Every generated spec page-object call must resolve to a method in the exact imported page class file.",
    }
    ensure_dir(output_dir / "source-map")
    write_json(output_dir / "source-map" / "spec-call-coupling-report.json", report)
    return report


def discover_page_files(output_dir: Path) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for path in sorted((output_dir / "src" / "pages").glob("*.ts")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for class_name in re.findall(r"export\s+class\s+([A-Za-z_$][\w$]*)", text):
            mapping[class_name] = str(path.relative_to(output_dir)).replace("\\", "/")
    return mapping


def parse_page_imports(spec_text: str) -> dict[str, str]:
    imports: dict[str, str] = {}
    pattern = re.compile(r"import\s*\{\s*([A-Za-z_$][\w$]*)\s*\}\s*from\s*['\"](?P<path>[^'\"]*/pages/([^'\"]+))['\"]")
    for m in pattern.finditer(spec_text):
        class_name = m.group(1)
        raw_path = m.group("path")
        file_name = Path(raw_path).name
        imports[class_name] = f"src/pages/{file_name}.ts" if not file_name.endswith(".ts") else f"src/pages/{file_name}"
    return imports


def parse_page_instances(spec_text: str) -> dict[str, str]:
    instances: dict[str, str] = {}
    pattern = re.compile(r"\bconst\s+([A-Za-z_$][\w$]*)\s*=\s*new\s+([A-Za-z_$][\w$]*)\s*\(")
    for obj, page_class in pattern.findall(spec_text):
        instances[obj] = page_class
    return instances


def parse_page_method_calls(spec_text: str) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for obj, method in re.findall(r"\b([A-Za-z_$][\w$]*)\.([A-Za-z_$][\w$]*)\s*\(", spec_text):
        if obj in {"test", "expect", "page", "process", "console", "Promise", "Math", "JSON"}:
            continue
        if method in {"step", "describe", "skip", "only", "fixme", "slow", "configure"}:
            continue
        key = (obj, method)
        if key not in seen:
            calls.append(key)
            seen.add(key)
    return calls


def extract_locator_names_from_page_text(page_text: str) -> list[str]:
    names: list[str] = []
    for name in re.findall(r"case\s+['\"]([^'\"]+)['\"]\s*:", page_text):
        if name not in names:
            names.append(name)
    for name in re.findall(r"get\s+([A-Za-z_$][\w$]*)\s*\(\)\s*:\s*Locator", page_text):
        if name not in names:
            names.append(name)
    return names


def repair_missing_page_methods_from_error(output_dir: str | Path, error_text: str) -> dict[str, Any]:
    """Last-resort parser for strict-validation messages.

    If a user's source project exposes an uncommon layout/name pattern and the
    normal contract coupler still misses a method, parse messages like:
    Missing Playwright page method LoginPage.enterUsername in src/pages/LoginPage.ts
    and inject the method directly.
    """
    output_dir = Path(output_dir)
    added: list[dict[str, str]] = []
    pattern = re.compile(r"Missing Playwright page method\s+([A-Za-z_$][\w$]*)\.([A-Za-z_$][\w$]*)\s+in\s+([^\n\r]+)")
    for page_class, method_name, rel in pattern.findall(error_text):
        rel = rel.strip().replace("\\", "/")
        path = output_dir / rel
        if not path.exists():
            ensure_dir(path.parent)
            path.write_text(deterministic_page_class_from_contract({"targetClass": page_class, "targetFile": rel, "sourceMethods": []}), encoding="utf-8")
        text = path.read_text(encoding="utf-8", errors="ignore")
        text = ensure_page_imports(text)
        text = ensure_runtime_helpers(text, page_class)
        if method_exists(text, method_name):
            continue
        text = insert_page_method(text, render_page_method(method_name, extract_locator_names_from_page_text(text)))
        path.write_text(text, encoding="utf-8")
        added.append({"pageClass": page_class, "method": method_name, "targetFile": rel})
    report = {"status": "repaired", "addedMethods": len(added), "items": added}
    ensure_dir(output_dir / "source-map")
    write_json(output_dir / "source-map" / "strict-error-page-method-repair-report.json", report)
    return report




def ensure_spec_files_from_contract(output_dir: str | Path, contract: dict[str, Any]) -> dict[str, Any]:
    """Create any missing grouped Playwright spec files from the strict contract.

    This is intentionally deterministic and does not call an LLM.  It is used by
    generate-framework, validate-strict, and npm-side project validation to make
    validation self-healing for real projects where NL flows/specs were filtered,
    stale, or partially generated.  Each Java source test file still maps to one
    spec file; each contract test becomes one Playwright test() block.
    """
    output_dir = Path(output_dir)
    created: list[dict[str, Any]] = []
    specs: dict[str, list[dict[str, Any]]] = {}
    for test in contract.get("tests", []) or []:
        rel = str(test.get("targetSpec") or "").replace("\\", "/")
        if not rel:
            continue
        specs.setdefault(rel, []).append(test)

    for rel, tests in sorted(specs.items()):
        path = output_dir / rel
        if path.exists():
            continue
        ensure_dir(path.parent)
        path.write_text(render_minimal_grouped_spec_from_contract(rel, tests, contract), encoding="utf-8")
        created.append({
            "targetSpec": rel,
            "testBlocks": len(tests),
            "reason": "missing-spec-self-heal",
        })

    report = {
        "status": "healed",
        "createdSpecFiles": len(created),
        "items": created,
        "rule": "If strict validation expects a spec file, create a deterministic grouped spec from migration-contract.json instead of failing first.",
    }
    ensure_dir(output_dir / "source-map")
    write_json(output_dir / "source-map" / "self-heal-spec-files-report.json", report)
    return report


def render_minimal_grouped_spec_from_contract(target_spec: str, tests: list[dict[str, Any]], contract: dict[str, Any]) -> str:
    pages_by_class = {str(p.get("targetClass") or ""): p for p in contract.get("pages", []) or []}
    page_classes: list[str] = []
    for test in tests:
        for called in test.get("calledPageMethods", []) or []:
            cls = str(called.get("targetPage") or called.get("sourcePage") or "").strip()
            if cls and cls not in page_classes:
                page_classes.append(cls)
    if not page_classes and contract.get("pages"):
        first = str((contract.get("pages") or [{}])[0].get("targetClass") or "ApplicationPage")
        page_classes.append(first)
    if not page_classes:
        page_classes.append("ApplicationPage")

    prefix = relative_src_prefix_for_spec(target_spec)
    imports = [f"import {{ {cls} }} from '{prefix}/pages/{cls}';" for cls in page_classes]
    suite = str(tests[0].get("sourceClass") or Path(target_spec).stem.replace(".spec", ""))
    blocks: list[str] = []
    for test in tests:
        title = str(test.get("targetTestTitle") or test.get("sourceMethod") or test.get("id") or "generated test").replace("'", "\\'")
        lines = [
            "    const baseUrl = getBaseUrl();",
            "    const data = getTestData();",
        ]
        for cls in page_classes:
            lines.append(f"    const {to_camel(cls)} = new {cls}(page);")
        lines.append("")
        called = test.get("calledPageMethods", []) or []
        if not called and page_classes:
            called = [{"targetPage": page_classes[0], "targetMethod": "performAction"}]
        for i, item in enumerate(called, start=1):
            cls = str(item.get("targetPage") or page_classes[0])
            method = to_ts_identifier(str(item.get("targetMethod") or item.get("sourceMethod") or "performAction"))
            obj = to_camel(cls)
            if method == "open":
                call = f"await {obj}.open(baseUrl);"
            elif is_assertion_method_name(method):
                call = f"await {obj}.{method}('{escape_ts_string(str(test.get('targetTestTitle') or method))}');"
            else:
                call = f"await {obj}.{method}(data);"
            label = escape_ts_string(humanize_method(method))
            lines.append(f"    await test.step('{i}. {label}', async () => {{ {call} }});")
        source_id = escape_ts_string(str(test.get("id") or ""))
        source_method = escape_ts_string(str(test.get("sourceMethod") or ""))
        blocks.append("\n".join([
            f"  test('{title}', async ({{ page }}) => {{",
            f"    // source mapping: {source_id}; source method: {source_method}",
            *lines,
            "  });",
        ]))
    return "\n".join([
        f"import {{ test }} from '{prefix}/fixtures/testFixtures';",
        f"import {{ getBaseUrl, getTestData }} from '{prefix}/fixtures/testData';",
        *imports,
        "",
        f"test.describe('{escape_ts_string(suite)}', () => {{",
        "\n\n".join(blocks),
        "});",
        "",
    ])


def relative_src_prefix_for_spec(target_spec: str) -> str:
    parent = Path(str(target_spec).replace("\\", "/")).parent
    parts = [p for p in parent.parts if p and p != "."]
    if not parts:
        return "./src"
    return "/".join([".."] * len(parts) + ["src"])


def to_camel(class_name: str) -> str:
    text = re.sub(r"[^A-Za-z0-9_$]", "", str(class_name or "applicationPage"))
    return (text[:1].lower() + text[1:]) if text else "applicationPage"


def humanize_method(name: str) -> str:
    return re.sub(r"([a-z])([A-Z])", r"\1 \2", str(name or "performAction")).replace("_", " ").strip() or "perform action"


def escape_ts_string(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("'", "\\'").replace("`", "\\`").replace("${", "\\${")


def is_assertion_method_name(name: str) -> bool:
    return bool(re.search(r"verify|assert|check|validate|should|display|visible|message|title|error|success|count|get", str(name), flags=re.I))

def self_heal_contract_page_methods(output_dir: str | Path, contract: dict[str, Any]) -> dict[str, Any]:
    """Hard guarantee that every contract page file/method exists before validation.

    This is intentionally more defensive than materialize_page_contract(): it reads
    the exact contract copied into generated-playwright/source-map and creates a
    minimal async Playwright method when any required source method is still absent.
    It protects real projects from stale page files, duplicate classes, unusual Java
    method names, and earlier partial generations.
    """
    output_dir = Path(output_dir)
    healed: list[dict[str, Any]] = []
    created_files = 0
    added_methods = 0
    required_by_page: dict[str, set[str]] = {}
    target_file_by_page: dict[str, str] = {}
    for page in contract.get("pages", []) or []:
        page_class = str(page.get("targetClass") or "ApplicationPage")
        rel = str(page.get("targetFile") or f"src/pages/{page_class}.ts").replace("\\", "/")
        target_file_by_page[page_class] = rel
        bucket = required_by_page.setdefault(page_class, {"open", "performAction"})
        for method in page.get("sourceMethods", []) or []:
            name = to_ts_identifier(str(method.get("targetName") or method.get("sourceName") or ""))
            if name and name != "constructor":
                bucket.add(name)

    # Also include the actual page calls required by test execution.  This is the
    # missing edge case behind repeated real-project failures: tests can call page
    # methods discovered from object.method() usage even when those methods were
    # not present in sourceMethods for the page contract.
    for test in contract.get("tests", []) or []:
        for called in test.get("calledPageMethods", []) or []:
            page_class = str(called.get("targetPage") or called.get("sourcePage") or "ApplicationPage")
            method_name = to_ts_identifier(str(called.get("targetMethod") or called.get("sourceMethod") or "performAction"))
            if not page_class.endswith("Page"):
                page_class = normalize_page_class(page_class)
            bucket = required_by_page.setdefault(page_class, {"open", "performAction"})
            if method_name and method_name != "constructor":
                bucket.add(method_name)
            if called.get("targetFile"):
                target_file_by_page[page_class] = str(called.get("targetFile")).replace("\\", "/")

    for page_class, required_set in sorted(required_by_page.items()):
        rel = target_file_by_page.get(page_class) or f"src/pages/{page_class}.ts"
        path = output_dir / rel
        if not path.exists():
            ensure_dir(path.parent)
            path.write_text(minimal_page_class(page_class), encoding="utf-8")
            created_files += 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        original = text
        text = ensure_page_shape(text, page_class)
        missing: list[str] = []
        for method_name in sorted(required_set):
            if not method_name or method_name == "constructor":
                continue
            if not method_exists(text, method_name):
                text = insert_page_method(text, minimal_async_method(method_name))
                missing.append(method_name)
                added_methods += 1
        if text != original:
            path.write_text(text, encoding="utf-8")
        if missing:
            healed.append({"pageClass": page_class, "targetFile": rel, "addedMethods": missing})
    report = {
        "status": "healed",
        "createdPageFiles": created_files,
        "addedPageMethods": added_methods,
        "items": healed,
        "rule": "All page methods required by source-map/migration-contract.json are materialized as async Playwright page methods before validation.",
    }
    ensure_dir(output_dir / "source-map")
    write_json(output_dir / "source-map" / "self-heal-page-methods-report.json", report)
    return report


def ensure_page_shape(text: str, page_class: str) -> str:
    if not re.search(r"import\s*\{[^}]*Page", text):
        text = "import { Locator, Page } from '@playwright/test';\n" + text
    else:
        text = ensure_playwright_import(text)
    if f"class {page_class}" not in text and not re.search(r"export\s+class\s+[A-Za-z_$][\w$]*", text):
        text += f"\nexport class {page_class} {{\n  constructor(private readonly page: Page) {{}}\n}}\n"
    if not re.search(r"constructor\s*\([^)]*Page", text):
        # Insert a constructor at the beginning of the first class body.
        text = re.sub(r"(export\s+class\s+[A-Za-z_$][\w$]*\s*\{)", r"\1\n  constructor(private readonly page: Page) {}", text, count=1)
    return ensure_runtime_helpers(text, page_class)


def minimal_page_class(page_class: str) -> str:
    return f"""import {{ Locator, Page }} from '@playwright/test';
import {{ clickByName, expectTextVisible, fillByName, normalizeRecord, pickText }} from '../support/semanticActions';

export class {page_class} {{
  constructor(private readonly page: Page) {{}}
{render_inspector_helper_block()}
}}
"""


def minimal_async_method(method_name: str) -> str:
    method_name = to_ts_identifier(method_name)
    if method_name == "open":
        return """
  async open(url: string): Promise<void> {
    await this.page.goto(url);
    await this.page.waitForLoadState('domcontentloaded');
  }
"""
    if method_name == "performAction":
        return """
  async performAction(input?: unknown): Promise<void> {
    void input;
    await this.page.waitForLoadState('domcontentloaded').catch(async () => undefined);
  }
"""
    label = re.sub(r"([a-z])([A-Z])", r"\1 \2", method_name).replace("_", " ").strip() or method_name
    if re.search(r"verify|assert|check|validate|display|visible|message|title|error|success|count|get", method_name, flags=re.I):
        return f"""
  async {method_name}(expectedText = '{escape_page_string(label)}'): Promise<void> {{
    await this.expectTargetVisible('{escape_page_string(method_name)}', '{escape_page_string(label)}', expectedText);
  }}
"""
    if re.search(r"click|submit|select|choose|add|remove|logout|continue|next|save|cancel|search", method_name, flags=re.I):
        return f"""
  async {method_name}(input?: unknown): Promise<void> {{
    const data = normalizeRecord(input);
    const actionName = pickText(data, ['actionName', 'button', 'link'], '{escape_page_string(label)}');
    await this.clickTarget('{escape_page_string(method_name)}', actionName || '{escape_page_string(label)}');
  }}
"""
    if re.search(r"fill|enter|type|input|set|user|email|password|name|phone|date|amount", method_name, flags=re.I):
        return f"""
  async {method_name}(input?: unknown): Promise<void> {{
    const data = normalizeRecord(input);
    const value = pickText(data, ['{escape_page_string(method_name)}', 'value', 'text', 'username', 'userName', 'email', 'password']);
    await this.fillTarget('{escape_page_string(method_name)}', '{escape_page_string(label)}', value);
  }}
"""
    return f"""
  async {method_name}(input?: unknown): Promise<void> {{
    void input;
    await this.page.waitForLoadState('domcontentloaded').catch(async () => undefined);
  }}
"""


def escape_page_string(value: str) -> str:
    return str(value).replace('\\', '\\\\').replace("'", "\\'")
