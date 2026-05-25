from __future__ import annotations

from pathlib import Path

from ..config import Settings
from .ingest import ingest_project
from .nl_extractor import extract_natural_language_flows
from .playwright_generator import generate_playwright


def run_all(
    selenium_dir: str | Path,
    workspace: str | Path,
    output_dir: str | Path,
    settings: Settings,
    *,
    workers: int | None = None,
    force_nl: bool | None = None,
    cache_enabled: bool | None = None,
    fast_deterministic: bool = False,
) -> None:
    ingest_project(selenium_dir, workspace, settings)
    extract_natural_language_flows(workspace, settings, workers=workers, force=force_nl, cache_enabled=cache_enabled, fast_deterministic=fast_deterministic)
    generate_playwright(workspace, output_dir, settings, workers=workers, fast_deterministic=True)


def run_module(
    selenium_dir: str | Path,
    workspace: str | Path,
    output_dir: str | Path,
    settings: Settings,
    module: str,
    *,
    workers: int | None = None,
    force_nl: bool | None = None,
    cache_enabled: bool | None = None,
    fast_deterministic: bool = False,
) -> None:
    ingest_project(selenium_dir, workspace, settings)
    extract_natural_language_flows(workspace, settings, module=module, workers=workers, force=force_nl, cache_enabled=cache_enabled, fast_deterministic=fast_deterministic)
    generate_playwright(workspace, output_dir, settings, module=module, workers=workers, fast_deterministic=True)


def run_file(
    selenium_dir: str | Path,
    workspace: str | Path,
    output_dir: str | Path,
    settings: Settings,
    source_files: list[str],
    *,
    module: str | None = None,
    workers: int | None = None,
    force_nl: bool | None = None,
    cache_enabled: bool | None = None,
    fast_deterministic: bool = False,
) -> None:
    """Run ingest → file-scoped NL functional testcases → file-scoped Playwright generation."""
    ingest_project(selenium_dir, workspace, settings)
    extract_natural_language_flows(workspace, settings, module=module, source_files=source_files, workers=workers, force=force_nl, cache_enabled=cache_enabled, fast_deterministic=fast_deterministic)
    generate_playwright(workspace, output_dir, settings, module=module, source_files=source_files, workers=workers, fast_deterministic=True)
