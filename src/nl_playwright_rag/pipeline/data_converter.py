from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from rich.console import Console

from ..parser.yaml_data import merge_yaml_data
from ..utils.fs import ensure_dir, read_jsonl, write_json

console = Console()


def convert_data(workspace: str | Path, output_dir: str | Path) -> dict[str, Any]:
    workspace = Path(workspace)
    output_dir = Path(output_dir)
    chunks = read_jsonl(workspace / "chunks.jsonl")
    if not chunks:
        raise FileNotFoundError("No chunks found. Run ingest first.")

    data = merge_yaml_data(chunks)
    test_data_dir = ensure_dir(output_dir / "test-data")
    ensure_dir(output_dir / "src" / "fixtures")

    yaml_path = test_data_dir / "testData.yaml"
    json_path = test_data_dir / "testData.json"
    yaml_path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    write_json(json_path, data)
    write_fixture_ts(output_dir / "src" / "fixtures" / "testData.ts")
    write_data_provider_ts(output_dir / "src" / "fixtures" / "dataProvider.ts")

    console.print(f"[green]Data converted.[/green] {yaml_path} and {json_path}")
    return data


def write_fixture_ts(path: Path) -> None:
    path.write_text("""
import fs from 'fs';
import path from 'path';
import YAML from 'yaml';

export type TestData = Record<string, any>;

function loadYaml(): TestData {
  const candidates = [
    path.resolve(process.cwd(), 'test-data/testData.yaml'),
    path.resolve(__dirname, '../../test-data/testData.yaml'),
  ];

  const filePath = candidates.find((candidate) => fs.existsSync(candidate));
  if (!filePath) {
    throw new Error(`Unable to find test-data/testData.yaml. Checked: ${candidates.join(', ')}`);
  }

  const raw = fs.readFileSync(filePath, 'utf-8');
  return YAML.parse(raw) ?? {};
}

const cache = loadYaml();

export function getTestData<T = any>(dotPath?: string, fallback?: T): T {
  if (!dotPath) return cache as T;
  const parts = dotPath.split('.').filter(Boolean);
  let current: any = cache;
  for (const part of parts) {
    if (current && Object.prototype.hasOwnProperty.call(current, part)) {
      current = current[part];
    } else if (fallback !== undefined) {
      return fallback;
    } else {
      throw new Error(`Test data path not found: ${dotPath}`);
    }
  }
  return current as T;
}

export function getBaseUrl(): string {
  return process.env.BASE_URL || getTestData<string>('baseUrl', 'http://localhost:3000');
}
""".lstrip(), encoding="utf-8")


def write_data_provider_ts(path: Path) -> None:
    path.write_text("""
import { getTestData, TestData } from './testData';

export type DataProviderRow = Record<string, unknown>;

function normalizeRows(value: unknown): DataProviderRow[] {
  if (Array.isArray(value)) {
    return value.map((item, index) => {
      if (item && typeof item === 'object' && !Array.isArray(item)) return item as DataProviderRow;
      return { value: item, dataIndex: index };
    });
  }
  if (value && typeof value === 'object') {
    const record = value as Record<string, unknown>;
    // Common YAML patterns: providerName: { rows: [...] } or providerName: { data: [...] }
    for (const key of ['rows', 'data', 'values', 'records']) {
      const nested = record[key];
      if (Array.isArray(nested)) return normalizeRows(nested);
    }
    return [record as DataProviderRow];
  }
  return [{}];
}

function searchProvider(data: TestData, providerName: string): unknown {
  const direct = (data as Record<string, unknown>)[providerName];
  if (direct !== undefined) return direct;

  const normalizedProvider = providerName.toLowerCase().replace(/[^a-z0-9]/g, '');
  const stack: unknown[] = [data];
  while (stack.length) {
    const current = stack.shift();
    if (!current || typeof current !== 'object') continue;
    if (Array.isArray(current)) {
      stack.push(...current);
      continue;
    }
    const record = current as Record<string, unknown>;
    for (const [key, value] of Object.entries(record)) {
      const normalizedKey = key.toLowerCase().replace(/[^a-z0-9]/g, '');
      if (normalizedKey === normalizedProvider) return value;
      if (value && typeof value === 'object') stack.push(value);
    }
  }
  return undefined;
}

export function getDataProviderRows(providerName: string, fallbackPath?: string): DataProviderRow[] {
  const data = getTestData<TestData>();
  const providerValue = searchProvider(data, providerName);
  if (providerValue !== undefined) return normalizeRows(providerValue);
  if (fallbackPath) return normalizeRows(getTestData(fallbackPath, [{}]));
  // Keep generated tests executable even when source DataProvider was Java-coded.
  // Users can add providerName rows in test-data/testData.yaml without touching specs.
  return [data as DataProviderRow];
}
""".lstrip(), encoding="utf-8")
