from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from rich.console import Console

from ..config import Settings, require_api_keys
from ..embeddings import EmbeddingClient
from ..llm import DeepSeekClient
from ..render.playwright_writer import deterministic_page_class_from_contract, deterministic_spec_file_from_flows, write_base_project
from ..render.inspector_writer import write_inspector_workflow, update_package_json_for_inspector
from ..templates.prompts import PLAYWRIGHT_SYSTEM_PROMPT
from ..utils.fs import ensure_dir, read_json, read_jsonl, write_json
from ..vector_store import LocalVectorStore
from .contract import contract_for_test, load_contract
from .module_utils import filter_contract_for_module, filter_contract_for_source_files, flow_module, module_matches, normalize_module_name, source_files_match, normalize_source_file
from .data_converter import convert_data
from .strict_validator import StrictValidationError, validate_playwright_project
from .locator_modernizer import seed_playwright_locators
from .page_coupler import ensure_spec_files_from_contract, materialize_page_contract, materialize_spec_referenced_methods, repair_missing_page_methods_from_error, self_heal_contract_page_methods

console = Console()


def generate_playwright(workspace: str | Path, output_dir: str | Path, settings: Settings, module: str | None = None, source_files: list[str] | None = None, workers: int | None = None, fast_deterministic: bool = True) -> None:
    workspace = Path(workspace)
    output_dir = Path(output_dir)
    full_contract = load_contract(workspace)
    contract = filter_contract_for_module(full_contract, module)
    contract = filter_contract_for_source_files(contract, source_files)
    flows = load_flows(workspace, module=module, source_files=source_files)
    flows = ensure_missing_flows_from_contract(workspace, contract, flows)
    if not flows:
        raise RuntimeError("No NL flows found and no source @Test methods exist in the selected contract. Run ingest first and check migration-contract.json.")
    clean_managed_output(output_dir)
    write_base_project(output_dir)
    convert_data(workspace, output_dir)
    copy_functional_testcases(workspace, output_dir, module=module, source_files=source_files, flows=flows)
    copy_source_map(workspace, output_dir, contract=contract, full_contract=full_contract if (module or source_files) else None)
    write_inspector_workflow(output_dir, contract)
    update_package_json_for_inspector(output_dir)

    # Always create page classes from the strict page-file contract first.
    # Locator seeds are Playwright-native and are written directly into src/pages/*.ts.
    deterministic_generate_pages(contract, output_dir)
    seed_playwright_locators(workspace, output_dir, module=module, apply=True, force=False)
    materialize_page_contract(workspace, output_dir, contract, flows)

    # Playwright generation is intentionally deterministic and contract-driven.
    # The NL Markdown/JSON is already the LLM/RAG layer.  This step must be fast,
    # grouped by source Java file, and impossible to drift from required page
    # methods/locators.
    deterministic_generate_specs(flows, contract, output_dir)
    ensure_spec_files_from_contract(output_dir, contract)
    write_execution_plan(flows, contract, output_dir)
    materialize_spec_referenced_methods(output_dir)
    self_heal_contract_page_methods(output_dir, contract)

    try:
        materialize_page_contract(workspace, output_dir, contract, flows)
        materialize_spec_referenced_methods(output_dir)
        self_heal_contract_page_methods(output_dir, contract)
        report = validate_playwright_project(workspace, output_dir, raise_on_error=True, module=module, source_files=source_files)
        write_json(output_dir / "source-map" / "strict-playwright-validation-report.json", report)
    except StrictValidationError as exc:
        console.print(f"[yellow]{exc}[/yellow]")
        console.print("[yellow]Repairing exact page-method coupling, regenerating deterministic strict Playwright files, and validating again.[/yellow]")
        repair_missing_page_methods_from_error(output_dir, str(exc))
        deterministic_generate_pages(contract, output_dir)
        seed_playwright_locators(workspace, output_dir, module=module, apply=True, force=True)
        materialize_page_contract(workspace, output_dir, contract, flows)
        deterministic_generate_specs(flows, contract, output_dir)
        ensure_spec_files_from_contract(output_dir, contract)
        write_execution_plan(flows, contract, output_dir)
        materialize_spec_referenced_methods(output_dir)
        materialize_page_contract(workspace, output_dir, contract, flows)
        materialize_spec_referenced_methods(output_dir)
        self_heal_contract_page_methods(output_dir, contract)
        try:
            report = validate_playwright_project(workspace, output_dir, raise_on_error=True, module=module, source_files=source_files)
        except StrictValidationError as second_exc:
            repair_missing_page_methods_from_error(output_dir, str(second_exc))
            materialize_spec_referenced_methods(output_dir)
            self_heal_contract_page_methods(output_dir, contract)
            report = validate_playwright_project(workspace, output_dir, raise_on_error=True, module=module, source_files=source_files)
        write_json(output_dir / "source-map" / "strict-playwright-validation-report.json", report)

    console.print(f"[green]Strict Playwright framework generated:[/green] {output_dir}")



def ensure_missing_flows_from_contract(workspace: Path, contract: dict[str, Any], flows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Create deterministic NL testcases for any contract tests not yet rendered.

    This safety net fixes older/stale workspaces where tests/*.java or root-level
    Java test files were indexed into the migration contract but did not yet have
    nl_flows/*.json and functional_testcases/*.md files.
    """
    existing_ids = {str(flow.get('id') or '') for flow in flows}
    missing = [test for test in contract.get('tests', []) or [] if str(test.get('id') or '') not in existing_ids]
    if not missing:
        return flows
    from .nl_extractor import deterministic_flow_for_test, normalize_flow, flow_file_stem, flow_to_teststeps_markdown
    chunks = read_jsonl(workspace / 'chunks.jsonl')
    chunks_by_key = {
        (str(c.get('file') or ''), str(c.get('className') or ''), str(c.get('methodName') or '')): c
        for c in chunks if c.get('kind') == 'test_method'
    }
    created: list[dict[str, Any]] = []
    for test_contract in missing:
        key = (str(test_contract.get('sourceFile') or ''), str(test_contract.get('sourceClass') or ''), str(test_contract.get('sourceMethod') or ''))
        test_chunk = chunks_by_key.get(key) or {
            'file': test_contract.get('sourceFile'),
            'className': test_contract.get('sourceClass'),
            'methodName': test_contract.get('sourceMethod'),
            'metadata': {'module': test_contract.get('module')},
            'annotations': test_contract.get('annotations', []),
            'summary': f"Synthetic deterministic flow for {test_contract.get('sourceClass')}.{test_contract.get('sourceMethod')}",
            'text': '',
        }
        flow = deterministic_flow_for_test(test_chunk, test_contract, contract)
        flow = normalize_flow(flow, test_chunk, test_contract, contract)
        flow['generationMode'] = 'deterministic-auto-created-by-generate-framework'
        flow['generationFingerprint'] = 'auto-from-contract'
        module_name = normalize_module_name(flow.get('module') or test_contract.get('module'))
        stem = flow_file_stem(flow.get('id'))
        json_path = workspace / 'nl_flows' / module_name / f'{stem}.json'
        md_path = workspace / 'functional_testcases' / module_name / f'{stem}.md'
        ensure_dir(json_path.parent)
        ensure_dir(md_path.parent)
        write_json(json_path, flow)
        md_path.write_text(flow_to_teststeps_markdown(flow), encoding='utf-8')
        created.append(flow)
    all_flows = load_flows(workspace)
    write_json(workspace / 'nl_flows_index.json', {'flows': all_flows})
    write_json(workspace / 'auto-created-functional-testcases-report.json', {
        'status': 'created',
        'createdFlowCount': len(created),
        'createdIds': [f.get('id') for f in created],
        'reason': 'generate-framework found contract tests without NL functional testcase files and created deterministic NL test steps.'
    })
    selected_ids = {str(t.get('id') or '') for t in contract.get('tests', [])}
    return [f for f in all_flows if str(f.get('id') or '') in selected_ids]


def clean_managed_output(output_dir: Path) -> None:
    """Remove stale generated files while preserving user secrets and installs.

    Many real failures came from reusing the same generated-playwright folder
    after changing filters/module/file selection. Old specs then referenced old
    page classes and strict validation reported missing methods. This function
    resets only generated/managed folders and preserves .env, auth state,
    node_modules, test-results, and reports.
    """
    output_dir = Path(output_dir)
    if not output_dir.exists():
        return
    managed_dirs = [
        "src/pages", "src/fixtures", "src/support", "tests", "tools",
        "functional_testcases", "test-data", "source-map", "docs",
        "locator-catalog",
    ]
    managed_files = ["package.json", "tsconfig.json", "playwright.config.ts", ".env.example", ".gitignore"]
    for rel in managed_dirs:
        path = output_dir / rel
        if path.exists():
            shutil.rmtree(path)
    for rel in managed_files:
        path = output_dir / rel
        if path.exists():
            path.unlink()


def write_execution_plan(flows: list[dict[str, Any]], contract: dict[str, Any], output_dir: Path) -> dict[str, Any]:
    tests_by_id = {str(t.get("id") or ""): t for t in contract.get("tests", []) or []}
    specs: dict[str, dict[str, Any]] = {}
    for flow in flows:
        test = tests_by_id.get(str(flow.get("id") or "")) or contract_for_test(contract, flow.get("sourceTestClass"), flow.get("sourceMethod"), flow.get("id"), source_file=flow.get("sourceFile")) or {}
        spec = str(test.get("targetSpec") or flow.get("targetPlaywrightSpec") or "tests/generated.spec.ts")
        item = specs.setdefault(spec, {"targetSpec": spec, "sourceTestFile": test.get("sourceFile") or flow.get("sourceFile"), "tests": []})
        steps = []
        for step in flow.get("steps", []) or []:
            if not isinstance(step, dict):
                continue
            steps.append({
                "step": step.get("step"),
                "page": step.get("page"),
                "function": step.get("function"),
                "action": step.get("action"),
            })
        item["tests"].append({
            "id": flow.get("id"),
            "sourceClass": flow.get("sourceTestClass") or test.get("sourceClass"),
            "sourceMethod": flow.get("sourceMethod") or test.get("sourceMethod"),
            "targetTestTitle": test.get("targetTestTitle") or flow.get("title"),
            "calledPageMethods": test.get("calledPageMethods", []),
            "orderedNlSteps": steps,
        })
    plan = {
        "status": "planned",
        "rule": "This execution plan is the shared source used by spec generation, page-method materialization, and strict validation.",
        "specFileCount": len(specs),
        "testBlockCount": sum(len(v.get("tests", [])) for v in specs.values()),
        "specs": list(specs.values()),
    }
    ensure_dir(output_dir / "source-map")
    write_json(output_dir / "source-map" / "playwright-execution-plan.json", plan)
    return plan

def load_flows(workspace: Path, module: str | None = None, source_files: list[str] | None = None) -> list[dict[str, Any]]:
    flow_dir = workspace / "nl_flows"
    flows: list[dict[str, Any]] = []
    if flow_dir.exists():
        flows = [read_json(p) for p in sorted(flow_dir.rglob("*.json"))]
    elif (workspace / "nl_flows_index.json").exists():
        flows = read_json(workspace / "nl_flows_index.json").get("flows", [])
    if module:
        module_name = normalize_module_name(module)
        flows = [f for f in flows if module_matches(flow_module(f), module_name)]
    if source_files:
        flows = [f for f in flows if source_files_match(f.get("sourceFile"), source_files) or source_files_match(f.get("oneToOneMapping", {}).get("sourceTestFile"), source_files)]
    return flows


def copy_functional_testcases(workspace: Path, output_dir: Path, module: str | None = None, source_files: list[str] | None = None, flows: list[dict[str, Any]] | None = None) -> None:
    src = workspace / "functional_testcases"
    dst = ensure_dir(output_dir / "functional_testcases")
    if not src.exists():
        return
    if source_files and flows is not None:
        copied: set[str] = set()
        for flow in flows:
            rel_text = str(flow.get("oneToOneMapping", {}).get("targetFunctionalTestcase") or flow.get("targetFunctionalTestcase") or "")
            rel_text = rel_text.replace("\\", "/")
            rel_text = rel_text[len("functional_testcases/"):] if rel_text.startswith("functional_testcases/") else rel_text
            if not rel_text:
                continue
            p = src / rel_text
            if p.exists() and str(p) not in copied:
                target = dst / rel_text
                ensure_dir(target.parent)
                shutil.copy2(p, target)
                copied.add(str(p))
        return
    module_name = normalize_module_name(module) if module else None
    if module_name and (src / module_name).exists():
        target_module_dir = ensure_dir(dst / module_name)
        for p in sorted((src / module_name).glob("*.md")):
            shutil.copy2(p, target_module_dir / p.name)
        return
    for p in sorted(src.rglob("*.md")):
        rel = p.relative_to(src)
        ensure_dir((dst / rel).parent)
        shutil.copy2(p, dst / rel)


def copy_source_map(workspace: Path, output_dir: Path, *, contract: dict[str, Any] | None = None, full_contract: dict[str, Any] | None = None) -> None:
    dst = ensure_dir(output_dir / "source-map")
    for name in ["migration-contract.md", "manifest.json"]:
        src = workspace / name
        if src.exists():
            shutil.copy2(src, dst / name)
    if contract is not None:
        write_json(dst / "migration-contract.json", contract)
    else:
        src = workspace / "migration-contract.json"
        if src.exists():
            shutil.copy2(src, dst / "migration-contract.json")
    if full_contract is not None:
        write_json(dst / "migration-contract.full.json", full_contract)


def deterministic_generate_pages(contract: dict[str, Any], output_dir: Path) -> None:
    for page in contract.get("pages", []) or []:
        rel = page.get("targetFile")
        if not rel:
            continue
        path = output_dir / rel
        ensure_dir(path.parent)
        path.write_text(deterministic_page_class_from_contract(page), encoding="utf-8")


def deterministic_generate_specs(flows: list[dict[str, Any]], contract: dict[str, Any], output_dir: Path) -> None:
    """Generate one spec file per original Java test source file.

    Multiple NL flows with the same targetSpec are grouped into one .spec.ts,
    so LoginPageTest.java containing test1/test2/test3 becomes one
    LoginPageTest.spec.ts with three Playwright test() blocks.
    """
    grouped: dict[str, list[dict[str, Any]]] = {}
    for flow in flows:
        test_contract = contract_for_test(contract, flow.get("sourceTestClass"), flow.get("sourceMethod"), flow.get("id"), source_file=flow.get("sourceFile")) or {}
        rel = str(test_contract.get("targetSpec") or flow.get("targetPlaywrightSpec") or f"tests/{flow.get('id', 'Generated')}.spec.ts")
        grouped.setdefault(rel, []).append(flow)
    for rel, group in sorted(grouped.items()):
        path = output_dir / rel
        ensure_dir(path.parent)
        path.write_text(deterministic_spec_file_from_flows(group, contract, rel), encoding="utf-8")


def ensure_contract_outputs(flows: list[dict[str, Any]], contract: dict[str, Any], output_dir: Path) -> None:
    for page in contract.get("pages", []) or []:
        rel = page.get("targetFile")
        if rel and not (output_dir / rel).exists():
            path = output_dir / rel
            ensure_dir(path.parent)
            path.write_text(deterministic_page_class_from_contract(page), encoding="utf-8")
    grouped: dict[str, list[dict[str, Any]]] = {}
    for flow in flows:
        test_contract = contract_for_test(contract, flow.get("sourceTestClass"), flow.get("sourceMethod"), flow.get("id"), source_file=flow.get("sourceFile")) or {}
        rel = str(test_contract.get("targetSpec") or flow.get("targetPlaywrightSpec") or "")
        if rel:
            grouped.setdefault(rel, []).append(flow)
    for rel, group in grouped.items():
        if not (output_dir / rel).exists():
            path = output_dir / rel
            ensure_dir(path.parent)
            path.write_text(deterministic_spec_file_from_flows(group, contract, rel), encoding="utf-8")


def llm_generate(workspace: Path, output_dir: Path, flows: list[dict[str, Any]], contract: dict[str, Any], settings: Settings) -> None:
    require_api_keys(settings, need_chat=True, need_embeddings=True)
    embedder = EmbeddingClient(settings)
    store = LocalVectorStore(workspace / "vector_store.json")
    llm = DeepSeekClient(settings)

    for flow in flows:
        test_contract = contract_for_test(contract, flow.get("sourceTestClass"), flow.get("sourceMethod"), flow.get("id"), source_file=flow.get("sourceFile")) or {}
        query = json.dumps({"flow": flow, "contract": test_contract}, ensure_ascii=False)[:5000]
        hits = store.search(query, embedder, top_k=settings.rag_top_k)
        context = "\n\n".join(
            f"[kind={h.chunk.get('kind')} file={h.chunk.get('file')} class={h.chunk.get('className')} method={h.chunk.get('methodName')}]\n"
            f"summary={h.chunk.get('summary')}\nmetadata={h.chunk.get('metadata')}\ntext={str(h.chunk.get('text'))[:3000]}"
            for h in hits
        )
        user_prompt = f"""
Generate Playwright TypeScript files for this natural-language functional flow.

STRICT GLOBAL CONTRACT:
{json.dumps(contract, indent=2, ensure_ascii=False)[:12000]}

STRICT CONTRACT FOR THIS FLOW:
{json.dumps(test_contract, indent=2, ensure_ascii=False)}

FLOW JSON:
{json.dumps(flow, indent=2, ensure_ascii=False)}

RAG SOURCE EVIDENCE:
{context}

Existing project conventions:
- Page files must go under src/pages/*.ts and target paths must match the contract.
- Tests must go under tests/*.spec.ts and target paths must match the contract.
- Test data helper is src/fixtures/testData.ts with getTestData() and getBaseUrl().
- Semantic helper is src/support/semanticActions.ts.
- Keep generated code simple, type-safe, and Playwright-native.
""".strip()
        console.print(f"[bold]Generating strict Playwright files from NL flow:[/bold] {flow.get('id')}")
        try:
            result = llm.chat_json(PLAYWRIGHT_SYSTEM_PROMPT, user_prompt)
            files = result.get("files", [])
            if not isinstance(files, list) or not files:
                raise ValueError("LLM returned no files")
            for item in files:
                rel = str(item.get("path", "")).strip().replace("\\", "/")
                content = str(item.get("content", ""))
                if not rel or not content:
                    continue
                if not is_allowed_contract_path(rel, flow, test_contract, contract):
                    console.print(f"[yellow]Skipping non-contract file path from LLM:[/yellow] {rel}")
                    continue
                if contains_selenium_flavor(content):
                    console.print(f"[yellow]Skipping Selenium-flavored LLM output:[/yellow] {rel}")
                    continue
                path = output_dir / rel
                ensure_dir(path.parent)
                path.write_text(content, encoding="utf-8")
        except Exception as exc:
            console.print(f"[yellow]LLM generation failed for {flow.get('id')}: {exc}. Using deterministic strict file for this flow.[/yellow]")
            rel = test_contract.get("targetSpec") or flow.get("targetPlaywrightSpec") or f"tests/{flow.get('id', 'Generated')}.spec.ts"
            path = output_dir / rel
            ensure_dir(path.parent)
            path.write_text(deterministic_spec_from_contract(flow, test_contract, contract), encoding="utf-8")


def is_allowed_contract_path(rel: str, flow: dict[str, Any], test_contract: dict[str, Any], contract: dict[str, Any]) -> bool:
    if rel.startswith("/") or ".." in Path(rel).parts:
        return False
    allowed = {str(p.get("targetFile")) for p in contract.get("pages", []) or [] if p.get("targetFile")}
    if test_contract.get("targetSpec"):
        allowed.add(str(test_contract.get("targetSpec")))
    if flow.get("targetPlaywrightSpec"):
        allowed.add(str(flow.get("targetPlaywrightSpec")))
    return rel in allowed


def contains_selenium_flavor(content: str) -> bool:
    lower = content.lower()
    forbidden = ["selenium", "webdriver", "webelement", "pagefactory", "@findby", "testng", "org.openqa", "driver.", "by."]
    return any(token in lower for token in forbidden)
