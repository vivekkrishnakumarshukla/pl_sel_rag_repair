from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from rich.console import Console

from ..config import Settings, require_api_keys
from ..embeddings import EmbeddingClient
from ..llm import DeepSeekClient
from ..templates.prompts import NL_SYSTEM_PROMPT
from ..utils.fs import ensure_dir, read_jsonl, safe_name, write_json
from ..vector_store import LocalVectorStore
from .contract import contract_for_test, load_contract
from .module_utils import filter_contract_for_module, filter_contract_for_source_files, module_matches, normalize_module_name, source_files_match, normalize_source_file
from .strict_validator import validate_nl_flows

console = Console()



def extract_natural_language_flows(
    workspace: str | Path,
    settings: Settings,
    module: str | None = None,
    source_files: list[str] | None = None,
    *,
    workers: int | None = None,
    force: bool | None = None,
    cache_enabled: bool | None = None,
    fast_deterministic: bool = False,
) -> list[dict[str, Any]]:
    """Generate strict NL functional testcases quickly and safely.

    Performance rules:
    - one source @Test still maps to one NL flow and one Markdown testcase
    - unchanged tests are reused from cache
    - changed tests are generated concurrently with independent RAG + LLM calls
    - strict validation still runs after all files are written
    """
    workspace = Path(workspace)
    chunks = read_jsonl(workspace / "chunks.jsonl")
    if not chunks:
        raise FileNotFoundError(f"No chunks found. Run ingest first: {workspace / 'chunks.jsonl'}")

    test_chunks = [c for c in chunks if c.get("kind") == "test_method"]
    if not test_chunks:
        raise RuntimeError("No TestNG @Test methods detected. Check project structure or parser output.")

    full_contract = load_contract(workspace)
    contract = filter_contract_for_module(full_contract, module)
    contract = filter_contract_for_source_files(contract, source_files)
    if module or source_files:
        module_name = normalize_module_name(module) if module else None
        allowed_ids = {(t.get("sourceClass"), t.get("sourceMethod")) for t in contract.get("tests", [])}
        filtered_tests: list[dict[str, Any]] = []
        for c in test_chunks:
            identity_match = (c.get("className"), c.get("methodName")) in allowed_ids
            module_match = module_matches(c.get("metadata", {}).get("module"), module_name) if module_name else True
            file_match = source_files_match(c.get("file"), source_files) if source_files else True
            if identity_match or (module_match and file_match):
                filtered_tests.append(c)
        test_chunks = filtered_tests
        if not test_chunks:
            filter_bits = []
            if module_name:
                filter_bits.append(f"module={module_name}")
            if source_files:
                filter_bits.append("java-file=" + ", ".join(normalize_source_file(f) for f in source_files))
            raise RuntimeError("No source @Test methods detected for filter: " + "; ".join(filter_bits))

    require_api_keys(settings, need_chat=not fast_deterministic, need_embeddings=not fast_deterministic)
    store = LocalVectorStore(workspace / "vector_store.json")
    json_root_dir = ensure_dir(workspace / "nl_flows")
    md_root_dir = ensure_dir(workspace / "functional_testcases")

    selected_workers = max(1, int(workers or settings.nl_max_workers or 1))
    use_cache = settings.nl_cache_enabled if cache_enabled is None else cache_enabled
    force_regenerate = settings.nl_force_regenerate if force is None else force

    ordered_tests = sorted(test_chunks, key=lambda x: (x.get("file") or "", x.get("className") or "", x.get("methodName") or ""))
    console.print(
        f"[bold]Generating strict NL flow(s):[/bold] {len(ordered_tests)} test(s), "
        f"workers={selected_workers}, cache={'on' if use_cache else 'off'}, "
        f"force={'yes' if force_regenerate else 'no'}, strategy={'deterministic' if fast_deterministic else 'llm-rag'}" +
        (f" [module={normalize_module_name(module)}]" if module else "") + (f" [java-file={', '.join(normalize_source_file(f) for f in source_files)}]" if source_files else "")
    )

    flows: list[dict[str, Any]] = []
    cache_hits = 0
    generated = 0

    def run_one(test: dict[str, Any]) -> dict[str, Any]:
        return generate_or_load_flow_for_test(
            workspace=workspace,
            settings=settings,
            store=store,
            contract=contract,
            test=test,
            module=module,
            source_files=source_files,
            cache_enabled=use_cache,
            force=force_regenerate,
            fast_deterministic=fast_deterministic,
        )

    if selected_workers == 1 or len(ordered_tests) == 1:
        for test in ordered_tests:
            result = run_one(test)
            flows.append(result)
            cache_hits += 1 if result.get("_cacheHit") else 0
            generated += 0 if result.get("_cacheHit") else 1
    else:
        with ThreadPoolExecutor(max_workers=selected_workers) as pool:
            future_map = {pool.submit(run_one, test): test for test in ordered_tests}
            for future in as_completed(future_map):
                test = future_map[future]
                try:
                    result = future.result()
                except Exception as exc:
                    raise RuntimeError(f"Failed to generate NL testcase for {test.get('className')}.{test.get('methodName')}: {exc}") from exc
                flows.append(result)
                cache_hits += 1 if result.get("_cacheHit") else 0
                generated += 0 if result.get("_cacheHit") else 1

    flows.sort(key=lambda f: str(f.get("id") or ""))
    for flow in flows:
        flow.pop("_cacheHit", None)
        name = flow_file_stem(flow["id"])
        flow_module = normalize_module_name(flow.get("module") or module)
        json_out_dir = ensure_dir(json_root_dir / flow_module)
        md_out_dir = ensure_dir(md_root_dir / flow_module)
        write_json(json_out_dir / f"{name}.json", flow)
        (md_out_dir / f"{name}.md").write_text(flow_to_teststeps_markdown(flow), encoding="utf-8")

    all_flows = load_all_flow_json(workspace)
    write_json(workspace / "nl_flows_index.json", {"flows": all_flows})
    write_json(workspace / "functional_testcases_generation_report.json", {
        "status": "passed",
        "module": normalize_module_name(module) if module else "all",
        "sourceFiles": [normalize_source_file(f) for f in source_files] if source_files else [],
        "totalFlows": len(flows),
        "generated": generated,
        "cacheHits": cache_hits,
        "workers": selected_workers,
        "cacheEnabled": use_cache,
        "forceRegenerate": force_regenerate,
        "strategy": "deterministic" if fast_deterministic else "llm-rag",
        "note": "One Java @Test method remains mapped to exactly one NL flow and one Markdown testcase; one Java test file maps to one grouped Playwright spec.",
    })
    validate_nl_flows(workspace, raise_on_error=True, module=module, source_files=source_files)
    console.print(f"[green]Generated and validated {len(flows)} strict functional flow(s).[/green] [cache hits={cache_hits}, generated={generated}]")
    return flows


def generate_or_load_flow_for_test(
    *,
    workspace: Path,
    settings: Settings,
    store: LocalVectorStore,
    contract: dict[str, Any],
    test: dict[str, Any],
    module: str | None,
    source_files: list[str] | None,
    cache_enabled: bool,
    force: bool,
    fast_deterministic: bool = False,
) -> dict[str, Any]:
    test_contract = contract_for_test(contract, test.get("className"), test.get("methodName"), source_file=test.get("file")) or {}
    fingerprint = flow_fingerprint(test, test_contract, settings, strategy="deterministic" if fast_deterministic else "llm-rag")
    module_name = normalize_module_name(test_contract.get("module") or module or test.get("metadata", {}).get("module"))
    flow_id = test_contract.get("id") or f"{safe_name(str(test.get('className') or 'GeneratedTest'), 'GeneratedTest')}_{test.get('methodName') or 'generatedTest'}"
    stem = flow_file_stem(flow_id)
    existing_path = workspace / "nl_flows" / module_name / f"{stem}.json"
    cache_path = workspace / ".cache" / "nl_flows" / module_name / f"{stem}.{fingerprint}.json"

    if cache_enabled and not force:
        for candidate in (existing_path, cache_path):
            if candidate.exists():
                try:
                    cached = json.loads(candidate.read_text(encoding="utf-8"))
                    if cached.get("generationFingerprint") == fingerprint:
                        cached["_cacheHit"] = True
                        return cached
                except Exception:
                    pass

    if fast_deterministic:
        flow = deterministic_flow_for_test(test, test_contract, contract)
        flow = normalize_flow(flow, test, test_contract, contract)
        flow["generationFingerprint"] = fingerprint
        flow["generationMode"] = "deterministic-file-filter" if source_files else "deterministic-contract"
        flow["generationCacheKey"] = cache_path.name
        flow["_cacheHit"] = False
        if cache_enabled:
            ensure_dir(cache_path.parent)
            write_json(cache_path, {k: v for k, v in flow.items() if k != "_cacheHit"})
        return flow

    embedder = EmbeddingClient(settings)
    llm = DeepSeekClient(settings)
    query = build_query_for_test(test)
    hits = store.search(query, embedder, top_k=settings.rag_top_k)
    context = format_context(hits)
    user_prompt = f"""
Convert this Selenium Java TestNG test into a natural-language functional test flow.

STRICT ONE-TO-ONE MAPPING CONTRACT FOR THIS TEST:
{test_contract}

sourceFile: {test.get('file')}
className: {test.get('className')}
methodName: {test.get('methodName')}
annotations: {test.get('annotations')}
summary: {test.get('summary')}
methodCalls: {test.get('metadata', {}).get('calls', [])}

TEST METHOD SOURCE:
```java
{test.get('text')}
```

RETRIEVED PAGE/DATA CONTEXT:
{context}
""".strip()
    console.print(f"[bold]Generating strict NL flow:[/bold] {test.get('className')}.{test.get('methodName')}" + (f" [module={normalize_module_name(module)}]" if module else "") + (f" [java-file={', '.join(normalize_source_file(f) for f in source_files)}]" if source_files else ""))
    flow = llm.chat_json(NL_SYSTEM_PROMPT, user_prompt)
    flow = normalize_flow(flow, test, test_contract, contract)
    flow["generationFingerprint"] = fingerprint
    flow["generationMode"] = "parallel-cached-rag-file-filter" if source_files else "parallel-cached-rag"
    flow["generationCacheKey"] = cache_path.name
    flow["_cacheHit"] = False
    if cache_enabled:
        ensure_dir(cache_path.parent)
        write_json(cache_path, {k: v for k, v in flow.items() if k != "_cacheHit"})
    return flow


def flow_fingerprint(test: dict[str, Any], test_contract: dict[str, Any], settings: Settings, strategy: str = "llm-rag") -> str:
    payload = {
        "promptVersion": "nl-functional-teststeps-v4-file-filter-fast",
        "strategy": strategy,
        "sourceFile": test.get("file"),
        "className": test.get("className"),
        "methodName": test.get("methodName"),
        "annotations": test.get("annotations"),
        "summary": test.get("summary"),
        "text": test.get("text"),
        "metadata": test.get("metadata"),
        "contract": test_contract,
        "ragTopK": settings.rag_top_k,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def load_all_flow_json(workspace: Path) -> list[dict[str, Any]]:
    flow_root = workspace / "nl_flows"
    if not flow_root.exists():
        return []
    flows: list[dict[str, Any]] = []
    for path in sorted(flow_root.rglob("*.json")):
        try:
            import json
            flows.append(json.loads(path.read_text(encoding="utf-8")))
        except Exception:
            continue
    return flows


def flow_file_stem(value: object) -> str:
    """Preserve one-to-one traceable IDs such as LoginTest_validUserCanLogin."""
    import re
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "Flow")).strip("._-")
    return stem or "Flow"



def deterministic_flow_for_test(test: dict[str, Any], test_contract: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    """Very fast NL flow creation from strict contract evidence, without an LLM call.

    This is useful for large projects while debugging one Java file. It preserves
    one-to-one mapping and page-function traceability. Use normal LLM-RAG mode
    when you want richer prose.
    """
    source_class = str(test.get("className") or "GeneratedTest")
    source_method = str(test.get("methodName") or "generatedTest")
    title = test_contract.get("targetTestTitle") or humanize_function(source_method).title()
    page_functions = []
    for called in test_contract.get("calledPageMethods", []) or []:
        page_functions.append({
            "page": called.get("targetPage"),
            "function": called.get("targetMethod"),
            "sourcePage": called.get("sourcePage"),
            "sourceFunction": called.get("sourceMethod"),
            "purpose": "Business action preserved from the selected Java test file.",
            "targetFile": called.get("targetFile"),
        })
    steps = steps_from_page_functions(page_functions) if page_functions else [
        {"step": 1, "page": "ApplicationPage", "function": "performAction", "action": f"Execute the behavior represented by {source_class}.{source_method}.", "data": "Mapped YAML data / test parameters where applicable", "expected": "The expected business result is available for assertion."}
    ]
    return {
        "id": test_contract.get("id") or f"{safe_name(source_class, 'GeneratedTest')}_{source_method}",
        "title": title,
        "sourceTestClass": source_class,
        "sourceMethod": source_method,
        "sourceFile": test.get("file"),
        "summary": f"Validate {humanize_function(source_method).lower()} using the selected Java source file as evidence, with Selenium-specific implementation details removed.",
        "dataProviders": test_contract.get("dataProviders", []),
        "dataRefs": test_contract.get("dataProviders", []),
        "pageFunctions": page_functions,
        "steps": steps,
        "integrationSteps": normalize_integration_steps([], test_contract),
        "assertions": ["The expected functional result from the source test is satisfied."],
        "tags": ["generated", "file-scoped", "deterministic"],
        "evidenceGaps": [] if page_functions else ["No matching page methods were detected from source method calls; review the generated steps manually."],
    }

def normalize_flow(flow: dict[str, Any], test: dict[str, Any], test_contract: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    """Force the LLM output to obey the strict one-to-one mapping contract."""
    source_class = str(test.get("className") or "GeneratedTest")
    source_method = str(test.get("methodName") or "generatedTest")
    flow_id = test_contract.get("id") or f"{safe_name(source_class, 'GeneratedTest')}_{source_method}"
    flow["id"] = flow_id
    flow["sourceTestClass"] = source_class
    flow["sourceMethod"] = source_method
    flow["sourceFile"] = test.get("file")
    module_name = normalize_module_name(test_contract.get("module") or test.get("metadata", {}).get("module"))
    flow["module"] = module_name
    flow["sourceModule"] = module_name
    flow["targetPlaywrightSpec"] = test_contract.get("targetSpec")
    flow["targetFunctionalTestcase"] = test_contract.get("targetFunctionalTestcase")
    flow["strictMode"] = True
    flow["oneToOneMapping"] = {
        "sourceTestFile": test.get("file"),
        "sourceTestClass": source_class,
        "sourceTestMethod": source_method,
        "module": module_name,
        "targetFunctionalTestcase": test_contract.get("targetFunctionalTestcase") or f"functional_testcases/{module_name}/{flow_file_stem(flow_id)}.md",
        "targetNaturalLanguageJson": test_contract.get("targetNaturalLanguageJson") or f"nl_flows/{module_name}/{flow_file_stem(flow_id)}.json",
        "targetPlaywrightSpec": test_contract.get("targetSpec"),
        "rule": "one Java @Test method -> one NL flow -> one Playwright test() block inside the source-file spec",
    }

    if not flow.get("title"):
        flow["title"] = test_contract.get("targetTestTitle") or source_method
    if not flow.get("summary"):
        flow["summary"] = f"Functional behavior covered by source test {source_class}.{source_method}."

    existing_page_functions = flow.get("pageFunctions") if isinstance(flow.get("pageFunctions"), list) else []
    seen = {(str(p.get("page")), str(p.get("function"))) for p in existing_page_functions if isinstance(p, dict)}
    for called in test_contract.get("calledPageMethods", []) or []:
        key = (str(called.get("targetPage")), str(called.get("targetMethod")))
        if key not in seen:
            existing_page_functions.append({
                "page": called.get("targetPage"),
                "function": called.get("targetMethod"),
                "sourcePage": called.get("sourcePage"),
                "sourceFunction": called.get("sourceMethod"),
                "purpose": "Business action called by the source test and preserved in the Playwright page object.",
                "targetFile": called.get("targetFile"),
            })
            seen.add(key)
    flow["pageFunctions"] = existing_page_functions

    steps = flow.get("steps") if isinstance(flow.get("steps"), list) else []
    normalized_steps: list[dict[str, Any]] = []
    for i, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            continue
        step["step"] = int(step.get("step") or i)
        step.setdefault("page", infer_page(existing_page_functions))
        step.setdefault("function", infer_function(existing_page_functions))
        step.setdefault("action", f"Perform step {i} from source test {source_method}.")
        step.setdefault("expected", "The step completes successfully.")
        normalized_steps.append(step)

    if should_replace_with_page_function_steps(normalized_steps, existing_page_functions):
        normalized_steps = steps_from_page_functions(existing_page_functions)

    if not normalized_steps:
        normalized_steps = [
            {"step": 1, "page": "ApplicationPage", "function": "open", "action": "Open the application under test.", "data": "BASE_URL", "expected": "The application is displayed."},
        ]
    flow["steps"] = normalized_steps
    flow["integrationSteps"] = normalize_integration_steps(flow.get("integrationSteps"), test_contract)
    flow.setdefault("assertions", [])
    flow.setdefault("tags", [])
    flow.setdefault("evidenceGaps", [])
    flow["sourceContractVersion"] = contract.get("version")
    return flow



def normalize_integration_steps(raw_steps: object, test_contract: dict[str, Any]) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    if isinstance(raw_steps, list):
        for item in raw_steps:
            if isinstance(item, dict):
                kind = str(item.get("type") or item.get("kind") or "").lower()
                if kind in {"api", "db", "database"}:
                    steps.append({
                        "type": "db" if kind == "database" else kind,
                        "purpose": str(item.get("purpose") or "Prepare or verify backend state"),
                        "sourceEvidence": str(item.get("sourceEvidence") or item.get("evidence") or "Source support method"),
                        "safeTargetHelper": str(item.get("safeTargetHelper") or ("db fixture" if kind in {"db", "database"} else "api fixture")),
                    })
    if steps:
        return steps
    for hint in test_contract.get("integrationHints", []) or []:
        if hint.get("hasJdbc"):
            steps.append({
                "type": "db",
                "purpose": "Prepare or verify database-backed state required by the functional journey.",
                "sourceEvidence": str(hint.get("source") or hint.get("sourceFile") or "JDBC evidence"),
                "safeTargetHelper": "db fixture",
            })
        if hint.get("hasApiCalls"):
            steps.append({
                "type": "api",
                "purpose": "Prepare or verify service/API state required by the functional journey.",
                "sourceEvidence": str(hint.get("source") or hint.get("sourceFile") or "API evidence"),
                "safeTargetHelper": "api fixture",
            })
    return steps


def should_replace_with_page_function_steps(steps: list[dict[str, Any]], page_functions: list[dict[str, Any]]) -> bool:
    if not page_functions:
        return False
    if not steps:
        return True
    page_set = {str(pf.get("page") or "") for pf in page_functions}
    function_set = {str(pf.get("function") or "") for pf in page_functions}
    matched = sum(1 for step in steps if str(step.get("page") or "") in page_set and str(step.get("function") or "") in function_set)
    generic = sum(1 for step in steps if str(step.get("page") or "").lower() in {"application", "applicationpage", ""})
    return matched == 0 or generic >= max(1, len(steps) // 2)


def steps_from_page_functions(page_functions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for index, pf in enumerate(page_functions, start=1):
        page = str(pf.get("page") or "ApplicationPage")
        function = str(pf.get("function") or "performAction")
        action = f"Execute {humanize_function(function)} on {humanize_function(page)}."
        data = "BASE_URL" if function.lower() in {"open", "launch", "navigate", "goto"} else "Mapped YAML data / test parameters where applicable"
        expected = "The page is displayed." if function.lower() in {"open", "launch", "navigate", "goto"} else "The action completes successfully and the expected page state is available."
        if any(word in function.lower() for word in ["verify", "assert", "check", "validate", "display", "title", "message", "count", "get"]):
            expected = "The expected result is visible or available for assertion."
        steps.append({
            "step": index,
            "page": page,
            "function": function,
            "action": action,
            "data": data,
            "expected": expected,
        })
    return steps


def humanize_function(value: str) -> str:
    import re
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(value or "")).replace("_", " ").replace("-", " ")
    return " ".join(text.split()).strip() or str(value)


def infer_page(page_functions: list[dict[str, Any]]) -> str:
    return str(page_functions[0].get("page") or "ApplicationPage") if page_functions else "ApplicationPage"


def infer_function(page_functions: list[dict[str, Any]]) -> str:
    return str(page_functions[0].get("function") or "performAction") if page_functions else "performAction"


def build_query_for_test(test: dict[str, Any]) -> str:
    return "\n".join([
        str(test.get("className", "")),
        str(test.get("methodName", "")),
        str(test.get("summary", "")),
        " ".join(str(c) for c in test.get("metadata", {}).get("calls", [])),
        str(test.get("text", ""))[:3000],
    ])


def format_context(hits) -> str:
    parts: list[str] = []
    for i, h in enumerate(hits, start=1):
        c = h.chunk
        parts.append(f"""
[Context {i} | score={h.score:.3f} | kind={c.get('kind')} | file={c.get('file')} | class={c.get('className')} | method={c.get('methodName')}]
Summary: {c.get('summary')}
Metadata: {c.get('metadata')}
Text:
{str(c.get('text', ''))[:5000]}
""".strip())
    return "\n\n".join(parts)


def flow_to_teststeps_markdown(flow: dict[str, Any]) -> str:
    """Render a clean business-readable test case in test-steps format.

    JSON flow files are kept internal under workspace/nl_flows. The Markdown file
    under workspace/functional_testcases is the user-facing functional test case.
    """
    flow_id = str(flow.get("id") or "GeneratedFlow")
    title = clean_md_text(str(flow.get("title") or flow_id))
    lines = [f"# {title}", ""]
    lines.append("## Test Case Metadata")
    lines.append("")
    lines.append(f"- **Test Case ID:** `{flow_id}`")
    lines.append(f"- **Source Test Class:** `{flow.get('sourceTestClass', '')}`")
    lines.append(f"- **Source Test Method:** `{flow.get('sourceMethod', '')}`")
    lines.append(f"- **Module:** `{flow.get('module', 'root')}`")
    lines.append(f"- **Target Playwright Spec:** `{flow.get('targetPlaywrightSpec', '')}`")
    if flow.get("tags"):
        lines.append(f"- **Tags:** {', '.join(str(t) for t in flow.get('tags', []))}")
    lines.append("")

    if flow.get("summary"):
        lines.append("## Functional Objective")
        lines.append("")
        lines.append(clean_md_text(str(flow.get("summary"))))
        lines.append("")

    data_refs = flow.get("dataRefs") or flow.get("dataProviders") or []
    if data_refs:
        lines.append("## Test Data References")
        lines.append("")
        for item in data_refs:
            lines.append(f"- `{item}`")
        lines.append("")

    if flow.get("integrationSteps"):
        lines.append("## DB / API Integration Steps")
        lines.append("")
        lines.append("| Type | Purpose | Source Evidence | Playwright Helper |")
        lines.append("|---|---|---|---|")
        for item in flow.get("integrationSteps", []):
            if not isinstance(item, dict):
                continue
            lines.append(f"| `{clean_md_cell(item.get('type', ''))}` | {clean_md_cell(item.get('purpose', ''))} | {clean_md_cell(item.get('sourceEvidence', ''))} | `{clean_md_cell(item.get('safeTargetHelper', ''))}` |")
        lines.append("")

    lines.append("## Test Steps")
    lines.append("")
    lines.append("| Step | Page | Function | Action | Test Data | Expected Result |")
    lines.append("|---:|---|---|---|---|---|")
    for index, step in enumerate(flow.get("steps", []) or [], start=1):
        if not isinstance(step, dict):
            continue
        step_no = step.get("step") or index
        page = clean_md_cell(step.get("page", ""))
        function = clean_md_cell(step.get("function", ""))
        action = clean_md_cell(step.get("action", ""))
        data = clean_md_cell(step.get("data", ""))
        expected = clean_md_cell(step.get("expected", ""))
        lines.append(f"| {step_no} | `{page}` | `{function}` | {action} | {data or '-'} | {expected} |")

    if flow.get("assertions"):
        lines.append("")
        lines.append("## Final Assertions")
        lines.append("")
        for assertion in flow.get("assertions", []):
            lines.append(f"- {clean_md_text(str(assertion))}")

    if flow.get("pageFunctions"):
        lines.append("")
        lines.append("## Page Function Traceability")
        lines.append("")
        lines.append("| Source Page Function | Target Page Function | Target File |")
        lines.append("|---|---|---|")
        for pf in flow.get("pageFunctions", []):
            if not isinstance(pf, dict):
                continue
            source = f"{pf.get('sourcePage', '')}.{pf.get('sourceFunction', '')}".strip('.')
            target = f"{pf.get('page', '')}.{pf.get('function', '')}".strip('.')
            lines.append(f"| `{clean_md_cell(source)}` | `{clean_md_cell(target)}` | `{clean_md_cell(pf.get('targetFile', ''))}` |")

    if flow.get("evidenceGaps"):
        lines.append("")
        lines.append("## Evidence Gaps / Assumptions")
        lines.append("")
        for gap in flow.get("evidenceGaps", []):
            lines.append(f"- {clean_md_text(str(gap))}")

    lines.append("")
    return "\n".join(lines)


def clean_md_text(value: str) -> str:
    replacements = {
        "Selenium Java TestNG": "source Java",
        "Selenium Java": "source Java",
        "Selenium": "source",
        "TestNG": "test framework",
        "WebDriver": "browser",
        "WebElement": "element",
        "PageFactory": "page object setup",
        "@FindBy": "locator metadata",
    }
    text = str(value).replace("\n", " ").strip()
    for old, new in replacements.items():
        text = text.replace(old, new).replace(old.lower(), new)
    return " ".join(text.split())


def clean_md_cell(value: Any) -> str:
    text = clean_md_text(str(value or ""))
    return text.replace("|", "\\|")
