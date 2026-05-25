from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from ..utils.fs import write_json, ensure_dir


class GeneratedValidationError(RuntimeError):
    pass


def validate_generated_playwright(output_dir: str | Path, *, install: bool = False) -> dict[str, Any]:
    """Run generated Playwright repo validation commands.

    This command is intentionally separate from generation because enterprise
    projects often install Node dependencies in CI or in a locked internal npm
    registry. When --install is passed, it runs npm install first.
    """
    output = Path(output_dir)
    if not output.exists():
        raise GeneratedValidationError(f"Output directory does not exist: {output}")
    if not (output / "package.json").exists():
        raise GeneratedValidationError(f"Not a generated Playwright project: missing package.json in {output}")
    if not shutil.which("npm"):
        raise GeneratedValidationError("npm is not available on PATH. Install Node.js 18+ and rerun validation.")

    commands: list[list[str]] = []
    if install or not (output / "node_modules").exists():
        commands.append(["npm", "install"])
    commands.extend([
        ["npm", "run", "check:fixtures"],
        ["npm", "run", "typecheck"],
        ["npm", "run", "check:playwright"],
    ])

    results: list[dict[str, Any]] = []
    for cmd in commands:
        proc = subprocess.run(cmd, cwd=output, text=True, capture_output=True, shell=False)
        results.append({
            "command": " ".join(cmd),
            "returnCode": proc.returncode,
            "stdout": proc.stdout[-4000:],
            "stderr": proc.stderr[-4000:],
        })
        if proc.returncode != 0:
            report = {"status": "failed", "outputDir": str(output), "results": results}
            ensure_dir(output / "source-map")
            write_json(output / "source-map" / "generated-playwright-check-report.json", report)
            raise GeneratedValidationError(f"Generated Playwright validation failed at: {' '.join(cmd)}")

    report = {"status": "passed", "outputDir": str(output), "results": results}
    ensure_dir(output / "source-map")
    write_json(output / "source-map" / "generated-playwright-check-report.json", report)
    return report
