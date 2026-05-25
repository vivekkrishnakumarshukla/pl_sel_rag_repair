from __future__ import annotations

from pathlib import Path
from typing import Any

from rich.console import Console

from ..render.inspector_writer import update_package_json_for_inspector, write_inspector_workflow
from ..utils.fs import write_json
from .contract import load_contract
from .strict_validator import validate_playwright_project

console = Console()


def prepare_inspector_workflow(workspace: str | Path, output_dir: str | Path, *, validate: bool = False) -> dict[str, Any]:
    """Add or refresh the Playwright-side locator inspector workflow.

    The workflow intentionally stores locators inside src/pages/*.ts after the
    apply step, not in a separate pageObjects folder.
    """
    workspace = Path(workspace)
    output_dir = Path(output_dir)
    contract = load_contract(workspace)
    write_inspector_workflow(output_dir, contract)
    update_package_json_for_inspector(output_dir)

    report = {
        "status": "prepared",
        "tools": [
            "tools/locator-inspector.ts",
            "tools/apply-locator-catalog.ts",
            "tools/validate-locator-catalog.ts",
        ],
        "catalog": "locator-catalog/locator-catalog.json",
        "pageLocatorLocation": "src/pages/*.ts",
        "commands": [
            "npm run inspector:locators -- --page LoginPage --url /login",
            "npm run inspector:apply",
            "npm run inspector:validate",
        ],
    }
    if validate:
        report["strictValidation"] = validate_playwright_project(workspace, output_dir, raise_on_error=False)
    write_json(output_dir / "source-map" / "inspector-workflow-report.json", report)
    console.print(f"[green]Inspector workflow prepared:[/green] {output_dir}")
    return report
