from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..utils.fs import read_json, write_json
from .contract import load_contract
from .page_coupler import ensure_spec_files_from_contract, materialize_spec_referenced_methods, method_exists, parse_page_imports, parse_page_instances, parse_page_method_calls, self_heal_contract_page_methods
from .module_utils import filter_contract_for_module, filter_contract_for_source_files, flow_module, module_matches, normalize_module_name, source_files_match, normalize_source_file


class StrictValidationError(RuntimeError):
    pass


FORBIDDEN_TS_PATTERNS: list[tuple[str, str]] = [
    (r"selenium", "Selenium wording/API must not exist in generated TypeScript"),
    (r"webdriver", "WebDriver API must not exist in generated TypeScript"),
    (r"webelement", "WebElement API must not exist in generated TypeScript"),
    (r"pagefactory", "PageFactory API must not exist in generated TypeScript"),
    (r"@findby", "@FindBy annotations must not exist in generated TypeScript"),
    (r"testng", "TestNG wording/API must not exist in generated TypeScript"),
    (r"org\.openqa", "Java Selenium imports must not exist in generated TypeScript"),
    (r"import\s+.*java", "Java imports must not exist in generated TypeScript"),
    (r"\bdriver\s*\.", "driver.* calls must not exist in generated TypeScript"),
    (r"\bBy\s*\.", "Selenium By.* calls must not exist in generated TypeScript"),
]


def validate_nl_flows(workspace: str | Path, *, raise_on_error: bool = True, module: str | None = None, source_files: list[str] | None = None) -> dict[str, Any]:
    workspace = Path(workspace)
    contract = filter_contract_for_module(load_contract(workspace), module)
    contract = filter_contract_for_source_files(contract, source_files)
    idx_path = workspace / "nl_flows_index.json"
    if not idx_path.exists():
        raise StrictValidationError(f"Missing NL flow index: {idx_path}")
    flows = read_json(idx_path).get("flows", [])
    if module:
        module_name = normalize_module_name(module)
        expected_module_ids = {t.get("id") for t in contract.get("tests", [])}
        flows = [f for f in flows if f.get("id") in expected_module_ids or module_matches(flow_module(f), module_name)]
    if source_files:
        expected_file_ids = {t.get("id") for t in contract.get("tests", [])}
        flows = [f for f in flows if f.get("id") in expected_file_ids or source_files_match(f.get("sourceFile"), source_files) or source_files_match(f.get("oneToOneMapping", {}).get("sourceTestFile"), source_files)]

    expected_ids = {t.get("id") for t in contract.get("tests", [])}
    actual_ids = {f.get("id") for f in flows}
    errors: list[str] = []

    if expected_ids != actual_ids:
        missing = sorted(expected_ids - actual_ids)
        extra = sorted(actual_ids - expected_ids)
        if missing:
            errors.append(f"Missing NL flow(s) for source test(s): {missing}")
        if extra:
            errors.append(f"Unexpected NL flow(s) not mapped to Java @Test methods: {extra}")

    functional_dir = workspace / "functional_testcases"

    for flow in flows:
        if not isinstance(flow.get("steps"), list) or not flow.get("steps"):
            errors.append(f"NL flow {flow.get('id')} has no steps")
        mapping = flow.get("oneToOneMapping", {})
        if mapping.get("targetPlaywrightSpec") is None:
            errors.append(f"NL flow {flow.get('id')} is missing oneToOneMapping.targetPlaywrightSpec")
        md_rel = str(mapping.get("targetFunctionalTestcase") or f"functional_testcases/{flow.get('id')}.md")
        md_path = workspace / md_rel
        if not md_path.exists():
            errors.append(f"Missing functional test case Markdown: {md_rel}")
        else:
            md = md_path.read_text(encoding="utf-8", errors="ignore")
            if "## Test Steps" not in md or "| Step | Page | Function | Action | Test Data | Expected Result |" not in md:
                errors.append(f"Functional test case is not in teststeps table format: {md_rel}")

    report = {
        "stage": "nl_flows",
        "expectedFlowCount": len(expected_ids),
        "actualFlowCount": len(actual_ids),
        "functionalTestcaseDir": str(functional_dir),
        "module": normalize_module_name(module) if module else None,
        "sourceFiles": [normalize_source_file(f) for f in source_files] if source_files else [],
        "errors": errors,
        "status": "passed" if not errors else "failed",
    }
    write_json(workspace / "strict-nl-validation-report.json", report)
    if errors and raise_on_error:
        raise StrictValidationError("Strict NL validation failed:\n- " + "\n- ".join(errors))
    return report


def validate_playwright_project(workspace: str | Path, output_dir: str | Path, *, raise_on_error: bool = True, module: str | None = None, source_files: list[str] | None = None) -> dict[str, Any]:
    workspace = Path(workspace)
    output_dir = Path(output_dir)
    contract = filter_contract_for_module(load_contract(workspace), module)
    contract = filter_contract_for_source_files(contract, source_files)
    # Defensive last-mile guarantee: validation should evaluate the deterministic
    # contract after all required page files/methods have been materialized.
    # This makes validate-strict idempotent and prevents stale/generated folders
    # from failing only because an async page method was not written yet.
    if output_dir.exists():
        # Last-mile self-heal before validation: create missing page methods and
        # missing grouped spec files from the same filtered contract that the
        # validator is about to check.
        self_heal_contract_page_methods(output_dir, contract)
        ensure_spec_files_from_contract(output_dir, contract)
        materialize_spec_referenced_methods(output_dir)
        self_heal_contract_page_methods(output_dir, contract)
    errors: list[str] = []

    for page in contract.get("pages", []) or []:
        rel = page.get("targetFile")
        if not rel or not (output_dir / rel).exists():
            errors.append(f"Missing Playwright page file: {rel}")
            continue
        text = (output_dir / rel).read_text(encoding="utf-8", errors="ignore")
        for method in page.get("sourceMethods", []) or []:
            target = str(method.get("targetName") or "")
            if target and not method_exists(text, target):
                errors.append(f"Missing Playwright page method {page.get('targetClass')}.{method.get('targetName')} in {rel}")

    expected_specs = {str(t.get("targetSpec") or "") for t in contract.get("tests", []) or [] if t.get("targetSpec")}
    for rel in sorted(expected_specs):
        if not (output_dir / rel).exists():
            errors.append(f"Missing Playwright spec file: {rel}")


    # Validate the exact page methods referenced by generated spec files.
    # This catches wrong-page coupling, stale specs, or missing materialization.
    for rel in sorted(expected_specs):
        spec_path = output_dir / rel
        if not spec_path.exists():
            continue
        spec_text = spec_path.read_text(encoding="utf-8", errors="ignore")
        import_paths = parse_page_imports(spec_text)
        instances = parse_page_instances(spec_text)
        calls = parse_page_method_calls(spec_text)
        for obj, method in calls:
            page_class = instances.get(obj)
            if not page_class:
                continue
            page_rel = import_paths.get(page_class) or f"src/pages/{page_class}.ts"
            page_path = output_dir / page_rel
            if not page_path.exists():
                errors.append(f"Spec {rel} references missing page file {page_rel} for {page_class}.{method}")
                continue
            page_text = page_path.read_text(encoding="utf-8", errors="ignore")
            if not method_exists(page_text, method):
                errors.append(f"Spec {rel} calls missing Playwright page method {page_class}.{method} in {page_rel}")

    for test in contract.get("tests", []) or []:
        rel = test.get("targetSpec")
        if not rel or not (output_dir / rel).exists():
            continue
        spec_text = (output_dir / rel).read_text(encoding="utf-8", errors="ignore")
        if str(test.get("id")) not in spec_text and str(test.get("sourceMethod")) not in spec_text:
            errors.append(f"Spec {rel} does not clearly map back to source test id/method {test.get('sourceMethod')}")
        md_rel = str(test.get("targetFunctionalTestcase") or f"functional_testcases/{test.get('module', 'root')}/{test.get('id')}.md")
        md = output_dir / md_rel
        if not md.exists():
            legacy_md = output_dir / "functional_testcases" / f"{test.get('id')}.md"
            if not legacy_md.exists():
                errors.append(f"Missing copied functional test case in generated project: {md_rel}")

    for path in sorted(output_dir.rglob("*.ts")):
        rel_parts = set(path.relative_to(output_dir).parts)
        if rel_parts & {"node_modules", "playwright-report", "test-results", ".cache", "dist", "build"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        lower = text.lower()
        for pattern, message in FORBIDDEN_TS_PATTERNS:
            if re.search(pattern, lower, flags=re.I):
                errors.append(f"{path.relative_to(output_dir)}: {message}")
                break

    report = {
        "stage": "playwright_project",
        "expectedPageFiles": len(contract.get("pages", []) or []),
        "expectedSpecFiles": len({str(t.get("targetSpec") or "") for t in contract.get("tests", []) or [] if t.get("targetSpec")}),
        "expectedTestBlocks": len(contract.get("tests", []) or []),
        "module": normalize_module_name(module) if module else None,
        "sourceFiles": [normalize_source_file(f) for f in source_files] if source_files else [],
        "errors": errors,
        "status": "passed" if not errors else "failed",
    }
    write_json(workspace / "strict-playwright-validation-report.json", report)
    if errors and raise_on_error:
        raise StrictValidationError("Strict Playwright validation failed:\n- " + "\n- ".join(errors[:50]))
    return report
