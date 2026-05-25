from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from rich.console import Console

from ..config import Settings, require_api_keys, ConfigError
from ..llm import DeepSeekClient
from ..utils.fs import ensure_dir

console = Console()

REPAIR_SYSTEM = """
You are a senior Playwright TypeScript repair agent.
Given TypeScript compiler output and file contents, return JSON patches.
Rules:
- Output valid JSON only.
- Do not rewrite unrelated files.
- Preserve the generated framework structure.
- Fix TypeScript syntax/import/type errors.
Schema:
{
  "patches": [
    {"path": "tests/example.spec.ts", "content": "full corrected file content"}
  ],
  "summary": "what was fixed"
}
""".strip()


def repair_playwright(workspace: str | Path, output_dir: str | Path, settings: Settings) -> dict[str, Any]:
    output_dir = Path(output_dir)
    if not output_dir.exists():
        raise FileNotFoundError(output_dir)

    result = run_typecheck(output_dir)
    if result["returncode"] == 0:
        console.print("[green]TypeScript typecheck passed. No repair needed.[/green]")
        return {"status": "passed", "details": result}

    if settings.offline_mode:
        console.print("[yellow]Typecheck failed, but offline mode cannot call LLM repair.[/yellow]")
        return {"status": "failed_offline", "details": result}

    require_api_keys(settings, need_chat=True, need_embeddings=False)
    files = collect_repair_context(output_dir)
    user = f"""
TypeScript command failed.

COMMAND OUTPUT:
{result['stdout']}
{result['stderr']}

FILES:
{json.dumps(files, indent=2, ensure_ascii=False)}
""".strip()
    llm = DeepSeekClient(settings)
    response = llm.chat_json(REPAIR_SYSTEM, user)
    patches = response.get("patches", [])
    for patch in patches:
        rel = str(patch.get("path", "")).replace("\\", "/")
        content = patch.get("content", "")
        if not rel or not content:
            continue
        if rel.startswith("/") or ".." in Path(rel).parts:
            raise ValueError(f"Unsafe patch path: {rel}")
        path = output_dir / rel
        ensure_dir(path.parent)
        path.write_text(content, encoding="utf-8")
    second = run_typecheck(output_dir)
    status = "repaired" if second["returncode"] == 0 else "still_failing"
    console.print(f"[bold]{status}[/bold]")
    return {"status": status, "first": result, "second": second, "summary": response.get("summary")}


def run_typecheck(output_dir: Path) -> dict[str, Any]:
    cmd = ["npm", "run", "typecheck"]
    try:
        proc = subprocess.run(cmd, cwd=output_dir, text=True, capture_output=True, timeout=120)
        return {"returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}
    except FileNotFoundError:
        return {"returncode": 127, "stdout": "", "stderr": "npm not found. Install Node.js first."}
    except subprocess.TimeoutExpired as exc:
        return {"returncode": 124, "stdout": exc.stdout or "", "stderr": exc.stderr or "Timeout running npm run typecheck"}


def collect_repair_context(output_dir: Path) -> list[dict[str, str]]:
    files: list[dict[str, str]] = []
    for pattern in ["src/**/*.ts", "tests/**/*.ts", "playwright.config.ts", "package.json", "tsconfig.json"]:
        for p in output_dir.glob(pattern):
            if p.is_file():
                files.append({"path": str(p.relative_to(output_dir)).replace("\\", "/"), "content": p.read_text(encoding="utf-8")[:20000]})
    return files

import os
import re
from urllib import request as urllib_request
from urllib.error import HTTPError, URLError

SCRIPT_REPAIR_SYSTEM = """
You are a senior Playwright TypeScript framework repair agent.
Repair one generated Playwright spec/page/support slice at a time.
Return valid JSON only using this schema:
{
  "patches": [{"path": "relative/path.ts", "content": "full corrected file content"}],
  "summary": "brief fix summary",
  "risk": "low|medium|high"
}
Rules:
- Preserve the NL-first generated structure: tests, src/pages, src/fixtures, src/support, test-data.
- Do not add Selenium, WebDriver, TestNG, Java, JDBC Java code, PageFactory, or @FindBy APIs.
- Use reusable page methods and Playwright-native locators/helpers.
- Do not inline page-object logic into specs when it belongs in src/pages/*.ts.
- Keep YAML/JSON test data access through src/fixtures/testData.ts.
- Keep API/DB access through fixtures/support clients only.
""".strip()


def repair_playwright_scripts(
    workspace: str | Path,
    output_dir: str | Path,
    settings: Settings,
    *,
    provider: str = "deepseek",
    model: str | None = None,
    spec: str | Path | None = None,
    max_files: int = 1,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Copilot-like one-by-one repair for generated Playwright scripts.

    The command first runs project checks, chooses one or a few relevant spec/page
    files, then asks the selected LLM provider for full-file patches.
    """
    workspace = Path(workspace)
    output_dir = Path(output_dir)
    if not output_dir.exists():
        raise FileNotFoundError(output_dir)

    diagnostics = run_framework_checks(output_dir)
    report_path = output_dir / "source-map" / "script-repair-report.json"
    ensure_dir(report_path.parent)

    if diagnostics.get("status") == "passed" and not spec:
        report = {
            "status": "passed_no_repair_needed",
            "provider": provider,
            "selectedFiles": [],
            "diagnostics": diagnostics,
            "patchesApplied": [],
        }
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report

    selected = select_repair_files(output_dir, diagnostics, spec=spec, max_files=max_files)

    budget = repair_budget()
    context = collect_targeted_context(output_dir, selected, max_file_chars=budget["max_file_chars"])
    compact_reports = load_workspace_reports(workspace, output_dir, selected_files=selected, max_report_chars=budget["max_report_chars"])
    compact_diagnostics = compact_repair_diagnostics(diagnostics, max_chars=budget["max_diagnostic_chars"])

    if settings.offline_mode:
        report = {
            "status": "diagnostic_only",
            "provider": provider,
            "selectedFiles": selected,
            "diagnostics": compact_diagnostics,
            "contextBudget": budget,
            "patchesApplied": 0,
        }
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report

    payload = {
        "repairMode": "single-slice-budgeted",
        "instructions": [
            "Repair only the selected failing spec/page/support slice.",
            "Do not request or rely on the full repository context.",
            "Return only full-file patches for files present in selectedFiles or files list unless a new helper is essential.",
        ],
        "diagnostics": compact_diagnostics,
        "selectedFiles": selected,
        "files": context,
        "workspaceReports": compact_reports,
    }
    prompt = json.dumps(payload, indent=2, ensure_ascii=False)
    prompt = enforce_prompt_budget(prompt, budget["max_prompt_chars"])

    try:
        response = call_repair_llm(settings, provider=provider, model=model, user_prompt=prompt)
    except Exception as exc:
        if not looks_like_context_error(exc):
            raise
        # Retry once with a very small context. This prevents provider 400 errors
        # such as: requested > maximum context length.
        small_budget = {**budget, "max_prompt_chars": min(60000, budget["max_prompt_chars"]), "max_file_chars": min(12000, budget["max_file_chars"]), "max_report_chars": 4000, "max_diagnostic_chars": 10000}
        context = collect_targeted_context(output_dir, selected[:1], max_file_chars=small_budget["max_file_chars"])
        compact_reports = load_workspace_reports(workspace, output_dir, selected_files=selected[:1], max_report_chars=small_budget["max_report_chars"], minimal=True)
        compact_diagnostics = compact_repair_diagnostics(diagnostics, max_chars=small_budget["max_diagnostic_chars"])
        prompt = json.dumps({
            "repairMode": "single-file-emergency-budget",
            "contextErrorRecoveredFrom": str(exc)[:1000],
            "diagnostics": compact_diagnostics,
            "selectedFiles": selected[:1],
            "files": context,
            "workspaceReports": compact_reports,
        }, indent=2, ensure_ascii=False)
        prompt = enforce_prompt_budget(prompt, small_budget["max_prompt_chars"])
        response = call_repair_llm(settings, provider=provider, model=model, user_prompt=prompt)
    patches = response.get("patches", []) if isinstance(response, dict) else []
    applied: list[str] = []
    for patch in patches:
        rel = str(patch.get("path", "")).replace("\\", "/").strip()
        content = str(patch.get("content", ""))
        if not rel or not content:
            continue
        if rel.startswith("/") or ".." in Path(rel).parts:
            raise ValueError(f"Unsafe patch path: {rel}")
        if dry_run:
            continue
        target = output_dir / rel
        ensure_dir(target.parent)
        target.write_text(content, encoding="utf-8")
        applied.append(rel)

    after = run_framework_checks(output_dir) if not dry_run and applied else diagnostics
    report = {
        "status": "patched" if applied else "no_patch_written",
        "provider": provider,
        "model": model or effective_repair_model(settings, provider),
        "selectedFiles": selected,
        "patchesApplied": applied,
        "summary": response.get("summary") if isinstance(response, dict) else None,
        "contextBudget": budget,
        "promptChars": len(prompt),
        "dryRun": dry_run,
        "before": diagnostics,
        "after": after,
    }
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def run_framework_checks(output_dir: Path) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    commands = [
        ["npm", "run", "check:fixtures"],
        ["npm", "run", "typecheck"],
        ["npm", "run", "check:playwright"],
    ]
    for cmd in commands:
        try:
            proc = subprocess.run(cmd, cwd=output_dir, text=True, capture_output=True, timeout=180)
            checks.append({"command": " ".join(cmd), "returncode": proc.returncode, "stdout": proc.stdout[-6000:], "stderr": proc.stderr[-6000:]})
        except Exception as exc:
            checks.append({"command": " ".join(cmd), "returncode": 999, "stdout": "", "stderr": str(exc)})
    return {"status": "passed" if all(c["returncode"] == 0 for c in checks) else "failed", "checks": checks}


def select_repair_files(output_dir: Path, diagnostics: dict[str, Any], *, spec: str | Path | None, max_files: int) -> list[str]:
    selected: list[str] = []
    if spec:
        rel = str(spec).replace("\\", "/")
        rel = rel[2:] if rel.startswith("./") else rel
        if (output_dir / rel).exists():
            selected.append(rel)
    text = json.dumps(diagnostics)
    for match in re.findall(r"((?:tests|src|tools)/[^\s:'\"]+?\.ts)", text):
        rel = match.replace("\\", "/")
        if (output_dir / rel).exists() and rel not in selected:
            selected.append(rel)
        if len(selected) >= max_files:
            break
    if not selected:
        for path in sorted((output_dir / "tests").rglob("*.spec.ts"))[:max_files]:
            selected.append(str(path.relative_to(output_dir)).replace("\\", "/"))
    return selected[:max(1, max_files)]


def collect_targeted_context(output_dir: Path, selected: list[str], *, max_file_chars: int | None = None) -> list[dict[str, str]]:
    files: list[dict[str, str]] = []
    add_paths: list[Path] = []
    for rel in selected:
        p = output_dir / rel
        if p.exists():
            add_paths.append(p)
            text = p.read_text(encoding="utf-8", errors="ignore")
            for cls in re.findall(r"new\s+([A-Za-z_$][\w$]*)\s*\(", text):
                page = output_dir / "src" / "pages" / f"{cls}.ts"
                if page.exists():
                    add_paths.append(page)
    for common in [
        output_dir / "src" / "fixtures" / "testFixtures.ts",
        output_dir / "src" / "fixtures" / "testData.ts",
        output_dir / "src" / "support" / "semanticActions.ts",
        output_dir / "playwright.config.ts",
        output_dir / "tsconfig.json",
    ]:
        if common.exists():
            add_paths.append(common)
    seen: set[str] = set()
    for p in add_paths:
        rel = str(p.relative_to(output_dir)).replace("\\", "/")
        if rel in seen:
            continue
        seen.add(rel)
        files.append({"path": rel, "content": shrink_text(p.read_text(encoding="utf-8", errors="ignore"), max_file_chars or 24000)})
    return files



def repair_budget() -> dict[str, int]:
    """Prompt-size controls for repair-scripts.

    LLM providers count tokens, not characters, but character limits are a safe
    cross-provider guard. The defaults intentionally stay far below large model
    limits because generated migration contracts can be huge in real projects.
    """
    return {
        "max_prompt_chars": int(os.getenv("REPAIR_MAX_PROMPT_CHARS", "120000")),
        "max_file_chars": int(os.getenv("REPAIR_MAX_FILE_CHARS", "24000")),
        "max_diagnostic_chars": int(os.getenv("REPAIR_MAX_DIAGNOSTIC_CHARS", "20000")),
        "max_report_chars": int(os.getenv("REPAIR_MAX_REPORT_CHARS", "16000")),
        "max_completion_tokens": int(os.getenv("REPAIR_MAX_COMPLETION_TOKENS", "4096")),
    }


def shrink_text(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    head = max_chars // 2
    tail = max_chars - head - 180
    if tail < 0:
        return text[:max_chars]
    return text[:head] + f"\n\n/* ... truncated for repair context: {len(text) - max_chars} chars omitted ... */\n\n" + text[-tail:]


def enforce_prompt_budget(prompt: str, max_chars: int) -> str:
    if len(prompt) <= max_chars:
        return prompt
    try:
        data = json.loads(prompt)
        # Drop the heaviest optional context first, then shrink files.
        if isinstance(data, dict):
            data["workspaceReports"] = {"truncated": True, "reason": "prompt budget exceeded"}
            if "files" in data and isinstance(data["files"], list):
                for f in data["files"]:
                    if isinstance(f, dict) and "content" in f:
                        f["content"] = shrink_text(str(f["content"]), 8000)
            prompt = json.dumps(data, indent=2, ensure_ascii=False)
    except Exception:
        pass
    if len(prompt) <= max_chars:
        return prompt
    return shrink_text(prompt, max_chars)


def compact_repair_diagnostics(diagnostics: dict[str, Any], *, max_chars: int) -> dict[str, Any]:
    compact = json.loads(json.dumps(diagnostics))
    for check in compact.get("checks", []) if isinstance(compact, dict) else []:
        if isinstance(check, dict):
            check["stdout"] = shrink_text(str(check.get("stdout", "")), max_chars // 2)
            check["stderr"] = shrink_text(str(check.get("stderr", "")), max_chars // 2)
    raw = json.dumps(compact, ensure_ascii=False)
    if len(raw) <= max_chars:
        return compact
    return {"status": diagnostics.get("status"), "truncated": True, "text": shrink_text(raw, max_chars)}


def load_workspace_reports(
    workspace: Path,
    output_dir: Path,
    *,
    selected_files: list[str] | None = None,
    max_report_chars: int = 16000,
    minimal: bool = False,
) -> dict[str, Any]:
    """Load compact, targeted report context for repair-scripts.

    The previous implementation embedded the full migration contract and reports.
    In large projects that can exceed even a 1M-token model context. This version
    extracts only the contract/test/page snippets related to the selected spec(s)
    and summarizes the rest.
    """
    selected_files = [s.replace("\\", "/") for s in (selected_files or [])]
    reports: dict[str, Any] = {}
    contract_path = workspace / "migration-contract.json"
    if contract_path.exists():
        reports["migration-contract.summary"] = compact_contract_for_selected(contract_path, selected_files, max_report_chars=max_report_chars)

    if minimal:
        return reports

    for path in [
        workspace / "strict-nl-validation-report.json",
        output_dir / "source-map" / "strict-playwright-validation-report.json",
        output_dir / "source-map" / "page-method-coupling-report.json",
        output_dir / "source-map" / "spec-call-coupling-report.json",
        output_dir / "source-map" / "playwright-execution-plan.json",
    ]:
        if not path.exists():
            continue
        try:
            raw = path.read_text(encoding="utf-8", errors="ignore")
            reports[path.name] = json.loads(shrink_text(raw, max_report_chars)) if raw.lstrip().startswith(('{', '[')) and len(raw) <= max_report_chars else {"text": shrink_text(raw, max_report_chars)}
        except Exception:
            reports[path.name] = {"text": shrink_text(path.read_text(encoding="utf-8", errors="ignore"), max_report_chars)}
    return reports


def compact_contract_for_selected(contract_path: Path, selected_files: list[str], *, max_report_chars: int) -> dict[str, Any]:
    try:
        contract = json.loads(contract_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"error": f"Unable to read contract: {exc}"}
    tests = contract.get("tests", []) if isinstance(contract, dict) else []
    pages = contract.get("pages", []) if isinstance(contract, dict) else []
    selected_test_names = {Path(s).stem for s in selected_files if s.endswith(".spec.ts")}
    selected_modules = set()
    for s in selected_files:
        parts = Path(s).parts
        if len(parts) >= 3 and parts[0] == "tests":
            selected_modules.add(parts[1])

    matched_tests = []
    for t in tests:
        if not isinstance(t, dict):
            continue
        source_file = str(t.get("sourceFile", "")).replace("\\", "/")
        source_stem = Path(source_file).stem
        module = str(t.get("module", ""))
        if not selected_files or source_stem in selected_test_names or module in selected_modules:
            matched_tests.append(t)

    needed_pages: set[str] = set()
    for t in matched_tests:
        for m in t.get("calledPageMethods", []) or []:
            if isinstance(m, dict):
                page = str(m.get("page") or m.get("pageClass") or "")
                if page:
                    needed_pages.add(page)
    matched_pages = []
    for p in pages:
        if not isinstance(p, dict):
            continue
        page_name = str(p.get("className") or p.get("targetClass") or p.get("name") or "")
        if not needed_pages or page_name in needed_pages:
            matched_pages.append(p)

    summary = {
        "totalTests": len(tests),
        "totalPages": len(pages),
        "selectedFiles": selected_files,
        "matchedTestCount": len(matched_tests),
        "matchedPageCount": len(matched_pages),
        "tests": matched_tests,
        "pages": matched_pages,
    }
    raw = json.dumps(summary, ensure_ascii=False)
    if len(raw) <= max_report_chars:
        return summary
    # Keep shape but trim bulky source text/list fields.
    slim_tests = []
    for t in matched_tests[:20]:
        if isinstance(t, dict):
            slim_tests.append({k: v for k, v in t.items() if k not in {"source", "sourceText", "content", "rawSource"}})
    slim_pages = []
    for p in matched_pages[:20]:
        if isinstance(p, dict):
            slim_pages.append({k: v for k, v in p.items() if k not in {"source", "sourceText", "content", "rawSource"}})
    slim = {**summary, "tests": slim_tests, "pages": slim_pages, "truncated": True}
    raw = json.dumps(slim, ensure_ascii=False)
    if len(raw) <= max_report_chars:
        return slim
    return {"text": shrink_text(raw, max_report_chars), "truncated": True}


def looks_like_context_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(token in text for token in [
        "maximum context length",
        "context length",
        "too many tokens",
        "requested",
        "reduce the length",
        "invalid_request_error",
    ])


def effective_repair_model(settings: Settings, provider: str) -> str:
    provider = provider.lower()
    if os.getenv("REPAIR_MODEL"):
        return os.getenv("REPAIR_MODEL", "")
    if provider == "openai":
        return os.getenv("OPENAI_CHAT_MODEL", "gpt-4.1-mini")
    if provider == "qwen":
        return os.getenv("QWEN_MODEL", "qwen-plus")
    if provider == "claude":
        return os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-latest")
    if provider == "custom":
        return os.getenv("REPAIR_MODEL", settings.deepseek_model)
    return settings.deepseek_model




def parse_llm_json_response(content: str) -> dict[str, Any]:
    """Parse JSON even when an LLM wraps it in markdown fences or prose."""
    raw = (content or '').strip()
    if not raw:
        return {}
    if raw.startswith('```'):
        raw = re.sub(r'^```(?:json)?\s*', '', raw)
        raw = re.sub(r'\s*```$', '', raw).strip()
    try:
        return json.loads(raw)
    except Exception:
        start = raw.find('{')
        end = raw.rfind('}')
        if start != -1 and end != -1 and end > start:
            return json.loads(raw[start:end + 1])
        raise

def call_repair_llm(settings: Settings, *, provider: str, model: str | None, user_prompt: str) -> dict[str, Any]:
    provider = (provider or "deepseek").lower()
    model_name = model or effective_repair_model(settings, provider)
    if provider == "claude" and not os.getenv("REPAIR_BASE_URL"):
        return call_anthropic_repair(model_name, user_prompt)
    base_url, api_key = repair_openai_compatible_endpoint(settings, provider)
    if not api_key:
        raise ConfigError(f"Missing API key for repair provider '{provider}'. Set REPAIR_API_KEY or provider-specific key in .env.")
    from openai import OpenAI
    client = OpenAI(api_key=api_key, base_url=base_url)
    response = client.chat.completions.create(
        model=model_name,
        messages=[{"role": "system", "content": SCRIPT_REPAIR_SYSTEM}, {"role": "user", "content": user_prompt}],
        temperature=0.05,
        response_format={"type": "json_object"},
        max_tokens=repair_budget()["max_completion_tokens"],
    )
    return parse_llm_json_response(response.choices[0].message.content or "{}")


def repair_openai_compatible_endpoint(settings: Settings, provider: str) -> tuple[str | None, str]:
    if os.getenv("REPAIR_BASE_URL") or os.getenv("REPAIR_API_KEY"):
        return os.getenv("REPAIR_BASE_URL") or settings.deepseek_base_url, os.getenv("REPAIR_API_KEY") or ""
    if provider == "openai":
        return None, settings.openai_api_key
    if provider == "qwen":
        return os.getenv("QWEN_BASE_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"), os.getenv("QWEN_API_KEY", "")
    if provider == "custom":
        return os.getenv("REPAIR_BASE_URL", settings.deepseek_base_url), os.getenv("REPAIR_API_KEY", settings.deepseek_api_key)
    # deepseek default
    return settings.deepseek_base_url, settings.deepseek_api_key


def call_anthropic_repair(model_name: str, user_prompt: str) -> dict[str, Any]:
    api_key = os.getenv("ANTHROPIC_API_KEY", "")
    if not api_key:
        raise ConfigError("Missing ANTHROPIC_API_KEY for --provider claude. Alternatively route Claude through an OpenAI-compatible gateway via REPAIR_BASE_URL/REPAIR_API_KEY.")
    payload = json.dumps({
        "model": model_name,
        "max_tokens": repair_budget()["max_completion_tokens"],
        "temperature": 0.05,
        "system": SCRIPT_REPAIR_SYSTEM,
        "messages": [{"role": "user", "content": user_prompt}],
    }).encode("utf-8")
    req = urllib_request.Request(
        os.getenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com/v1").rstrip("/") + "/messages",
        data=payload,
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib_request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Anthropic repair request failed: HTTP {exc.code}: {body[:1000]}") from exc
    except URLError as exc:
        raise RuntimeError(f"Anthropic repair request failed: {exc}") from exc
    text = ""
    for part in data.get("content", []) or []:
        if part.get("type") == "text":
            text += str(part.get("text") or "")
    return json.loads(text[text.find("{"): text.rfind("}") + 1] if "{" in text and "}" in text else text or "{}")
