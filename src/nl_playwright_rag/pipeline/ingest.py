from __future__ import annotations

from pathlib import Path
from rich.console import Console

from ..config import Settings, require_api_keys
from ..embeddings import EmbeddingClient
from ..parser.java_scanner import scan_java_project
from ..parser.yaml_data import scan_yaml_files
from ..utils.fs import append_jsonl, ensure_dir, write_json
from ..vector_store import LocalVectorStore
from .contract import build_migration_contract

console = Console()


def ingest_project(selenium_dir: str | Path, workspace: str | Path, settings: Settings) -> dict:
    selenium_dir = Path(selenium_dir)
    workspace = ensure_dir(workspace)
    if not selenium_dir.exists():
        raise FileNotFoundError(f"Selenium project directory not found: {selenium_dir}")

    console.print(f"[bold]Scanning Java/YAML project:[/bold] {selenium_dir}")
    java_chunks = scan_java_project(selenium_dir)
    yaml_chunks = scan_yaml_files(selenium_dir)
    chunks = java_chunks + yaml_chunks

    if not chunks:
        raise RuntimeError(f"No .java/.yaml/.yml files found under {selenium_dir}")

    append_jsonl(workspace / "chunks.jsonl", chunks)
    files_by_path: dict[str, dict] = {}
    for chunk in chunks:
        rel = str(chunk.get("file") or "")
        if not rel:
            continue
        item = files_by_path.setdefault(rel, {"file": rel, "kind": chunk.get("kind"), "className": chunk.get("className"), "module": chunk.get("metadata", {}).get("module"), "testMethods": [], "pageMethods": [], "dataProviders": []})
        if chunk.get("methodName") is None:
            item["kind"] = chunk.get("kind")
            item["className"] = chunk.get("className")
            item["module"] = chunk.get("metadata", {}).get("module")
        elif chunk.get("kind") == "test_method":
            item["testMethods"].append(chunk.get("methodName"))
        elif chunk.get("kind") == "page_method":
            item["pageMethods"].append(chunk.get("methodName"))
        elif chunk.get("kind") == "data_provider_method":
            item["dataProviders"].append(chunk.get("methodName"))
    project_structure = {
        "seleniumDir": str(selenium_dir),
        "javaFiles": sorted([v for k, v in files_by_path.items() if k.endswith('.java')], key=lambda x: x["file"]),
        "yamlFiles": sorted([v for k, v in files_by_path.items() if k.endswith(('.yaml', '.yml'))], key=lambda x: x["file"]),
        "rootLevelTestFiles": sorted([v for k, v in files_by_path.items() if k.endswith('.java') and v.get('kind') == 'test_file' and '/' not in k], key=lambda x: x["file"]),
        "directTestsFolderFiles": sorted([v for k, v in files_by_path.items() if k.startswith('tests/') and k.count('/') == 1 and k.endswith('.java')], key=lambda x: x["file"]),
    }
    write_json(workspace / "project-structure-report.json", project_structure)

    manifest = {
        "seleniumDir": str(selenium_dir),
        "chunkCount": len(chunks),
        "javaChunkCount": len(java_chunks),
        "yamlChunkCount": len(yaml_chunks),
        "testMethodCount": sum(1 for c in chunks if c.get("kind") == "test_method"),
        "pageMethodCount": sum(1 for c in chunks if c.get("kind") == "page_method"),
        "dataProviderCount": sum(1 for c in chunks if c.get("kind") == "data_provider_method"),
        "projectStructureReport": str(workspace / "project-structure-report.json"),
    }
    write_json(workspace / "manifest.json", manifest)
    contract = build_migration_contract(workspace)
    manifest["contractVersion"] = contract.get("version")
    write_json(workspace / "manifest.json", manifest)

    console.print("[bold]Building local vector store...[/bold]")
    require_api_keys(settings, need_chat=False, need_embeddings=True)
    embedder = EmbeddingClient(settings)
    store = LocalVectorStore(workspace / "vector_store.json")
    store.build(chunks, embedder)

    console.print(f"[green]Ingest complete.[/green] Chunks: {len(chunks)}")
    return manifest
