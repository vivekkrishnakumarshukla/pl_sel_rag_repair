from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..utils.fs import read_json, read_jsonl, safe_name, write_json
from .module_utils import chunk_module, contract_modules, normalize_module_name, source_file_matches


class ContractError(RuntimeError):
    pass


def unique_page_target_class(source_class: str, source_file: str, module: str, used: set[str]) -> str:
    """Create a stable, collision-free Playwright page class name.

    Complex Selenium projects often contain the same Java page class name in
    multiple packages/modules.  If both are written to src/pages/LoginPage.ts,
    the latter overwrites methods from the former and strict validation fails.
    """
    base = safe_name(source_class or Path(source_file).stem or "ApplicationPage", "ApplicationPage")
    if not base.endswith("Page"):
        base += "Page"
    if base not in used:
        used.add(base)
        return base

    module_prefix = pascal_case(module)
    candidates: list[str] = []
    if module_prefix and module_prefix.lower() not in {"root", "shared", "common"}:
        candidates.append(f"{module_prefix}{base}")

    parts = [part for part in Path(str(source_file).replace("\\", "/")).parts[:-1] if part]
    meaningful = [p for p in parts if normalize_module_name(p) not in {"src", "main", "test", "tests", "java", "pages", "page", "pageobjects", "pageobject", "ui", "ui-base", "core", "base"}]
    if meaningful:
        candidates.append(f"{pascal_case('-'.join(meaningful[-2:]))}{base}")

    for candidate in candidates:
        candidate = safe_name(candidate, base)
        if not candidate.endswith("Page"):
            candidate += "Page"
        if candidate not in used:
            used.add(candidate)
            return candidate

    index = 2
    while f"{base}{index}" in used:
        index += 1
    final = f"{base}{index}"
    used.add(final)
    return final


def unique_spec_target_path(source_class: str, source_file: str, module: str, used: set[str]) -> str:
    """Create one stable Playwright spec path per Java test source file.

    User expectation: if LoginPageTest.java has test1/test2/test3, generate
    tests/<module>/LoginPageTest.spec.ts containing all three Playwright tests.
    If duplicate test class names exist in a complex repo, qualify the filename
    using meaningful path parts to avoid overwriting.
    """
    base = safe_name(source_class or Path(source_file).stem or "GeneratedTest", "GeneratedTest")
    if base.lower().endswith("spec"):
        base = base[:-4]
    candidate = f"tests/{normalize_module_name(module)}/{base}.spec.ts"
    if candidate not in used:
        used.add(candidate)
        return candidate

    parts = [part for part in Path(str(source_file).replace("\\", "/")).parts[:-1] if part]
    meaningful = [p for p in parts if normalize_module_name(p) not in {"src", "main", "test", "tests", "java", "pages", "page", "pageobjects", "pageobject", "ui", "ui-base", "core", "base"}]
    if meaningful:
        candidate = f"tests/{normalize_module_name(module)}/{pascal_case('-'.join(meaningful[-2:]))}{base}.spec.ts"
        if candidate not in used:
            used.add(candidate)
            return candidate

    index = 2
    while f"tests/{normalize_module_name(module)}/{base}{index}.spec.ts" in used:
        index += 1
    final = f"tests/{normalize_module_name(module)}/{base}{index}.spec.ts"
    used.add(final)
    return final


def pascal_case(value: object) -> str:
    words = re.split(r"[^A-Za-z0-9]+", str(value or ""))
    return "".join(w[:1].upper() + w[1:] for w in words if w)


def build_migration_contract(workspace: str | Path) -> dict[str, Any]:
    """Build the strict source-to-target migration contract.

    The contract is the guardrail for the complete pipeline:
    - every Java @Test method must become exactly one NL flow and one Playwright spec
    - every Java Page Object class/file must become exactly one Playwright page file
    - every Java Page Object method should appear as a Playwright page class method
    """
    workspace = Path(workspace)
    chunks = read_jsonl(workspace / "chunks.jsonl")
    if not chunks:
        raise FileNotFoundError(f"No chunks found at {workspace / 'chunks.jsonl'}")

    page_files = [c for c in chunks if c.get("kind") == "page_file"]
    page_methods = [c for c in chunks if c.get("kind") == "page_method"]
    test_methods = [c for c in chunks if c.get("kind") == "test_method"]
    data_providers = [c for c in chunks if c.get("kind") == "data_provider_method"]
    yaml_files = [c for c in chunks if c.get("kind") == "yaml_data_file"]
    integration_sources = collect_integration_sources(chunks)
    file_text_by_path = {str(c.get('file') or ''): str(c.get('text') or '') for c in chunks if c.get('methodName') is None}

    pages: list[dict[str, Any]] = []
    used_page_classes: set[str] = set()
    for page in sorted(page_files, key=lambda x: (x.get("file") or "", x.get("className") or "")):
        methods = [m for m in page_methods if m.get("file") == page.get("file")]
        locators = page.get("metadata", {}).get("locators", []) or []
        module = chunk_module(page)
        class_name = unique_page_target_class(str(page.get("className") or Path(page.get("file", "Page")).stem), str(page.get("file") or ""), module, used_page_classes)
        pages.append({
            "module": module,
            "sourceFile": page.get("file"),
            "sourceClass": page.get("className"),
            "targetClass": class_name,
            "targetFile": f"src/pages/{class_name}.ts",
            "methodCount": len(methods),
            "locatorCount": len(locators),
            "sourceMethods": [
                {
                    "sourceName": m.get("methodName"),
                    "targetName": to_ts_method_name(str(m.get("methodName") or "performAction")),
                    "signature": m.get("metadata", {}).get("signature"),
                    "calls": m.get("metadata", {}).get("calls", []),
                    "locatorsUsed": m.get("metadata", {}).get("locatorsUsed", []),
                    "summary": m.get("summary"),
                    "module": chunk_module(m),
                }
                for m in sorted(methods, key=lambda x: str(x.get("methodName") or ""))
            ],
            "locators": locators,
        })

    tests: list[dict[str, Any]] = []
    used_spec_paths: set[str] = set()
    spec_by_source_file: dict[str, str] = {}
    for test in sorted(test_methods, key=lambda x: (x.get("file") or "", x.get("className") or "", x.get("methodName") or "")):
        class_name = safe_name(str(test.get("className") or "GeneratedTest"), "GeneratedTest")
        method_name = to_ts_method_name(str(test.get("methodName") or "generatedTest"))
        id_ = f"{class_name}_{method_name}"
        module = chunk_module(test)
        calls = test.get("metadata", {}).get("calls", []) or []
        source_file_key = str(test.get("file") or f"{class_name}.java")
        method_text = str(test.get("text") or "")
        # Use the full Java test file as object-declaration context while keeping
        # the method body as the ordered call source. This is critical when page
        # object fields are declared at class level or initialized in setup.
        context_text = file_text_by_path.get(source_file_key, "") + "\n" + method_text
        called_page_methods = find_called_page_methods(calls, pages, method_text=method_text, context_text=context_text)
        if source_file_key not in spec_by_source_file:
            spec_by_source_file[source_file_key] = unique_spec_target_path(class_name, source_file_key, module, used_spec_paths)
        target_spec = spec_by_source_file[source_file_key]
        tests.append({
            "id": id_,
            "module": module,
            "sourceFile": test.get("file"),
            "sourceClass": test.get("className"),
            "sourceMethod": test.get("methodName"),
            "sourceTestFileGroup": source_file_key,
            "targetSpec": target_spec,
            "targetTestTitle": human_title(str(test.get("methodName") or id_)),
            "annotations": test.get("annotations", []),
            "dataProviders": detect_data_providers(test),
            "calls": calls,
            "calledPageMethods": called_page_methods,
            "targetFunctionalTestcase": f"functional_testcases/{module}/{id_}.md",
            "targetNaturalLanguageJson": f"nl_flows/{module}/{id_}.json",
            "integrationHints": integration_hints_for_test(test, chunks),
        })

    contract = {
        "version": "2.0-strict-one-to-one",
        "rules": [
            "One Java @Test method maps to exactly one natural-language flow and exactly one Playwright test() block.",
            "One Java test source file maps to exactly one Playwright .spec.ts file containing all generated tests from that Java file.",
            "One Java Page Object file/class maps to exactly one Playwright TypeScript page class file.",
            "Java page method names are preserved as Playwright page action method names where possible.",
            "Generated Playwright code must not contain Selenium, TestNG, Java, WebDriver, WebElement, PageFactory, or @FindBy API flavor.",
            "Generated Playwright code must use Playwright-native locators/helpers and fixture-based YAML/JSON data access.",
            "If source evidence contains JDBC or API calls, generated Playwright architecture must expose clean db/api fixtures instead of Java/JDBC code.",
        ],
        "pages": pages,
        "tests": tests,
        "dataProviders": [
            {"module": chunk_module(d), "sourceFile": d.get("file"), "sourceClass": d.get("className"), "sourceMethod": d.get("methodName"), "annotations": d.get("annotations", [])}
            for d in data_providers
        ],
        "yamlFiles": [{"module": chunk_module(y), "sourceFile": y.get("file"), "summary": y.get("summary")} for y in yaml_files],
        "integrations": integration_sources,
        "modules": [],
        "counts": {
            "pageFiles": len(pages),
            "pageMethods": len(page_methods),
            "testMethods": len(tests),
            "dataProviders": len(data_providers),
            "yamlFiles": len(yaml_files),
            "integrationSources": len(integration_sources),
        },
    }
    contract["modules"] = contract_modules(contract)
    write_json(workspace / "migration-contract.json", contract)
    write_contract_markdown(workspace / "migration-contract.md", contract)
    return contract


def load_contract(workspace: str | Path) -> dict[str, Any]:
    path = Path(workspace) / "migration-contract.json"
    if not path.exists():
        return build_migration_contract(workspace)
    return read_json(path)



def collect_integration_sources(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    for chunk in chunks:
        integrations = chunk.get("metadata", {}).get("integrations", {}) or {}
        if not integrations.get("hasJdbc") and not integrations.get("hasApiCalls"):
            continue
        sources.append({
            "module": chunk_module(chunk),
            "sourceFile": chunk.get("file"),
            "className": chunk.get("className"),
            "methodName": chunk.get("methodName"),
            "kind": chunk.get("kind"),
            "hasJdbc": bool(integrations.get("hasJdbc")),
            "hasApiCalls": bool(integrations.get("hasApiCalls")),
            "libraries": integrations.get("libraries", []),
            "jdbcUrls": sanitize_sensitive_values(integrations.get("jdbcUrls", [])),
            "httpUrls": integrations.get("httpUrls", []),
            "apiPaths": integrations.get("apiPaths", []),
        })
    # Deduplicate while preserving order.
    seen: set[tuple[Any, Any, Any]] = set()
    unique: list[dict[str, Any]] = []
    for source in sources:
        key = (source.get("sourceFile"), source.get("className"), source.get("methodName"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(source)
    return unique


def integration_hints_for_test(test: dict[str, Any], chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    calls = {str(call) for call in test.get("metadata", {}).get("calls", []) or []}
    hints: list[dict[str, Any]] = []
    direct = test.get("metadata", {}).get("integrations", {}) or {}
    if direct.get("hasJdbc") or direct.get("hasApiCalls"):
        hints.append({"source": "test-method", "integrations": direct})
    for chunk in chunks:
        method = str(chunk.get("methodName") or "")
        if not method or method not in calls:
            continue
        integrations = chunk.get("metadata", {}).get("integrations", {}) or {}
        if integrations.get("hasJdbc") or integrations.get("hasApiCalls"):
            hints.append({
                "source": f"{chunk.get('className')}.{method}",
                "module": chunk_module(chunk),
            "sourceFile": chunk.get("file"),
                "hasJdbc": bool(integrations.get("hasJdbc")),
                "hasApiCalls": bool(integrations.get("hasApiCalls")),
                "libraries": integrations.get("libraries", []),
                "apiPaths": integrations.get("apiPaths", []),
            })
    return hints


def sanitize_sensitive_values(values: object) -> list[str]:
    sanitized: list[str] = []
    for value in values if isinstance(values, list) else []:
        text = str(value)
        text = re.sub(r"(?i)(password|pwd)=([^;&]+)", r"\1=<redacted>", text)
        text = re.sub(r"(?i)(user|username)=([^;&]+)", r"\1=<redacted>", text)
        sanitized.append(text)
    return sanitized


def detect_data_providers(test: dict[str, Any]) -> list[str]:
    providers: list[str] = []
    for ann in test.get("annotations", []) or []:
        providers.extend(re.findall(r"dataProvider\s*=\s*\"([^\"]+)\"", str(ann)))
        providers.extend(re.findall(r"dataProvider\s*=\s*'([^']+)'", str(ann)))
    return sorted(set(providers))


def find_called_page_methods(calls: list[str], pages: list[dict[str, Any]], method_text: str = "", context_text: str | None = None) -> list[dict[str, Any]]:
    """Map source test method calls to exact target Playwright page classes.

    Real Selenium/TestNG projects frequently contain duplicate page method names
    across pages, inherited base-page helpers, fields created in setup methods,
    and root-level Java files. Earlier builds matched only the bare call name,
    which could attach a step to the wrong generated page file and later fail
    strict validation as "Missing Playwright page methods".

    This version is object-aware first and bare-call fallback second:
      LoginPage loginPage = new LoginPage(...); loginPage.enterUser();
      private LoginPage loginPage; loginPage.enterUser();
      enterUser();  # used only when the method name is unique across pages
    """
    pages_by_source: dict[str, dict[str, Any]] = {}
    pages_by_target: dict[str, dict[str, Any]] = {}
    methods_by_source: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    for page in pages:
        source_class = str(page.get("sourceClass") or "")
        target_class = str(page.get("targetClass") or "")
        if source_class:
            pages_by_source[source_class] = page
        if target_class:
            pages_by_target[target_class] = page
        for method in page.get("sourceMethods", []) or []:
            source = str(method.get("sourceName") or "")
            target = str(method.get("targetName") or "")
            for key in {source, target}:
                if key:
                    methods_by_source.setdefault(key, []).append((page, method))

    object_types = infer_page_object_types(context_text or method_text, pages_by_source, pages_by_target)

    ordered: list[tuple[dict[str, Any], dict[str, Any]]] = []

    # Prefer exact object.method() call order from the Java body.
    if method_text:
        for obj, call in re.findall(r"\b([A-Za-z_$][\w$]*)\s*\.\s*([A-Za-z_$][\w$]*)\s*\(", method_text):
            page = object_types.get(obj)
            if not page:
                continue
            for method in page.get("sourceMethods", []) or []:
                source = str(method.get("sourceName") or "")
                target = str(method.get("targetName") or "")
                if call in {source, target}:
                    ordered.append((page, method))
                    break

    # Fallback to bare call names from the scanner only when unique.
    for call in [str(c) for c in calls]:
        matches = methods_by_source.get(call, [])
        if len(matches) == 1:
            ordered.append(matches[0])
        elif len(matches) > 1:
            # Avoid guessing the wrong page. The NL/page materializer can still
            # create a generic safe step, but wrong page coupling is worse than
            # an intentional performAction fallback.
            continue

    unique: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for page, method in ordered:
        source = str(method.get("sourceName") or "")
        target = to_ts_method_name(str(method.get("targetName") or source or "performAction"))
        key = (str(page.get("targetClass")), target)
        if key in seen:
            continue
        unique.append({
            "sourcePage": page.get("sourceClass"),
            "sourceFile": page.get("sourceFile"),
            "targetPage": page.get("targetClass"),
            "sourceMethod": source,
            "targetMethod": target,
            "targetFile": page.get("targetFile"),
        })
        seen.add(key)
    return unique


def infer_page_object_types(method_text: str, pages_by_source: dict[str, dict[str, Any]], pages_by_target: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Infer variable/field names that point to page objects in a Java test body."""
    mapping: dict[str, dict[str, Any]] = {}
    if not method_text:
        return mapping
    all_pages = {**pages_by_source, **pages_by_target}
    page_class_pattern = "|".join(re.escape(name) for name in sorted(all_pages, key=len, reverse=True) if name)
    if not page_class_pattern:
        return mapping

    # LoginPage loginPage = new LoginPage(...);
    typed_pattern = re.compile(rf"\b(?P<class>{page_class_pattern})\s+(?P<var>[A-Za-z_$][\w$]*)\b")
    for m in typed_pattern.finditer(method_text):
        cls = m.group("class")
        var = m.group("var")
        if cls in all_pages:
            mapping[var] = all_pages[cls]

    # this.loginPage.enter... where field was declared in the same class snippet.
    field_pattern = re.compile(rf"(?:private|protected|public)?\s*(?P<class>{page_class_pattern})\s+(?P<var>[A-Za-z_$][\w$]*)\s*(?:=|;)")
    for m in field_pattern.finditer(method_text):
        cls = m.group("class")
        var = m.group("var")
        if cls in all_pages:
            mapping[var] = all_pages[cls]

    # Heuristic: loginPage.enter... should map to LoginPage when no declaration
    # appears inside the method snippet.
    for obj in set(re.findall(r"\b([A-Za-z_$][\w$]*)\s*\.", method_text)):
        key = obj[:1].upper() + obj[1:]
        if key in all_pages:
            mapping.setdefault(obj, all_pages[key])
        elif not key.endswith("Page") and f"{key}Page" in all_pages:
            mapping.setdefault(obj, all_pages[f"{key}Page"])
    return mapping


def contract_for_test(
    contract: dict[str, Any],
    source_class: str | None,
    source_method: str | None,
    flow_id: str | None = None,
    source_file: str | None = None,
) -> dict[str, Any] | None:
    """Return the exact contract test row.

    Source class + method is not globally unique in large enterprise repos.
    Prefer flow id and source file so root-level tests and duplicate class names
    never attach to the wrong spec/page plan.
    """
    tests = contract.get("tests", []) or []
    if flow_id:
        for test in tests:
            if test.get("id") == flow_id:
                return test
    exact: list[dict[str, Any]] = []
    for test in tests:
        if test.get("sourceClass") == source_class and test.get("sourceMethod") == source_method:
            if source_file is None or source_file_matches(test.get("sourceFile"), source_file):
                exact.append(test)
    if len(exact) == 1:
        return exact[0]
    if exact:
        return exact[0]
    return None


def to_ts_method_name(value: str) -> str:
    value = value.strip() or "performAction"
    cleaned = re.sub(r"[^A-Za-z0-9_$]", "_", value)
    if not re.match(r"^[A-Za-z_$]", cleaned):
        cleaned = f"method_{cleaned}"
    return cleaned[:1].lower() + cleaned[1:]


def human_title(value: str) -> str:
    text = re.sub(r"[_\-]+", " ", value)
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return " ".join(text.split()).strip().capitalize() or value


def write_contract_markdown(path: Path, contract: dict[str, Any]) -> None:
    lines = ["# Strict Migration Contract", ""]
    lines.append("This file is generated during ingest and is used as the source-to-target guardrail.")
    lines.append("")
    lines.append("## Required rules")
    for rule in contract.get("rules", []):
        lines.append(f"- {rule}")
    lines.append("")
    lines.append("## Modules")
    for module in contract.get("modules", []):
        lines.append(f"- `{module.get('module')}`: tests={module.get('testCount', 0)}, pages={module.get('pageCount', 0)}")
    lines.append("")
    lines.append("## Page mappings")
    for page in contract.get("pages", []):
        lines.append(f"- module `{page.get('module')}` | `{page.get('sourceFile')}` / `{page.get('sourceClass')}` → `{page.get('targetFile')}` / `{page.get('targetClass')}`")
        for method in page.get("sourceMethods", []):
            lines.append(f"  - `{method.get('sourceName')}` → `{method.get('targetName')}`")
    lines.append("")
    lines.append("## Test mappings")
    for test in contract.get("tests", []):
        lines.append(f"- module `{test.get('module')}` | `{test.get('sourceFile')}` / `{test.get('sourceClass')}.{test.get('sourceMethod')}` → `{test.get('targetSpec')}`")
        if test.get('integrationHints'):
            lines.append("  - Integration hints: DB/API support fixture available in generated Playwright project")
    if contract.get("integrations"):
        lines.append("")
        lines.append("## DB/API integration evidence")
        for item in contract.get("integrations", []):
            labels = []
            if item.get("hasJdbc"):
                labels.append("JDBC/DB")
            if item.get("hasApiCalls"):
                labels.append("API")
            lines.append(f"- `{item.get('sourceFile')}` `{item.get('className')}.{item.get('methodName') or '*file*'}` → {', '.join(labels)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
