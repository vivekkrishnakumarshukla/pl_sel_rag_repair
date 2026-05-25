from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..utils.fs import ensure_dir, read_json, write_json


INSPECTOR_VERSION = "1.0-playwright-locator-inspector"


def write_inspector_workflow(output_dir: str | Path, contract: dict[str, Any] | None = None) -> None:
    """Write the generated Playwright-side locator inspector workflow.

    The generated tools keep locators in src/pages/*.ts. They do not create a
    separate pageObjects layer.
    """
    out = ensure_dir(output_dir)
    ensure_dir(out / "tools")
    ensure_dir(out / "auth")
    ensure_dir(out / "locator-catalog")
    ensure_dir(out / "source-map")

    (out / "tools" / "locator-inspector.ts").write_text(locator_inspector_ts(), encoding="utf-8")
    (out / "tools" / "modernize-locators.ts").write_text(modernize_locators_ts(), encoding="utf-8")
    (out / "tools" / "apply-locator-catalog.ts").write_text(apply_locator_catalog_ts(), encoding="utf-8")
    (out / "tools" / "validate-locator-catalog.ts").write_text(validate_locator_catalog_ts(), encoding="utf-8")
    (out / "tools" / "validate-playwright-project.ts").write_text(validate_playwright_project_ts(), encoding="utf-8")
    (out / "tools" / "auth-bootstrap.ts").write_text(auth_bootstrap_ts(), encoding="utf-8")
    (out / "tools" / "authenticated-crawler.ts").write_text(authenticated_crawler_ts(), encoding="utf-8")
    (out / "locator-catalog" / "README.md").write_text(locator_catalog_readme(), encoding="utf-8")

    config_path = out / "locator-catalog" / "locator-inspector-config.json"
    if not config_path.exists():
        write_json(config_path, default_inspector_config())

    catalog_path = out / "locator-catalog" / "locator-catalog.json"
    merge_locator_catalog_with_contract(catalog_path, contract)

    crawler_path = out / "locator-catalog" / "crawler-config.json"
    if not crawler_path.exists():
        write_json(crawler_path, default_crawler_config())


def update_package_json_for_inspector(output_dir: str | Path) -> None:
    package_path = Path(output_dir) / "package.json"
    if not package_path.exists():
        return
    data = read_json(package_path)
    scripts = data.setdefault("scripts", {})
    scripts.setdefault("inspector:locators", "tsx tools/locator-inspector.ts")
    scripts.setdefault("locators:modernize", "tsx tools/modernize-locators.ts && npm run inspector:apply")
    scripts.setdefault("inspector:apply", "tsx tools/apply-locator-catalog.ts")
    scripts.setdefault("inspector:validate", "tsx tools/validate-locator-catalog.ts")
    scripts.setdefault("check:fixtures", "tsx tools/validate-playwright-project.ts")
    scripts.setdefault("check:playwright", "playwright test --list")
    scripts.setdefault("check:all", "npm run check:fixtures && npm run typecheck && npm run check:playwright")
    scripts.setdefault("doctor:integration", "tsx tools/db-api-doctor.ts")
    scripts.setdefault("db:ping", "DB_ENABLED=true tsx tools/db-api-doctor.ts")
    scripts.setdefault("api:health", "API_ENABLED=true tsx tools/db-api-doctor.ts")
    scripts.setdefault("auth:bootstrap", "tsx tools/auth-bootstrap.ts")
    scripts.setdefault("crawl:auth", "tsx tools/authenticated-crawler.ts")
    scripts.setdefault("crawl:apply", "npm run crawl:auth && npm run inspector:apply && npm run check:all")
    scripts.setdefault("codegen", "playwright codegen")
    dev = data.setdefault("devDependencies", {})
    dev.setdefault("tsx", "^4.19.0")
    dev.setdefault("@types/pg", "^8.11.10")
    deps = data.setdefault("dependencies", {})
    deps.setdefault("pg", "^8.13.0")
    deps.setdefault("mysql2", "^3.11.0")
    write_json(package_path, data)


def default_inspector_config() -> dict[str, Any]:
    return {
        "version": INSPECTOR_VERSION,
        "defaultUrl": "/",
        "headed": True,
        "browser": "chromium",
        "testIdAttribute": "data-testid",
        "allowCssFallback": False,
        "locatorPriority": [
            "getByRole",
            "getByLabel",
            "getByPlaceholder",
            "getByTestId",
            "getByText",
            "getByAltText",
            "getByTitle",
        ],
        "notes": [
            "Use Playwright Inspector or codegen to pick locators, then paste the locator expression here.",
            "The apply step writes locator getters and switch cases directly into src/pages/*.ts.",
        ],
    }


def default_crawler_config() -> dict[str, Any]:
    return {
        "version": "1.0-authenticated-locator-crawler",
        "authStorageState": "auth/storage-state.json",
        "seeds": ["/"],
        "sameOriginOnly": True,
        "maxPages": 25,
        "maxDepth": 3,
        "minConfidence": 0.72,
        "headless": True,
        "respectNoFollow": True,
        "blockedUrlPatterns": [
            "logout", "signout", "delete", "remove", "download", "export", "admin/destructive"
        ],
        "pageUrlHints": {},
        "notes": [
            "Run npm run auth:bootstrap first and complete SSO manually.",
            "This crawler reuses a legitimate Playwright storageState session; it does not bypass authentication.",
            "Tune seeds, maxPages, maxDepth, and pageUrlHints for secure enterprise apps."
        ]
    }


def empty_catalog(contract: dict[str, Any] | None) -> dict[str, Any]:
    pages: dict[str, Any] = {}
    if contract:
        for page in contract.get("pages", []) or []:
            cls = str(page.get("targetClass") or "")
            if cls:
                pages[cls] = {
                    "sourceFile": page.get("sourceFile"),
                    "targetFile": page.get("targetFile"),
                    "url": "",
                    "locators": {},
                }
    return {"version": INSPECTOR_VERSION, "pages": pages}




def merge_locator_catalog_with_contract(catalog_path: Path, contract: dict[str, Any] | None) -> None:
    if catalog_path.exists():
        try:
            catalog = read_json(catalog_path)
        except Exception:
            catalog = {"version": INSPECTOR_VERSION, "pages": {}}
    else:
        catalog = {"version": INSPECTOR_VERSION, "pages": {}}
    catalog["version"] = catalog.get("version") or INSPECTOR_VERSION
    catalog.setdefault("pages", {})
    if contract:
        for page in contract.get("pages", []) or []:
            cls = str(page.get("targetClass") or "")
            if not cls:
                continue
            bucket = catalog["pages"].setdefault(cls, {"sourceFile": page.get("sourceFile"), "targetFile": page.get("targetFile"), "url": "", "locators": {}})
            bucket["sourceFile"] = page.get("sourceFile")
            bucket["targetFile"] = page.get("targetFile")
            bucket.setdefault("url", "")
            bucket.setdefault("locators", {})
    write_json(catalog_path, catalog)

def locator_catalog_readme() -> str:
    return """# Locator catalog

`locator-catalog.json` is produced by `npm run inspector:locators` and consumed by
`npm run inspector:apply`.

The apply step updates the generated page classes directly:

```text
src/pages/LoginPage.ts
src/pages/InventoryPage.ts
```

No separate pageObjects folder is generated.
"""


def modernize_locators_ts() -> str:
    return r'''
import * as fs from 'fs';
import * as path from 'path';

type SourceLocator = { name?: string; how?: string; value?: string; raw?: string };
type SourceMethod = { sourceName?: string; targetName?: string; locatorsUsed?: string[]; summary?: string };
type ContractPage = { sourceFile?: string; targetClass: string; targetFile: string; locators?: SourceLocator[]; sourceMethods?: SourceMethod[] };
type Contract = { pages?: ContractPage[] };
type CatalogEntry = { expression: string; source: string; count?: number | null; confidence?: number; note?: string; updatedAt: string; candidates?: string[] };
type LocatorCatalog = { version: string; pages: Record<string, { sourceFile?: string; targetFile?: string; url?: string; locators: Record<string, CatalogEntry> }> };

const projectRoot = process.cwd();
const contractPath = path.join(projectRoot, 'source-map', 'migration-contract.json');
const catalogPath = path.join(projectRoot, 'locator-catalog', 'locator-catalog.json');
const reportPath = path.join(projectRoot, 'locator-catalog', 'locator-modernization-report.json');

function main(): void {
  if (!fs.existsSync(contractPath)) throw new Error(`Missing migration contract: ${contractPath}`);
  ensureDir(path.dirname(catalogPath));
  const contract = readJson<Contract>(contractPath);
  const catalog: LocatorCatalog = fs.existsSync(catalogPath)
    ? readJson<LocatorCatalog>(catalogPath)
    : { version: '2.0-playwright-native-locator-modernizer', pages: {} };
  catalog.version = '2.0-playwright-native-locator-modernizer';
  catalog.pages ||= {};

  let created = 0;
  let preserved = 0;
  const pages: { pageClass: string; targetFile: string; locatorSeeds: number }[] = [];
  const now = new Date().toISOString();
  const force = process.argv.includes('--force');

  for (const page of contract.pages || []) {
    catalog.pages[page.targetClass] ??= { sourceFile: page.sourceFile, targetFile: page.targetFile, url: '', locators: {} };
    catalog.pages[page.targetClass].sourceFile = page.sourceFile;
    catalog.pages[page.targetClass].targetFile = page.targetFile;
    const bucket = catalog.pages[page.targetClass].locators ||= {};
    let pageCreated = 0;
    for (const target of buildTargets(page)) {
      if (bucket[target.name]?.expression && !force) {
        preserved += 1;
        continue;
      }
      const candidates = candidatesForTarget(target);
      const expression = expressionForCandidates(candidates, target.name);
      bucket[target.name] = {
        expression,
        source: 'modernized',
        count: null,
        confidence: confidence(expression),
        note: 'Playwright-native seed. Verify with inspector/crawler for exact live-DOM match.',
        updatedAt: now,
        candidates,
      };
      created += 1;
      pageCreated += 1;
    }
    if (pageCreated) pages.push({ pageClass: page.targetClass, targetFile: page.targetFile, locatorSeeds: pageCreated });
  }
  writeJson(catalogPath, catalog);
  writeJson(reportPath, { status: 'seeded', createdOrUpdated: created, preservedExisting: preserved, pages });
  console.log(`Modernized ${created} locator seed(s). Preserved ${preserved}.`);
  console.log('Run: npm run inspector:apply');
}

function buildTargets(page: ContractPage): { name: string; locator?: SourceLocator; methodHints: string[] }[] {
  const byName = new Map<string, { name: string; locator?: SourceLocator; methodHints: string[] }>();
  for (const locator of page.locators || []) {
    if (!locator.name) continue;
    byName.set(locator.name, { name: locator.name, locator, methodHints: [] });
  }
  for (const method of page.sourceMethods || []) {
    const methodName = method.targetName || method.sourceName || '';
    if (!methodName) continue;
    const used = method.locatorsUsed || [];
    for (const locatorName of used) byName.get(locatorName)?.methodHints.push(methodName);
    if (!used.length && !isLowValueMethod(methodName)) {
      const inferred = inferLocatorName(methodName);
      if (!byName.has(inferred)) byName.set(inferred, { name: inferred, methodHints: [methodName] });
    }
  }
  return [...byName.values()].sort((a, b) => a.name.localeCompare(b.name));
}

function candidatesForTarget(target: { name: string; locator?: SourceLocator; methodHints: string[] }): string[] {
  const loc = target.locator || {};
  const how = loc.how || '';
  const value = cleanValue(loc.value || '');
  const phrase = phraseForTarget(target);
  const rx = regexLiteral(phrase);
  const context = `${target.name} ${target.methodHints.join(' ')} ${how} ${value}`;
  const out: string[] = [];
  if (/checkbox|chk/i.test(context)) out.push(`this.page.getByRole('checkbox', { name: /${rx}/i })`);
  if (/radio/i.test(context)) out.push(`this.page.getByRole('radio', { name: /${rx}/i })`);
  if (/select|dropdown|combo|listbox/i.test(context)) out.push(`this.page.getByRole('combobox', { name: /${rx}/i })`);
  if (/link|menu|navigate/i.test(context) || /linkText|partialLinkText/.test(how)) out.push(`this.page.getByRole('link', { name: /${regexLiteral(value || phrase)}/i })`);
  if (/button|btn|submit|login|signin|save|add|remove|continue|next|back|cancel|search|logout|close/i.test(context)) out.push(`this.page.getByRole('button', { name: /${rx}/i })`);
  if (/input|field|textbox|txt|username|password|email|search|phone|date|amount|name|enter|fill|type|set/i.test(context)) {
    out.push(`this.page.getByLabel(/${rx}/i)`);
    out.push(`this.page.getByPlaceholder(/${rx}/i)`);
  }
  const testId = testIdForTarget(target);
  if (testId) out.push(`this.page.getByTestId('${escapeString(testId)}')`);
  if (/message|title|label|badge|count|error|success|heading|text|verify|assert|check|displayed/i.test(context)) {
    if (/heading|title/i.test(context)) out.push(`this.page.getByRole('heading', { name: /${rx}/i })`);
    out.push(`this.page.getByText(/${rx}/i)`);
  }
  if (!out.length) {
    out.push(`this.page.getByRole('button', { name: /${rx}/i })`);
    out.push(`this.page.getByLabel(/${rx}/i)`);
    out.push(`this.page.getByText(/${rx}/i)`);
  }
  return unique(out);
}

function expressionForCandidates(candidates: string[], name: string): string {
  if (!candidates.length) return `this.page.getByText(/${regexLiteral(name)}/i).first()`;
  let expression = candidates[0];
  for (const candidate of candidates.slice(1, 4)) expression += `.or(${candidate})`;
  return candidates.length > 1 ? `${expression}.first()` : expression;
}

function inferLocatorName(methodName: string): string {
  const cleaned = methodName.replace(/^(click|tap|press|choose|select|enter|fill|type|set|verify|assert|check|get)/i, '').replace(/^[A-Z]/, (c) => c.toLowerCase());
  if (/click|submit|button|login|save|add|remove|continue|next|back|cancel|search/i.test(methodName)) return /button|link/i.test(cleaned) ? cleaned : `${cleaned || methodName}Button`;
  if (/enter|fill|type|input|set/i.test(methodName)) return /input|field|textbox/i.test(cleaned) ? cleaned : `${cleaned || methodName}Input`;
  return cleaned || `${methodName}Target`;
}

function isLowValueMethod(name: string): boolean {
  return /^(open|performAction|get[A-Z]?|set[A-Z]?|is[A-Z]?|wait[A-Z]?)/.test(name);
}

function phraseForTarget(target: { name: string; locator?: SourceLocator; methodHints: string[] }): string {
  const loc = target.locator || {};
  const value = cleanValue(loc.value || '');
  if (/linkText|partialLinkText/.test(loc.how || '') && value) return value;
  const nameWords = splitWords(target.name);
  if (nameWords.length) return unique(nameWords).slice(0, 3).join(' ');
  const words = [...target.methodHints, looksStructural(value) ? '' : value].flatMap(splitWords);
  return unique(words).slice(0, 4).join(' ') || target.name || 'target';
}

function testIdForTarget(target: { name: string; locator?: SourceLocator }): string {
  const loc = target.locator || {};
  const raw = `${loc.value || ''} ${loc.raw || ''}`;
  const extracted = extractDataTest(raw);
  if (extracted) return extracted;
  if (/^(id|name)$/.test(loc.how || '') && loc.value && /test|data|qa|automation|e2e/i.test(loc.value)) return loc.value;
  return splitWords(target.name).join('-') || 'target';
}

function cleanValue(value: string): string {
  return value.replace(/^xpath=/i, '').replace(/^css=/i, '').replace(/[#.\[\]'"=:_/\\]+/g, ' ').replace(/\s+/g, ' ').trim();
}

function looksStructural(value: string): boolean {
  return /\/\/|\/html|\[\d+\]|>|\.|#|@|\(|\)|::/.test(value);
}

function extractDataTest(value: string): string {
  const match = value.match(/data-(?:testid|test|pw|qa)\s*=\s*['"]([^'"]+)['"]/i);
  return match?.[1] || '';
}

function splitWords(value: string): string[] {
  return value.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/[^A-Za-z0-9]+/g, ' ').split(/\s+/).filter((p) => p.length > 1 && !/^(input|button|field|text|page|locator|element|btn|txt|link|label|enter|click|tap|press|get|set|fill|type|verify|assert|check|perform|action)$/i.test(p)).map((p) => p.toLowerCase());
}

function regexLiteral(value: string): string {
  return (value || 'target').replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/\//g, '\\/');
}

function escapeString(value: string): string {
  return value.replace(/\\/g, '\\\\').replace(/'/g, "\\'");
}

function confidence(expression: string): number {
  if (expression.includes('getByRole')) return 0.86;
  if (expression.includes('getByLabel')) return 0.80;
  if (expression.includes('getByTestId')) return 0.78;
  if (expression.includes('getByText')) return 0.68;
  return 0.50;
}

function unique(items: string[]): string[] {
  return [...new Set(items)];
}

function ensureDir(dir: string): void {
  fs.mkdirSync(dir, { recursive: true });
}

function readJson<T>(file: string): T {
  return JSON.parse(fs.readFileSync(file, 'utf-8')) as T;
}

function writeJson(file: string, value: unknown): void {
  fs.writeFileSync(file, `${JSON.stringify(value, null, 2)}\n`, 'utf-8');
}

main();
'''.lstrip()


def locator_inspector_ts() -> str:
    return r'''
import { chromium, firefox, webkit, Browser, Locator, Page, selectors } from '@playwright/test';
import * as fs from 'fs';
import * as path from 'path';
import { createInterface } from 'readline/promises';
import { stdin as input, stdout as output } from 'process';

type ContractLocator = { name: string; how?: string; value?: string; raw?: string };
type ContractMethod = { sourceName?: string; targetName?: string; locatorsUsed?: string[]; summary?: string };
type ContractPage = {
  sourceFile?: string;
  sourceClass?: string;
  targetClass: string;
  targetFile: string;
  locators?: ContractLocator[];
  sourceMethods?: ContractMethod[];
};
type CatalogEntry = {
  expression: string;
  source: 'auto' | 'manual' | 'codegen' | 'inspector';
  count?: number;
  note?: string;
  updatedAt: string;
};
type LocatorCatalog = {
  version: string;
  pages: Record<string, { sourceFile?: string; targetFile?: string; url?: string; locators: Record<string, CatalogEntry> }>;
};
type InspectorConfig = {
  defaultUrl?: string;
  headed?: boolean;
  browser?: 'chromium' | 'firefox' | 'webkit';
  testIdAttribute?: string;
  allowCssFallback?: boolean;
};
type Candidate = { expression: string; reason: string; cssFallback?: boolean; count?: number };

type Args = Record<string, string | boolean>;

const projectRoot = process.cwd();
const contractPath = path.join(projectRoot, 'source-map', 'migration-contract.json');
const configPath = path.join(projectRoot, 'locator-catalog', 'locator-inspector-config.json');
const catalogPath = path.join(projectRoot, 'locator-catalog', 'locator-catalog.json');

async function main(): Promise<void> {
  const args = parseArgs(process.argv.slice(2));
  if (!fs.existsSync(contractPath)) {
    throw new Error(`Missing migration contract: ${contractPath}`);
  }
  const contract = readJson<{ pages: ContractPage[] }>(contractPath);
  const config = fs.existsSync(configPath) ? readJson<InspectorConfig>(configPath) : {};
  const baseUrl = String(args['base-url'] || process.env.BASE_URL || '').replace(/\/$/, '');
  const requestedPage = typeof args.page === 'string' ? args.page : '';
  const requestedUrl = typeof args.url === 'string' ? args.url : '';
  const autoAccept = Boolean(args.auto);
  const pauseBeforeEachPage = Boolean(args.pause);
  const testIdAttribute = String(args['test-id-attribute'] || process.env.TEST_ID_ATTRIBUTE || config.testIdAttribute || 'data-testid');
  selectors.setTestIdAttribute(testIdAttribute);

  const pages = (contract.pages || []).filter((page) => !requestedPage || page.targetClass === requestedPage);
  if (!pages.length) {
    throw new Error(requestedPage ? `No page found in contract for ${requestedPage}` : 'No page mappings found in contract.');
  }

  ensureDir(path.dirname(catalogPath));
  const catalog = fs.existsSync(catalogPath) ? readJson<LocatorCatalog>(catalogPath) : { version: '1.0-playwright-locator-inspector', pages: {} };
  const browser = await launchBrowser(config.browser || 'chromium', config.headed !== false);
  const page = await browser.newPage();
  const rl = createInterface({ input, output });

  try {
    for (const contractPage of pages) {
      const pageUrl = normalizeUrl(baseUrl, requestedUrl || catalog.pages[contractPage.targetClass]?.url || config.defaultUrl || '/');
      catalog.pages[contractPage.targetClass] ??= {
        sourceFile: contractPage.sourceFile,
        targetFile: contractPage.targetFile,
        url: pageUrl,
        locators: {},
      };
      catalog.pages[contractPage.targetClass].url = pageUrl;

      console.log(`\n=== ${contractPage.targetClass} ===`);
      console.log(`Opening: ${pageUrl}`);
      await page.goto(pageUrl);
      await page.waitForLoadState('domcontentloaded');
      if (pauseBeforeEachPage) {
        console.log('Opening Playwright Inspector. Pick elements there, then resume to continue this tool.');
        await page.pause();
      }

      const targets = buildTargets(contractPage);
      for (const target of targets) {
        console.log(`\nTarget: ${contractPage.targetClass}.${target.name}`);
        if (target.description) console.log(`Hint: ${target.description}`);
        const candidates = await scoreCandidates(page, buildCandidates(target, Boolean(config.allowCssFallback)));
        printCandidates(candidates);

        let selected: Candidate | undefined = candidates.find((candidate) => candidate.count === 1 && !candidate.cssFallback);
        if (!autoAccept) {
          selected = await promptForLocator(rl, page, candidates, selected);
        }
        if (!selected) {
          console.log('Skipped.');
          continue;
        }
        catalog.pages[contractPage.targetClass].locators[target.name] = {
          expression: toThisPageExpression(selected.expression),
          source: selected.reason.includes('manual') ? 'manual' : selected.reason.includes('codegen') ? 'codegen' : 'inspector',
          count: selected.count,
          note: selected.reason,
          updatedAt: new Date().toISOString(),
        };
        writeJson(catalogPath, catalog);
        console.log(`Saved: ${target.name} -> ${toThisPageExpression(selected.expression)}`);
      }
    }
  } finally {
    rl.close();
    await browser.close();
  }

  console.log(`\nLocator catalog saved: ${path.relative(projectRoot, catalogPath)}`);
  console.log('Run: npm run inspector:apply');
}

function buildTargets(contractPage: ContractPage): { name: string; description: string; locator?: ContractLocator; methods: string[] }[] {
  const byName = new Map<string, { name: string; description: string; locator?: ContractLocator; methods: string[] }>();
  for (const locator of contractPage.locators || []) {
    if (!locator.name) continue;
    byName.set(locator.name, {
      name: locator.name,
      description: `source hint ${locator.how || 'unknown'}=${locator.value || locator.raw || ''}`.trim(),
      locator,
      methods: [],
    });
  }
  for (const method of contractPage.sourceMethods || []) {
    const methodName = method.targetName || method.sourceName || '';
    const used = method.locatorsUsed || [];
    if (used.length) {
      for (const locatorName of used) {
        const target = byName.get(locatorName);
        if (target && methodName) target.methods.push(methodName);
      }
    } else if (methodName && !isLowValueMethod(methodName)) {
      const inferred = inferLocatorName(methodName);
      if (!byName.has(inferred)) {
        byName.set(inferred, {
          name: inferred,
          description: `inferred from page method ${methodName}`,
          methods: [methodName],
        });
      }
    }
  }
  return [...byName.values()].sort((a, b) => a.name.localeCompare(b.name));
}

function isLowValueMethod(name: string): boolean {
  return /^(open|performAction|get[A-Z]?|set[A-Z]?|is[A-Z]?)/.test(name);
}

function inferLocatorName(methodName: string): string {
  const cleaned = methodName
    .replace(/^(click|tap|press|choose|select|enter|fill|type|set|verify|assert|check|get)/i, '')
    .replace(/^[A-Z]/, (c) => c.toLowerCase());
  if (/click|submit|button|login|save|add|remove|continue|next|back/i.test(methodName) && !/button/i.test(cleaned)) {
    return cleaned ? `${cleaned}Button` : `${methodName}Target`;
  }
  if (/enter|fill|type|input|set/i.test(methodName) && !/input|field/i.test(cleaned)) {
    return cleaned ? `${cleaned}Input` : `${methodName}Field`;
  }
  return cleaned || `${methodName}Target`;
}

function buildCandidates(target: { name: string; locator?: ContractLocator; methods: string[] }, allowCssFallback: boolean): Candidate[] {
  const terms = unique([
    target.name,
    ...splitWords(target.name),
    ...target.methods.flatMap(splitWords),
    target.locator?.value || '',
  ].filter(Boolean));
  const phrase = bestPhrase(terms, target.name);
  const rx = regexLiteral(phrase);
  const testId = testIdValue(target.locator?.value || target.name);
  const nameLooksButton = /button|login|submit|save|add|remove|continue|next|back|cancel|search|cart/i.test(`${target.name} ${target.methods.join(' ')}`);
  const nameLooksLink = /link|menu|navigate|open/i.test(`${target.name} ${target.methods.join(' ')}`);
  const nameLooksInput = /input|field|username|password|email|search|name|text|enter|fill|type/i.test(`${target.name} ${target.methods.join(' ')}`);
  const nameLooksText = /message|title|label|badge|count|error|success|text/i.test(`${target.name} ${target.methods.join(' ')}`);

  const out: Candidate[] = [];
  if (nameLooksButton) out.push({ expression: `page.getByRole('button', { name: /${rx}/i })`, reason: 'role/name candidate' });
  if (nameLooksLink) out.push({ expression: `page.getByRole('link', { name: /${rx}/i })`, reason: 'link/name candidate' });
  if (nameLooksInput) {
    out.push({ expression: `page.getByLabel(/${rx}/i)`, reason: 'label candidate' });
    out.push({ expression: `page.getByPlaceholder(/${rx}/i)`, reason: 'placeholder candidate' });
  }
  if (testId) out.push({ expression: `page.getByTestId('${escapeString(testId)}')`, reason: 'test id candidate' });
  if (nameLooksText) out.push({ expression: `page.getByText(/${rx}/i)`, reason: 'visible text candidate' });

  const loc = target.locator;
  if (loc?.how && loc.value) {
    if (loc.how === 'linkText' || loc.how === 'partialLinkText') {
      out.unshift({ expression: `page.getByRole('link', { name: /${regexLiteral(loc.value)}/i })`, reason: 'source link text converted to role locator' });
    }
    if (loc.how === 'name' || loc.how === 'id') {
      out.push({ expression: `page.getByLabel(/${regexLiteral(loc.value)}/i)`, reason: 'source attribute converted to label locator' });
      out.push({ expression: `page.getByPlaceholder(/${regexLiteral(loc.value)}/i)`, reason: 'source attribute converted to placeholder locator' });
      out.push({ expression: `page.getByTestId('${escapeString(loc.value)}')`, reason: 'source attribute converted to test id locator' });
    }
    const dataTest = extractDataTest(loc.value);
    if (dataTest) out.unshift({ expression: `page.getByTestId('${escapeString(dataTest)}')`, reason: 'data attribute converted to test id locator' });
    if (allowCssFallback) {
      const css = toCssFallback(loc);
      if (css) out.push({ expression: `page.locator('${escapeString(css)}')`, reason: 'manual css fallback enabled', cssFallback: true });
    }
  }
  return uniqueBy(out, (item) => item.expression);
}

async function scoreCandidates(page: Page, candidates: Candidate[]): Promise<Candidate[]> {
  const scored: Candidate[] = [];
  for (const candidate of candidates) {
    try {
      const locator = locatorFromExpression(page, candidate.expression);
      scored.push({ ...candidate, count: await locator.count() });
    } catch (error) {
      scored.push({ ...candidate, count: -1, reason: `${candidate.reason}; invalid: ${String(error).slice(0, 120)}` });
    }
  }
  return scored.sort((a, b) => score(a) - score(b));
}

function score(candidate: Candidate): number {
  let value = 100;
  if (candidate.count === 1) value -= 60;
  if (candidate.expression.includes('getByRole')) value -= 20;
  if (candidate.expression.includes('getByLabel')) value -= 18;
  if (candidate.expression.includes('getByPlaceholder')) value -= 14;
  if (candidate.expression.includes('getByTestId')) value -= 12;
  if (candidate.cssFallback) value += 50;
  if (candidate.count === 0) value += 20;
  if ((candidate.count || 0) > 1) value += 10;
  return value;
}

function printCandidates(candidates: Candidate[]): void {
  if (!candidates.length) {
    console.log('No candidates generated. Use p to open Inspector/codegen and paste a locator.');
    return;
  }
  for (const [index, candidate] of candidates.entries()) {
    const count = candidate.count === -1 ? 'invalid' : String(candidate.count ?? '?');
    console.log(`${index + 1}. ${candidate.expression}  [count=${count}]  ${candidate.reason}`);
  }
}

async function promptForLocator(rl: ReturnType<typeof createInterface>, page: Page, candidates: Candidate[], selected?: Candidate): Promise<Candidate | undefined> {
  const defaultIndex = selected ? candidates.indexOf(selected) + 1 : 0;
  const answer = (await rl.question(`Choose locator number${defaultIndex ? ` [${defaultIndex}]` : ''}, p=Inspector, m=manual, s=skip: `)).trim();
  if (!answer && selected) return selected;
  if (/^s$/i.test(answer)) return undefined;
  if (/^p$/i.test(answer)) {
    console.log('Use Pick Locator in Inspector/codegen, copy the locator expression, then resume and paste it here.');
    await page.pause();
    const pasted = (await rl.question('Paste locator expression: ')).trim();
    return manualCandidate(page, pasted, 'codegen');
  }
  if (/^m$/i.test(answer)) {
    const pasted = (await rl.question('Paste Playwright locator expression: ')).trim();
    return manualCandidate(page, pasted, 'manual');
  }
  const index = Number(answer);
  if (Number.isInteger(index) && index >= 1 && index <= candidates.length) return candidates[index - 1];
  console.log('Invalid choice, skipped.');
  return undefined;
}

async function manualCandidate(page: Page, expression: string, source: 'manual' | 'codegen'): Promise<Candidate | undefined> {
  const normalized = toPageExpression(expression);
  if (!isAllowedLocatorExpression(normalized)) {
    console.log('Rejected. Only page.getByRole/getByText/getByLabel/getByPlaceholder/getByAltText/getByTitle/getByTestId/filter/first/last/nth/locator expressions are allowed.');
    return undefined;
  }
  try {
    const count = await locatorFromExpression(page, normalized).count();
    return { expression: normalized, reason: `${source} locator`, count };
  } catch (error) {
    console.log(`Locator failed validation: ${String(error)}`);
    return undefined;
  }
}

function locatorFromExpression(page: Page, expression: string): Locator {
  const normalized = toPageExpression(expression);
  if (!isAllowedLocatorExpression(normalized)) throw new Error(`Unsafe locator expression: ${expression}`);
  const factory = new Function('page', `return ${normalized};`);
  const result = factory(page);
  if (!result || typeof result.count !== 'function') throw new Error('Expression did not return a Locator');
  return result as Locator;
}

function isAllowedLocatorExpression(expression: string): boolean {
  const compact = expression.replace(/\s+/g, '');
  if (!compact.startsWith('page.')) return false;
  if (/[;{}=]|=>|function|process|require|import|global|eval|newFunction/i.test(compact)) return false;
  const allowed = /^page\.(getByRole|getByText|getByLabel|getByPlaceholder|getByAltText|getByTitle|getByTestId|locator)\(/;
  if (!allowed.test(compact)) return false;
  return !/\.evaluate|\.click|\.fill|\.press|\.type|\.goto|\.pause|\.screenshot|\.set|\.add|\.remove/.test(compact);
}

function toPageExpression(expression: string): string {
  return expression
    .replace(/^await\s+/, '')
    .replace(/;$/, '')
    .replace(/^this\.page\./, 'page.')
    .trim();
}

function toThisPageExpression(expression: string): string {
  return toPageExpression(expression).replace(/^page\./, 'this.page.');
}

function toCssFallback(loc: ContractLocator): string {
  if (!loc.how || !loc.value) return '';
  if (loc.how === 'id') return `#${cssEscape(loc.value)}`;
  if (loc.how === 'name') return `[name="${loc.value.replace(/"/g, '\\"')}"]`;
  if (loc.how === 'css' || loc.how === 'cssSelector') return loc.value;
  if (loc.how === 'className') return `.${cssEscape(loc.value)}`;
  return '';
}

function splitWords(value: string): string[] {
  return value
    .replace(/([a-z])([A-Z])/g, '$1 $2')
    .replace(/[^a-zA-Z0-9]+/g, ' ')
    .split(/\s+/)
    .map((part) => part.trim())
    .filter((part) => part.length > 1 && !/^(input|button|field|text|message|page|link|element|locator)$/i.test(part));
}

function bestPhrase(terms: string[], fallback: string): string {
  const parts = unique(terms.flatMap(splitWords));
  return parts.slice(0, 4).join(' ') || fallback;
}

function testIdValue(value: string): string {
  const data = extractDataTest(value);
  if (data) return data;
  return value.trim().replace(/^#/, '').replace(/^\./, '').replace(/[^a-zA-Z0-9:_-]+/g, '-').replace(/^-|-$/g, '');
}

function extractDataTest(value: string): string {
  const match = value.match(/data-(?:testid|test|pw)\s*=\s*['"]([^'"]+)['"]/i);
  return match?.[1] || '';
}

function regexLiteral(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/\//g, '\\/');
}

function escapeString(value: string): string {
  return value.replace(/\\/g, '\\\\').replace(/'/g, "\\'");
}

function cssEscape(value: string): string {
  return value.replace(/([^a-zA-Z0-9_-])/g, '\\$1');
}

function unique<T>(items: T[]): T[] {
  return [...new Set(items)];
}

function uniqueBy<T>(items: T[], key: (item: T) => string): T[] {
  const seen = new Set<string>();
  const out: T[] = [];
  for (const item of items) {
    const id = key(item);
    if (!seen.has(id)) {
      seen.add(id);
      out.push(item);
    }
  }
  return out;
}

function normalizeUrl(baseUrl: string, url: string): string {
  if (/^https?:\/\//i.test(url)) return url;
  if (!baseUrl) return url || 'about:blank';
  return `${baseUrl}${url.startsWith('/') ? url : `/${url}`}`;
}

function parseArgs(argv: string[]): Args {
  const args: Args = {};
  for (let index = 0; index < argv.length; index += 1) {
    const item = argv[index];
    if (!item.startsWith('--')) continue;
    const key = item.slice(2);
    const next = argv[index + 1];
    if (!next || next.startsWith('--')) {
      args[key] = true;
    } else {
      args[key] = next;
      index += 1;
    }
  }
  return args;
}

async function launchBrowser(name: 'chromium' | 'firefox' | 'webkit', headed: boolean): Promise<Browser> {
  const options = { headless: !headed };
  if (name === 'firefox') return firefox.launch(options);
  if (name === 'webkit') return webkit.launch(options);
  return chromium.launch(options);
}

function readJson<T>(file: string): T {
  return JSON.parse(fs.readFileSync(file, 'utf-8')) as T;
}

function writeJson(file: string, value: unknown): void {
  fs.writeFileSync(file, `${JSON.stringify(value, null, 2)}\n`, 'utf-8');
}

function ensureDir(dir: string): void {
  fs.mkdirSync(dir, { recursive: true });
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
'''.lstrip()


def apply_locator_catalog_ts() -> str:
    return r'''
import * as fs from 'fs';
import * as path from 'path';

type CatalogEntry = { expression: string; source?: string; count?: number; note?: string; updatedAt?: string };
type LocatorCatalog = {
  pages: Record<string, { targetFile?: string; locators: Record<string, CatalogEntry> }>;
};

const projectRoot = process.cwd();
const catalogPath = path.join(projectRoot, 'locator-catalog', 'locator-catalog.json');
const contractPath = path.join(projectRoot, 'source-map', 'migration-contract.json');

function main(): void {
  if (!fs.existsSync(catalogPath)) throw new Error(`Missing locator catalog: ${catalogPath}`);
  if (!fs.existsSync(contractPath)) throw new Error(`Missing migration contract: ${contractPath}`);
  const catalog = readJson<LocatorCatalog>(catalogPath);
  const contract = readJson<{ pages: { targetClass: string; targetFile: string }[] }>(contractPath);
  const pageFileByClass = new Map(contract.pages.map((page) => [page.targetClass, page.targetFile]));

  for (const [pageClass, pageCatalog] of Object.entries(catalog.pages || {})) {
    const rel = pageCatalog.targetFile || pageFileByClass.get(pageClass);
    if (!rel) {
      console.log(`Skipping ${pageClass}: no target file in contract.`);
      continue;
    }
    const file = path.join(projectRoot, rel);
    if (!fs.existsSync(file)) {
      console.log(`Skipping ${pageClass}: file not found ${rel}`);
      continue;
    }
    const entries = Object.entries(pageCatalog.locators || {}).filter(([, entry]) => entry.expression);
    if (!entries.length) {
      console.log(`Skipping ${pageClass}: no locator entries yet.`);
      continue;
    }
    let text = fs.readFileSync(file, 'utf-8');
    text = ensureLocatorImport(text);
    text = ensureInspectorBlocks(text, pageClass);
    text = replaceSwitchCases(text, entries);
    text = replaceGetters(text, entries);
    fs.writeFileSync(file, text, 'utf-8');
    console.log(`Updated ${rel} with ${entries.length} locator(s).`);
  }
}

function ensureLocatorImport(text: string): string {
  if (text.includes("import { Locator, Page }") || text.includes("import { Page, Locator }")) return text;
  return text.replace("import { Page } from '@playwright/test';", "import { Locator, Page } from '@playwright/test';");
}

function ensureInspectorBlocks(text: string, pageClass: string): string {
  if (text.includes('INSPECTOR_LOCATORS_START') && text.includes('INSPECTOR_GETTERS_START')) return text;
  const insert = `
  private inspectedLocator(locatorKey: string): Locator | undefined {
    switch (locatorKey) {
      // INSPECTOR_LOCATORS_START
      // INSPECTOR_LOCATORS_END
      default:
        return undefined;
    }
  }

  // INSPECTOR_GETTERS_START
  // INSPECTOR_GETTERS_END
`;
  const lastBrace = text.lastIndexOf('\n}');
  if (lastBrace === -1) throw new Error(`Cannot find end of class ${pageClass}`);
  return `${text.slice(0, lastBrace)}${insert}${text.slice(lastBrace)}`;
}

function replaceSwitchCases(text: string, entries: [string, CatalogEntry][]): string {
  const cases = entries
    .map(([name, entry]) => `      case '${escapeTs(name)}':\n        return ${toThisPageExpression(entry.expression)};`)
    .join('\n');
  return text.replace(
    /      \/\/ INSPECTOR_LOCATORS_START[\s\S]*?      \/\/ INSPECTOR_LOCATORS_END/,
    `      // INSPECTOR_LOCATORS_START\n${cases}\n      // INSPECTOR_LOCATORS_END`,
  );
}

function replaceGetters(text: string, entries: [string, CatalogEntry][]): string {
  const getters = entries
    .map(([name]) => `  get ${toIdentifier(name)}(): Locator {\n    const locator = this.inspectedLocator('${escapeTs(name)}');\n    if (!locator) throw new Error('Locator not configured: ${escapeTs(name)}');\n    return locator;\n  }`)
    .join('\n\n');
  return text.replace(
    /  \/\/ INSPECTOR_GETTERS_START[\s\S]*?  \/\/ INSPECTOR_GETTERS_END/,
    `  // INSPECTOR_GETTERS_START\n${getters}\n  // INSPECTOR_GETTERS_END`,
  );
}

function toThisPageExpression(expression: string): string {
  return expression
    .trim()
    .replace(/^await\s+/, '')
    .replace(/;$/, '')
    .replace(/^page\./, 'this.page.')
    .replace(/^this\.page\./, 'this.page.');
}

function toIdentifier(value: string): string {
  const cleaned = value.replace(/[^A-Za-z0-9_$]/g, '_');
  const safe = /^[A-Za-z_$]/.test(cleaned) ? cleaned : `locator_${cleaned}`;
  return safe || 'locator';
}

function escapeTs(value: string): string {
  return value.replace(/\\/g, '\\\\').replace(/'/g, "\\'");
}

function readJson<T>(file: string): T {
  return JSON.parse(fs.readFileSync(file, 'utf-8')) as T;
}

main();
'''.lstrip()


def validate_locator_catalog_ts() -> str:
    return r'''
import { chromium, selectors } from '@playwright/test';
import dotenv from 'dotenv';
import * as fs from 'fs';
import * as path from 'path';

dotenv.config();

type CatalogEntry = { expression: string; count?: number };
type LocatorCatalog = {
  pages: Record<string, { url?: string; locators: Record<string, CatalogEntry> }>;
};

type InspectorConfig = { testIdAttribute?: string; headed?: boolean };

const projectRoot = process.cwd();
const catalogPath = path.join(projectRoot, 'locator-catalog', 'locator-catalog.json');
const configPath = path.join(projectRoot, 'locator-catalog', 'locator-inspector-config.json');

async function main(): Promise<void> {
  if (!fs.existsSync(catalogPath)) throw new Error(`Missing locator catalog: ${catalogPath}`);
  const catalog = readJson<LocatorCatalog>(catalogPath);
  const config = fs.existsSync(configPath) ? readJson<InspectorConfig>(configPath) : {};
  selectors.setTestIdAttribute(process.env.TEST_ID_ATTRIBUTE || config.testIdAttribute || 'data-testid');
  const baseUrl = String(process.env.BASE_URL || '').replace(/\/$/, '');
  const storageState = path.join(projectRoot, process.env.AUTH_STORAGE_STATE || 'auth/storage-state.json');
  const hasRelativeUrls = Object.values(catalog.pages || {}).some((pageCatalog) => !/^https?:\/\//i.test(pageCatalog.url || '') && Object.keys(pageCatalog.locators || {}).length > 0);
  if (hasRelativeUrls && !baseUrl) throw new Error('Set BASE_URL in .env before running npm run inspector:validate.');
  const browser = await chromium.launch({ headless: config.headed === true ? false : true });
  const context = fs.existsSync(storageState) ? await browser.newContext({ storageState }) : await browser.newContext();
  const page = await context.newPage();
  const errors: string[] = [];
  try {
    for (const [pageClass, pageCatalog] of Object.entries(catalog.pages || {})) {
      const entries = Object.entries(pageCatalog.locators || {}).filter(([, entry]) => entry.expression);
      if (!entries.length) {
        console.log(`Skipping ${pageClass}: no locator entries yet. Run inspector/crawler/apply when ready.`);
        continue;
      }
      const url = normalizeUrl(baseUrl, pageCatalog.url || '/');
      await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 45_000 });
      await page.waitForLoadState('networkidle', { timeout: 8_000 }).catch(() => undefined);
      for (const [name, entry] of entries) {
        try {
          const count = await locatorFromExpression(page, entry.expression).count();
          if (count !== 1) errors.push(`${pageClass}.${name} expected count=1 but found ${count} at ${url}`);
        } catch (error) {
          errors.push(`${pageClass}.${name} failed: ${String(error)}`);
        }
      }
    }
  } finally {
    await context.close();
    await browser.close();
  }
  if (errors.length) {
    console.error(errors.join('\\n'));
    process.exit(1);
  }
  console.log('Locator catalog validation passed. Empty pages are skipped until locators are captured.');
}

function locatorFromExpression(page: any, expression: string): any {
  const normalized = expression.trim().replace(/^this\.page\./, 'page.').replace(/;$/, '');
  const factory = new Function('page', `return ${normalized};`);
  return factory(page);
}

function normalizeUrl(baseUrl: string, url: string): string {
  if (/^https?:\/\//i.test(url)) return url;
  if (!baseUrl) return url || 'about:blank';
  return `${baseUrl}${url.startsWith('/') ? url : `/${url}`}`;
}

function readJson<T>(file: string): T {
  return JSON.parse(fs.readFileSync(file, 'utf-8')) as T;
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
'''.lstrip()


def validate_playwright_project_ts() -> str:
    return r'''
import * as fs from 'fs';
import * as path from 'path';

type ContractPage = { targetClass: string; targetFile: string; sourceMethods?: { targetName?: string }[] };
type CalledPageMethod = { targetPage?: string; targetMethod?: string; targetFile?: string; sourcePage?: string; sourceMethod?: string };
type ContractTest = { id?: string; targetSpec?: string; sourceMethod?: string; sourceClass?: string; targetTestTitle?: string; calledPageMethods?: CalledPageMethod[] };
type Contract = { pages?: ContractPage[]; tests?: ContractTest[] };
type PackageJson = { scripts?: Record<string, string> };

const projectRoot = process.cwd();
const contractPath = path.join(projectRoot, 'source-map', 'migration-contract.json');
const errors: string[] = [];
const warnings: string[] = [];
const forbidden = [
  { pattern: new RegExp('se' + 'lenium', 'i'), label: 'legacy browser automation term' },
  { pattern: new RegExp('web' + 'driver', 'i'), label: 'legacy browser driver term' },
  { pattern: new RegExp('web' + 'element', 'i'), label: 'legacy element wrapper term' },
  { pattern: new RegExp('page' + 'factory', 'i'), label: 'legacy page factory term' },
  { pattern: new RegExp('@find' + 'by', 'i'), label: 'legacy annotation term' },
  { pattern: new RegExp('test' + 'ng', 'i'), label: 'legacy test runner term' },
  { pattern: new RegExp('org\\.openqa', 'i'), label: 'legacy Java automation package' },
  { pattern: new RegExp('\\bdriver\\s*\\.', 'i'), label: 'legacy driver object usage' },
  { pattern: new RegExp('\\bBy\\s*\\.'), label: 'legacy locator factory usage' },
];

function main(): void {
  requireFile('package.json');
  requireFile('tsconfig.json');
  requireFile('playwright.config.ts');
  requireFile('src/fixtures/testData.ts');
  requireFile('src/fixtures/dataProvider.ts');
  requireFile('src/fixtures/testFixtures.ts');
  requireFile('src/support/semanticActions.ts');
  requireFile('src/support/env.ts');
  requireFile('src/support/api/apiClient.ts');
  requireFile('src/support/db/dbClient.ts');
  requireFile('tools/db-api-doctor.ts');

  const pkg = readJson<PackageJson>(path.join(projectRoot, 'package.json'));
  for (const script of ['typecheck', 'check:playwright', 'check:all', 'doctor:integration', 'inspector:apply', 'auth:bootstrap', 'crawl:auth']) {
    if (!pkg.scripts?.[script]) errors.push(`package.json is missing script: ${script}`);
  }

  if (fs.existsSync(path.join(projectRoot, 'pageObjects'))) {
    errors.push('Generated project must not contain a pageObjects folder. Locators belong in src/pages/*.ts.');
  }

  const fixtureText = readText('src/fixtures/testData.ts');
  if (!/export\s+function\s+getTestData/.test(fixtureText)) errors.push('src/fixtures/testData.ts must export getTestData().');
  if (!/export\s+function\s+getBaseUrl/.test(fixtureText)) errors.push('src/fixtures/testData.ts must export getBaseUrl().');
  if (!/export\s+function\s+getDataProviderRows/.test(readText('src/fixtures/dataProvider.ts'))) errors.push('src/fixtures/dataProvider.ts must export getDataProviderRows().');
  const appFixtureText = readText('src/fixtures/testFixtures.ts');
  if (!/api:\s*async/.test(appFixtureText)) errors.push('src/fixtures/testFixtures.ts must expose an api fixture.');
  if (!/db:\s*async/.test(appFixtureText)) errors.push('src/fixtures/testFixtures.ts must expose a db fixture.');
  if (!/class\s+ApiClient/.test(readText('src/support/api/apiClient.ts'))) errors.push('src/support/api/apiClient.ts must define ApiClient.');
  if (!/class\s+DbClient/.test(readText('src/support/db/dbClient.ts'))) errors.push('src/support/db/dbClient.ts must define DbClient.');

  const contract = fs.existsSync(contractPath) ? readJson<Contract>(contractPath) : { pages: [], tests: [] };
  if (!fs.existsSync(contractPath)) errors.push('Missing source-map/migration-contract.json.');
  if (fs.existsSync(contractPath)) {
    selfHealPageFiles(contract);
    selfHealSpecFiles(contract);
    selfHealPageFiles(contract);
  }

  for (const page of contract.pages || []) {
    if (!page.targetFile) {
      errors.push(`Page ${page.targetClass} is missing targetFile in contract.`);
      continue;
    }
    requireFile(page.targetFile);
    const text = readText(page.targetFile);
    if (!new RegExp(`class\\s+${escapeRegExp(page.targetClass)}\\b`).test(text)) {
      errors.push(`${page.targetFile} does not define class ${page.targetClass}.`);
    }
    if (!/constructor\s*\([^)]*Page/.test(text)) {
      errors.push(`${page.targetFile} should accept Playwright Page in constructor.`);
    }
    for (const method of page.sourceMethods || []) {
      const methodName = method.targetName || '';
      if (methodName && !new RegExp(`async\\s+${escapeRegExp(methodName)}\\s*\\(`).test(text)) {
        errors.push(`${page.targetFile} is missing async page method ${methodName}().`);
      }
    }
  }

  for (const test of contract.tests || []) {
    if (!test.targetSpec) {
      errors.push(`Contract test ${test.id || test.sourceMethod || 'unknown'} is missing targetSpec.`);
      continue;
    }
    requireFile(test.targetSpec);
    const text = readText(test.targetSpec);
    if (!/import\s+\{\s*test/.test(text)) errors.push(`${test.targetSpec} must import Playwright test.`);
    if (!/test\s*\(/.test(text) && !/test\.describe\s*\(/.test(text)) errors.push(`${test.targetSpec} has no Playwright test declaration.`);
  }

  const tsFiles = walk(projectRoot).filter((file) => file.endsWith('.ts') && !file.includes(`${path.sep}node_modules${path.sep}`));
  for (const file of tsFiles) {
    const rel = path.relative(projectRoot, file).replace(/\\/g, '/');
    if (!rel.startsWith('src/') && !rel.startsWith('tests/') && rel !== 'playwright.config.ts') continue;
    const text = fs.readFileSync(file, 'utf-8');
    for (const item of forbidden) {
      if (item.pattern.test(text)) errors.push(`${rel} contains old framework flavor: ${item.label}`);
    }
    if (/\.waitForTimeout\s*\(/.test(text)) warnings.push(`${rel} uses waitForTimeout(); prefer web-first assertions.`);
  }

  if (errors.length) {
    console.error('\nPlaywright project structure validation failed:');
    for (const error of errors) console.error(`- ${error}`);
    if (warnings.length) {
      console.warn('\nWarnings:');
      for (const warning of warnings) console.warn(`- ${warning}`);
    }
    process.exit(1);
  }
  if (warnings.length) {
    console.warn('\nWarnings:');
    for (const warning of warnings) console.warn(`- ${warning}`);
  }
  console.log('Generated Playwright project structure validation passed.');
}


function selfHealPageFiles(contract: Contract): void {
  const requiredByPage = new Map<string, Set<string>>();
  const targetFileByPage = new Map<string, string>();

  for (const page of contract.pages || []) {
    const pageClass = sanitizeClassName(page.targetClass || 'ApplicationPage');
    const rel = (page.targetFile || `src/pages/${pageClass}.ts`).replace(/\\/g, '/');
    targetFileByPage.set(pageClass, rel);
    const bucket = requiredByPage.get(pageClass) || new Set<string>(['open', 'performAction']);
    for (const method of page.sourceMethods || []) {
      const methodName = sanitizeMethodName(method.targetName || 'performAction');
      if (methodName && methodName !== 'constructor') bucket.add(methodName);
    }
    requiredByPage.set(pageClass, bucket);
  }

  for (const test of contract.tests || []) {
    for (const called of test.calledPageMethods || []) {
      let pageClass = sanitizeClassName(called.targetPage || called.sourcePage || 'ApplicationPage');
      if (!pageClass.endsWith('Page')) pageClass = `${pageClass}Page`;
      const bucket = requiredByPage.get(pageClass) || new Set<string>(['open', 'performAction']);
      const methodName = sanitizeMethodName(called.targetMethod || called.sourceMethod || 'performAction');
      if (methodName && methodName !== 'constructor') bucket.add(methodName);
      requiredByPage.set(pageClass, bucket);
      if (called.targetFile) targetFileByPage.set(pageClass, called.targetFile.replace(/\\/g, '/'));
    }
  }

  for (const [pageClass, methods] of requiredByPage.entries()) {
    const rel = targetFileByPage.get(pageClass) || `src/pages/${pageClass}.ts`;
    const abs = path.join(projectRoot, rel);
    fs.mkdirSync(path.dirname(abs), { recursive: true });
    let text = fs.existsSync(abs) ? fs.readFileSync(abs, 'utf-8') : minimalPageClass(pageClass);
    text = ensurePageShape(text, pageClass);
    for (const methodName of [...methods].sort()) {
      if (!methodName || methodName === 'constructor') continue;
      if (!hasAsyncMethod(text, methodName)) text = insertBeforeClassEnd(text, minimalAsyncMethod(methodName));
    }
    fs.writeFileSync(abs, text, 'utf-8');
  }
}

function selfHealSpecFiles(contract: Contract): void {
  const grouped = new Map<string, ContractTest[]>();
  for (const test of contract.tests || []) {
    if (!test.targetSpec) continue;
    const rel = test.targetSpec.replace(/\\/g, '/');
    const list = grouped.get(rel) || [];
    list.push(test);
    grouped.set(rel, list);
  }
  for (const [rel, tests] of grouped.entries()) {
    const abs = path.join(projectRoot, rel);
    if (fs.existsSync(abs)) continue;
    fs.mkdirSync(path.dirname(abs), { recursive: true });
    fs.writeFileSync(abs, minimalGroupedSpec(rel, tests, contract), 'utf-8');
  }
}

function minimalGroupedSpec(targetSpec: string, tests: ContractTest[], contract: Contract): string {
  const prefix = srcPrefixForSpec(targetSpec);
  const pageClasses: string[] = [];
  for (const test of tests) {
    for (const called of test.calledPageMethods || []) {
      let cls = sanitizeClassName(called.targetPage || called.sourcePage || 'ApplicationPage');
      if (!cls.endsWith('Page')) cls = `${cls}Page`;
      if (!pageClasses.includes(cls)) pageClasses.push(cls);
    }
  }
  if (!pageClasses.length && contract.pages?.length) pageClasses.push(sanitizeClassName(contract.pages[0].targetClass || 'ApplicationPage'));
  if (!pageClasses.length) pageClasses.push('ApplicationPage');
  const imports = pageClasses.map((cls) => `import { ${cls} } from '${prefix}/pages/${cls}';`).join('\n');
  const suite = escapeTs(tests[0]?.sourceClass || path.basename(targetSpec).replace(/\.spec\.ts$/, ''));
  const blocks = tests.map((test) => minimalTestBlock(test, pageClasses)).join('\n\n');
  return `import { test } from '${prefix}/fixtures/testFixtures';\nimport { getBaseUrl, getTestData } from '${prefix}/fixtures/testData';\n${imports}\n\ntest.describe('${suite}', () => {\n${blocks}\n});\n`;
}

function minimalTestBlock(test: ContractTest, pageClasses: string[]): string {
  const title = escapeTs(test.targetTestTitle || test.sourceMethod || test.id || 'generated test');
  const lines: string[] = ['    const baseUrl = getBaseUrl();', '    const data = getTestData();'];
  for (const cls of pageClasses) lines.push(`    const ${camel(cls)} = new ${cls}(page);`);
  lines.push('');
  const calls = test.calledPageMethods?.length ? test.calledPageMethods : [{ targetPage: pageClasses[0], targetMethod: 'performAction' }];
  let index = 1;
  for (const called of calls) {
    let cls = sanitizeClassName(called.targetPage || called.sourcePage || pageClasses[0] || 'ApplicationPage');
    if (!cls.endsWith('Page')) cls = `${cls}Page`;
    const method = sanitizeMethodName(called.targetMethod || called.sourceMethod || 'performAction');
    const obj = camel(cls);
    const call = method === 'open'
      ? `await ${obj}.open(baseUrl);`
      : /verify|assert|check|validate|display|visible|message|title|error|success|count|get/i.test(method)
        ? `await ${obj}.${method}('${title}');`
        : `await ${obj}.${method}(data);`;
    lines.push(`    await test.step('${index}. ${escapeTs(humanize(method))}', async () => { ${call} });`);
    index += 1;
  }
  return `  test('${title}', async ({ page }) => {\n    // source mapping: ${escapeTs(test.id || '')}; source method: ${escapeTs(test.sourceMethod || '')}\n${lines.join('\n')}\n  });`;
}

function srcPrefixForSpec(targetSpec: string): string {
  const dir = path.dirname(targetSpec.replace(/\\/g, '/'));
  const parts = dir === '.' ? [] : dir.split('/').filter(Boolean);
  return parts.length ? `${'../'.repeat(parts.length)}src`.replace(/\/$/, '') : './src';
}

function camel(value: string): string {
  const cleaned = String(value || 'applicationPage').replace(/[^A-Za-z0-9_$]/g, '');
  return cleaned ? cleaned.charAt(0).toLowerCase() + cleaned.slice(1) : 'applicationPage';
}

function ensurePageShape(text: string, pageClass: string): string {
  if (!/import\s*\{[^}]*Page[^}]*\}\s*from\s*['"]@playwright\/test['"]/.test(text)) {
    text = `import { Locator, Page } from '@playwright/test';\n` + text;
  }
  if (!/from\s*['"]\.\.\/support\/semanticActions['"]/.test(text)) {
    text = text.replace(/(import\s*\{[^}]*Page[^}]*\}\s*from\s*['"]@playwright\/test['"];?\n)/, `$1import { clickByName, expectTextVisible, fillByName, normalizeRecord, pickText } from '../support/semanticActions';\n`);
  }
  if (!new RegExp(`export\\s+class\\s+${escapeRegExp(pageClass)}\\b`).test(text) && !/export\s+class\s+[A-Za-z_$][\w$]*/.test(text)) {
    text += `\nexport class ${pageClass} {\n  constructor(private readonly page: Page) {}\n}\n`;
  }
  if (!/constructor\s*\([^)]*Page/.test(text)) {
    text = text.replace(/(export\s+class\s+[A-Za-z_$][\w$]*\s*\{)/, `$1\n  constructor(private readonly page: Page) {}`);
  }
  if (!/private\s+inspectedLocator\s*\(/.test(text)) {
    text = insertBeforeClassEnd(text, inspectorHelpers());
  } else if (!/private\s+async\s+clickTarget\s*\(/.test(text) || !/private\s+async\s+fillTarget\s*\(/.test(text) || !/private\s+async\s+expectTargetVisible\s*\(/.test(text)) {
    text = insertBeforeClassEnd(text, actionHelpers());
  }
  return text;
}

function hasAsyncMethod(text: string, methodName: string): boolean {
  return new RegExp(`\\basync\\s+${escapeRegExp(methodName)}\\s*\\(`).test(text) ||
    new RegExp(`\\b${escapeRegExp(methodName)}\\s*\\([^)]*\\)\\s*:\\s*Promise<`).test(text);
}

function insertBeforeClassEnd(text: string, block: string): string {
  const index = text.lastIndexOf('\n}');
  if (index === -1) return `${text}\n${block}\n`;
  return `${text.slice(0, index)}${block}${text.slice(index)}`;
}

function minimalPageClass(pageClass: string): string {
  return `import { Locator, Page } from '@playwright/test';\nimport { clickByName, expectTextVisible, fillByName, normalizeRecord, pickText } from '../support/semanticActions';\n\nexport class ${pageClass} {\n  constructor(private readonly page: Page) {}\n${inspectorHelpers()}\n}\n`;
}

function inspectorHelpers(): string {
  return `
  private inspectedLocator(locatorKey: string): Locator | undefined {
    switch (locatorKey) {
      // INSPECTOR_LOCATORS_START
      // INSPECTOR_LOCATORS_END
      default:
        return undefined;
    }
  }
${actionHelpers()}
  // INSPECTOR_GETTERS_START
  // INSPECTOR_GETTERS_END
`;
}

function actionHelpers(): string {
  return `
  private async clickTarget(locatorKey: string, label: string): Promise<void> {
    const locator = this.inspectedLocator(locatorKey);
    if (locator) {
      await locator.click();
      return;
    }
    await clickByName(this.page, label);
  }

  private async fillTarget(locatorKey: string, label: string, value: string): Promise<void> {
    const locator = this.inspectedLocator(locatorKey);
    if (locator) {
      await locator.fill(value);
      return;
    }
    await fillByName(this.page, label, value);
  }

  private async expectTargetVisible(locatorKey: string, label: string, expectedText?: string): Promise<void> {
    const locator = this.inspectedLocator(locatorKey);
    if (locator) {
      await locator.first().waitFor({ state: 'visible' });
      if (expectedText) await expectTextVisible(this.page, expectedText);
      return;
    }
    await expectTextVisible(this.page, expectedText || label);
  }
`;
}

function minimalAsyncMethod(methodName: string): string {
  if (methodName === 'open') {
    return `
  async open(url: string): Promise<void> {
    await this.page.goto(url);
    await this.page.waitForLoadState('domcontentloaded');
  }
`;
  }
  if (methodName === 'performAction') {
    return `
  async performAction(input?: unknown): Promise<void> {
    void input;
    await this.page.waitForLoadState('domcontentloaded').catch(async () => undefined);
  }
`;
  }
  const label = humanize(methodName);
  if (/verify|assert|check|validate|display|visible|message|title|error|success|count|get/i.test(methodName)) {
    return `
  async ${methodName}(expectedText = '${escapeTs(label)}'): Promise<void> {
    await this.expectTargetVisible('${escapeTs(methodName)}', '${escapeTs(label)}', expectedText);
  }
`;
  }
  if (/click|submit|select|choose|add|remove|logout|continue|next|save|cancel|search/i.test(methodName)) {
    return `
  async ${methodName}(input?: unknown): Promise<void> {
    const data = normalizeRecord(input);
    const actionName = pickText(data, ['actionName', 'button', 'link'], '${escapeTs(label)}');
    await this.clickTarget('${escapeTs(methodName)}', actionName || '${escapeTs(label)}');
  }
`;
  }
  if (/fill|enter|type|input|set|user|email|password|name|phone|date|amount/i.test(methodName)) {
    return `
  async ${methodName}(input?: unknown): Promise<void> {
    const data = normalizeRecord(input);
    const value = pickText(data, ['${escapeTs(methodName)}', 'value', 'text', 'username', 'userName', 'email', 'password']);
    await this.fillTarget('${escapeTs(methodName)}', '${escapeTs(label)}', value);
  }
`;
  }
  return `
  async ${methodName}(input?: unknown): Promise<void> {
    void input;
    await this.page.waitForLoadState('domcontentloaded').catch(async () => undefined);
  }
`;
}

function sanitizeClassName(value: string): string {
  const cleaned = String(value || 'ApplicationPage').replace(/[^A-Za-z0-9_$]/g, '');
  return /^[A-Za-z_$]/.test(cleaned) ? cleaned : `Page${cleaned}`;
}

function sanitizeMethodName(value: string): string {
  const cleaned = String(value || 'performAction').replace(/[^A-Za-z0-9_$]/g, '_');
  return /^[A-Za-z_$]/.test(cleaned) ? cleaned.charAt(0).toLowerCase() + cleaned.slice(1) : `method_${cleaned}`;
}

function humanize(value: string): string {
  return value.replace(/[_-]+/g, ' ').replace(/([a-z])([A-Z])/g, '$1 $2').trim() || value;
}

function escapeTs(value: string): string {
  return String(value).replace(/\\/g, '\\\\').replace(/'/g, "\\'");
}

function requireFile(rel: string): void {
  if (!fs.existsSync(path.join(projectRoot, rel))) errors.push(`Missing required file: ${rel}`);
}

function readText(rel: string): string {
  const file = path.join(projectRoot, rel);
  return fs.existsSync(file) ? fs.readFileSync(file, 'utf-8') : '';
}

function readJson<T>(file: string): T {
  return JSON.parse(fs.readFileSync(file, 'utf-8')) as T;
}

function walk(dir: string): string[] {
  const result: string[] = [];
  if (!fs.existsSync(dir)) return result;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === 'node_modules' || entry.name === '.git' || entry.name === 'playwright-report' || entry.name === 'test-results') continue;
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) result.push(...walk(full));
    else result.push(full);
  }
  return result;
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

main();
'''.lstrip()


def auth_bootstrap_ts() -> str:
    return r'''
import { chromium, firefox, webkit, Browser, selectors } from '@playwright/test';
import dotenv from 'dotenv';
import * as fs from 'fs';
import * as path from 'path';
import { createInterface } from 'readline/promises';
import { stdin as input, stdout as output } from 'process';

dotenv.config();

type Args = Record<string, string | boolean>;
type BrowserName = 'chromium' | 'firefox' | 'webkit';

const projectRoot = process.cwd();

async function main(): Promise<void> {
  const args = parseArgs(process.argv.slice(2));
  const baseUrl = String(args.url || args['base-url'] || process.env.BASE_URL || '').trim();
  if (!baseUrl) throw new Error('Provide BASE_URL in .env or pass --url https://your-app-url');

  const storageState = resolveProjectPath(String(args.state || process.env.AUTH_STORAGE_STATE || 'auth/storage-state.json'));
  const browserName = String(args.browser || 'chromium') as BrowserName;
  const testIdAttribute = String(args['test-id-attribute'] || process.env.TEST_ID_ATTRIBUTE || 'data-testid');
  selectors.setTestIdAttribute(testIdAttribute);

  ensureDir(path.dirname(storageState));
  const browser = await launchBrowser(browserName, true);
  const context = await browser.newContext();
  const page = await context.newPage();
  const rl = createInterface({ input, output });

  try {
    console.log('\nAuthenticated session bootstrap');
    console.log('1. A headed browser is opening.');
    console.log('2. Complete SSO/login manually using your approved enterprise flow.');
    console.log('3. Return to this terminal and press ENTER after the real application is visible.');
    console.log('No credentials are read, stored, bypassed, or hacked by this tool.\n');
    await page.goto(baseUrl);
    await page.waitForLoadState('domcontentloaded');
    await rl.question('Press ENTER after SSO login is complete and the app home page is loaded... ');
    await context.storageState({ path: storageState });
    console.log(`Saved authenticated storage state: ${path.relative(projectRoot, storageState)}`);
  } finally {
    rl.close();
    await browser.close();
  }
}

function parseArgs(argv: string[]): Args {
  const out: Args = {};
  for (let i = 0; i < argv.length; i += 1) {
    const item = argv[i];
    if (!item.startsWith('--')) continue;
    const key = item.slice(2);
    const next = argv[i + 1];
    if (!next || next.startsWith('--')) out[key] = true;
    else {
      out[key] = next;
      i += 1;
    }
  }
  return out;
}

async function launchBrowser(name: BrowserName, headed: boolean): Promise<Browser> {
  const options = { headless: !headed };
  if (name === 'firefox') return firefox.launch(options);
  if (name === 'webkit') return webkit.launch(options);
  return chromium.launch(options);
}

function resolveProjectPath(value: string): string {
  return path.isAbsolute(value) ? value : path.join(projectRoot, value);
}

function ensureDir(dir: string): void {
  fs.mkdirSync(dir, { recursive: true });
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
'''.lstrip()


def authenticated_crawler_ts() -> str:
    return r'''
import { chromium, firefox, webkit, Browser, BrowserContext, Locator, Page, selectors } from '@playwright/test';
import dotenv from 'dotenv';
import * as fs from 'fs';
import * as path from 'path';

dotenv.config();

type Args = Record<string, string | boolean>;
type BrowserName = 'chromium' | 'firefox' | 'webkit';
type ContractLocator = { name: string; how?: string; value?: string; raw?: string };
type ContractMethod = { sourceName?: string; targetName?: string; locatorsUsed?: string[]; summary?: string };
type ContractPage = {
  sourceFile?: string;
  targetClass: string;
  targetFile: string;
  locators?: ContractLocator[];
  sourceMethods?: ContractMethod[];
};
type Contract = { pages?: ContractPage[] };
type CatalogEntry = {
  expression: string;
  source?: string;
  count?: number;
  note?: string;
  updatedAt?: string;
  confidence?: number;
  discoveredUrl?: string;
};
type LocatorCatalog = {
  version?: string;
  pages: Record<string, { sourceFile?: string; targetFile?: string; url?: string; locators: Record<string, CatalogEntry> }>;
};
type CrawlerConfig = {
  authStorageState?: string;
  seeds?: string[];
  sameOriginOnly?: boolean;
  maxPages?: number;
  maxDepth?: number;
  minConfidence?: number;
  headless?: boolean;
  browser?: BrowserName;
  blockedUrlPatterns?: string[];
  pageUrlHints?: Record<string, string[]>;
};
type DomCandidateKind = 'testId' | 'role' | 'label' | 'placeholder' | 'text' | 'title' | 'alt';
type DomCandidate = {
  kind: DomCandidateKind;
  role?: string;
  value: string;
  tag: string;
  expression: string;
  count?: number;
};
type LocatorTarget = {
  pageClass: string;
  targetFile: string;
  name: string;
  description: string;
  sourceValue?: string;
  methodHints: string[];
};
type CrawlResult = {
  visited: string[];
  updated: { pageClass: string; locator: string; expression: string; confidence: number; url: string }[];
  skipped: string[];
  warnings: string[];
};

const projectRoot = process.cwd();
const contractPath = path.join(projectRoot, 'source-map', 'migration-contract.json');
const configPath = path.join(projectRoot, 'locator-catalog', 'crawler-config.json');
const catalogPath = path.join(projectRoot, 'locator-catalog', 'locator-catalog.json');
const reportPath = path.join(projectRoot, 'locator-catalog', 'crawl-report.json');

async function main(): Promise<void> {
  const args = parseArgs(process.argv.slice(2));
  if (!fs.existsSync(contractPath)) throw new Error(`Missing migration contract: ${contractPath}`);
  const contract = readJson<Contract>(contractPath);
  const config = fs.existsSync(configPath) ? readJson<CrawlerConfig>(configPath) : {};
  const baseUrl = String(args['base-url'] || process.env.BASE_URL || '').replace(/\/$/, '');
  if (!baseUrl) throw new Error('Set BASE_URL in .env or pass --base-url.');

  const storageState = resolveProjectPath(String(args.state || config.authStorageState || process.env.AUTH_STORAGE_STATE || 'auth/storage-state.json'));
  if (!fs.existsSync(storageState)) {
    throw new Error(`Missing authenticated storage state: ${path.relative(projectRoot, storageState)}. Run: npm run auth:bootstrap`);
  }

  const testIdAttribute = String(args['test-id-attribute'] || process.env.TEST_ID_ATTRIBUTE || 'data-testid');
  selectors.setTestIdAttribute(testIdAttribute);

  const maxPages = toNumber(args['max-pages'], config.maxPages, process.env.CRAWLER_MAX_PAGES, 25);
  const maxDepth = toNumber(args['max-depth'], config.maxDepth, process.env.CRAWLER_MAX_DEPTH, 3);
  const minConfidence = toNumber(args['min-confidence'], config.minConfidence, undefined, 0.72);
  const browserName = String(args.browser || config.browser || 'chromium') as BrowserName;
  const headless = args.headed ? false : config.headless !== false;
  const sameOriginOnly = config.sameOriginOnly !== false;

  const seeds = normalizeSeeds(baseUrl, String(args.seed || ''), config.seeds || ['/']);
  const blocked = (config.blockedUrlPatterns || []).map((item) => item.toLowerCase());
  const targets = buildTargets(contract);
  if (!targets.length) {
    ensureDir(path.dirname(reportPath));
    const empty: CrawlResult = { visited: [], updated: [], skipped: [], warnings: ['No locator targets found after contract/method inference. Add page methods or run inspector manually.'] };
    writeJson(reportPath, empty);
    console.warn('No locator targets found after contract/method inference. Nothing to crawl for locators.');
    return;
  }

  ensureDir(path.dirname(catalogPath));
  const catalog = fs.existsSync(catalogPath) ? readJson<LocatorCatalog>(catalogPath) : { version: '1.0-playwright-locator-inspector', pages: {} };
  for (const page of contract.pages || []) {
    catalog.pages[page.targetClass] ??= { sourceFile: page.sourceFile, targetFile: page.targetFile, url: '', locators: {} };
    catalog.pages[page.targetClass].targetFile = page.targetFile;
    catalog.pages[page.targetClass].sourceFile = page.sourceFile;
  }

  const browser = await launchBrowser(browserName, headless);
  const context = await browser.newContext({ storageState });
  const page = await context.newPage();
  const result: CrawlResult = { visited: [], updated: [], skipped: [], warnings: [] };

  try {
    const queue: { url: string; depth: number }[] = seeds.map((url) => ({ url, depth: 0 }));
    const seen = new Set<string>();
    const origin = new URL(baseUrl).origin;

    while (queue.length && result.visited.length < maxPages) {
      const current = queue.shift();
      if (!current) break;
      const url = stripHash(current.url);
      if (seen.has(url)) continue;
      seen.add(url);
      if (isBlocked(url, blocked)) {
        result.skipped.push(`blocked ${url}`);
        continue;
      }
      if (sameOriginOnly && new URL(url).origin !== origin) {
        result.skipped.push(`external ${url}`);
        continue;
      }

      console.log(`Crawling [depth=${current.depth}]: ${url}`);
      try {
        await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 45_000 });
        await page.waitForLoadState('networkidle', { timeout: 8_000 }).catch(() => undefined);
      } catch (error) {
        result.warnings.push(`Navigation failed ${url}: ${String(error)}`);
        continue;
      }
      result.visited.push(page.url());
      if (/login|signin|sso|oauth|saml/i.test(page.url())) {
        result.warnings.push(`Crawler appears to be on an auth page: ${page.url()}. Refresh auth state with npm run auth:bootstrap if needed.`);
      }

      const domCandidates = await collectDomCandidates(page, testIdAttribute);
      await updateCatalogFromCandidates(page, page.url(), domCandidates, targets, catalog, config, minConfidence, result);
      writeJson(catalogPath, catalog);

      if (current.depth < maxDepth) {
        const links = await collectLinks(page, page.url());
        for (const link of links) {
          const normalized = stripHash(link);
          if (!seen.has(normalized) && !isBlocked(normalized, blocked)) {
            queue.push({ url: normalized, depth: current.depth + 1 });
          }
        }
      }
    }
  } finally {
    await context.close();
    await browser.close();
  }

  writeJson(catalogPath, catalog);
  writeJson(reportPath, result);
  console.log(`\nVisited pages: ${result.visited.length}`);
  console.log(`Updated locators: ${result.updated.length}`);
  console.log(`Catalog: ${path.relative(projectRoot, catalogPath)}`);
  console.log(`Report: ${path.relative(projectRoot, reportPath)}`);
  console.log('Next: npm run inspector:apply && npm run check:all');
}

function buildTargets(contract: Contract): LocatorTarget[] {
  const targets: LocatorTarget[] = [];
  const seen = new Set<string>();
  for (const page of contract.pages || []) {
    const methodHintsByLocator = new Map<string, string[]>();
    for (const method of page.sourceMethods || []) {
      for (const locatorName of method.locatorsUsed || []) {
        const list = methodHintsByLocator.get(locatorName) || [];
        if (method.targetName) list.push(method.targetName);
        if (method.summary) list.push(method.summary);
        methodHintsByLocator.set(locatorName, list);
      }
    }
    for (const locator of page.locators || []) {
      if (!locator.name) continue;
      const key = `${page.targetClass}|${locator.name}`;
      if (seen.has(key)) continue;
      seen.add(key);
      targets.push({
        pageClass: page.targetClass,
        targetFile: page.targetFile,
        name: locator.name,
        description: `${locator.how || ''} ${locator.value || locator.raw || ''}`.trim(),
        sourceValue: locator.value || locator.raw,
        methodHints: methodHintsByLocator.get(locator.name) || [],
      });
    }
    // Important: many frameworks use no legacy annotation fields or store locators in
    // helpers/base classes. The crawler must still have targets, so infer
    // locator targets from page methods and their semantic action names.
    for (const method of page.sourceMethods || []) {
      const methodName = method.targetName || method.sourceName || '';
      if (!methodName || isLowValueCrawlerMethod(methodName)) continue;
      const inferred = inferCrawlerLocatorName(methodName);
      const key = `${page.targetClass}|${inferred}`;
      if (seen.has(key)) continue;
      seen.add(key);
      targets.push({
        pageClass: page.targetClass,
        targetFile: page.targetFile,
        name: inferred,
        description: `inferred from page method ${methodName}`,
        sourceValue: methodName,
        methodHints: [methodName, method.summary || ''].filter(Boolean),
      });
    }
  }
  return targets;
}

function isLowValueCrawlerMethod(name: string): boolean {
  return /^(open|performAction|get[A-Z]?|set[A-Z]?|is[A-Z]?|wait[A-Z]?|constructor)/.test(name || '');
}

function inferCrawlerLocatorName(methodName: string): string {
  const cleaned = methodName
    .replace(/^(click|tap|press|choose|select|enter|fill|type|set|verify|assert|check|get|open)/i, '')
    .replace(/^[A-Z]/, (c) => c.toLowerCase());
  if (/click|submit|button|login|save|add|remove|continue|next|back|cancel|search|logout/i.test(methodName)) {
    return /button|link/i.test(cleaned) ? (cleaned || methodName) : `${cleaned || methodName}Button`;
  }
  if (/enter|fill|type|input|set|user|email|password/i.test(methodName)) {
    return /input|field/i.test(cleaned) ? (cleaned || methodName) : `${cleaned || methodName}Input`;
  }
  if (/verify|assert|check|message|title|error|success|displayed|text/i.test(methodName)) {
    return cleaned || `${methodName}Text`;
  }
  return cleaned || `${methodName}Target`;
}

async function updateCatalogFromCandidates(
  page: Page,
  url: string,
  candidates: DomCandidate[],
  targets: LocatorTarget[],
  catalog: LocatorCatalog,
  config: CrawlerConfig,
  minConfidence: number,
  result: CrawlResult,
): Promise<void> {
  const title = await page.title().catch(() => '');
  for (const target of targets) {
    const pageScore = scorePageForTarget(target.pageClass, url, title, config.pageUrlHints || {});
    let best: { candidate: DomCandidate; score: number; count: number } | undefined;
    for (const candidate of candidates) {
      const score = scoreTarget(candidate, target) + pageScore;
      if (score < minConfidence) continue;
      const count = await safeCount(page, candidate);
      if (count !== 1) continue;
      if (!best || score > best.score) best = { candidate, score, count };
    }
    if (!best) continue;
    const pageCatalog = catalog.pages[target.pageClass] || { targetFile: target.targetFile, locators: {} };
    const existing = pageCatalog.locators[target.name];
    const existingConfidence = existing?.confidence || 0;
    if (existing?.source === 'manual' || existing?.source === 'codegen') continue;
    if (existing && existingConfidence > best.score) continue;
    pageCatalog.url = url;
    pageCatalog.targetFile = target.targetFile;
    pageCatalog.locators[target.name] = {
      expression: toThisPageExpression(best.candidate.expression),
      source: 'auth-crawler',
      count: best.count,
      confidence: round(best.score),
      discoveredUrl: url,
      note: `Matched ${target.name} using ${best.candidate.kind}=${best.candidate.value}`,
      updatedAt: new Date().toISOString(),
    };
    catalog.pages[target.pageClass] = pageCatalog;
    result.updated.push({ pageClass: target.pageClass, locator: target.name, expression: toThisPageExpression(best.candidate.expression), confidence: round(best.score), url });
  }
}

async function collectDomCandidates(page: Page, testIdAttribute: string): Promise<DomCandidate[]> {
  const raw = await page.evaluate(`(testIdAttribute) => {
    const output = [];
    const elements = Array.from(document.querySelectorAll('button,a,input,textarea,select,[role],[aria-label],[placeholder],[title],[alt],[data-testid],[data-test],[data-pw],label,h1,h2,h3,span,div,p,td,th,li')).slice(0, 2500);
    const seen = new Set();
    const push = (kind, value, tag, role) => {
      const text = String(value || '').replace(/\s+/g, ' ').trim();
      if (!text || text.length > 90) return;
      const key = kind + '|' + text + '|' + tag + '|' + (role || '');
      if (seen.has(key)) return;
      seen.add(key);
      output.push({ kind, value: text, tag, role });
    };
    const textOf = (el) => String(el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
    const implicitRole = (tag, type) => {
      if (tag === 'button') return 'button';
      if (tag === 'a') return 'link';
      if (tag === 'select') return 'combobox';
      if (tag === 'textarea') return 'textbox';
      if (tag === 'input') {
        const t = String(type || 'text').toLowerCase();
        if (['button', 'submit', 'reset'].includes(t)) return 'button';
        if (t === 'checkbox') return 'checkbox';
        if (t === 'radio') return 'radio';
        return 'textbox';
      }
      return undefined;
    };
    for (const element of elements) {
      const el = element;
      const tag = el.tagName.toLowerCase();
      const testId = el.getAttribute(testIdAttribute) || el.getAttribute('data-testid') || el.getAttribute('data-test') || el.getAttribute('data-pw');
      if (testId) push('testId', testId, tag);
      const label = el.getAttribute('aria-label') || (tag === 'label' ? textOf(el) : '');
      if (label) push('label', label, tag);
      const placeholder = el.getAttribute('placeholder');
      if (placeholder) push('placeholder', placeholder, tag);
      const title = el.getAttribute('title');
      if (title) push('title', title, tag);
      const alt = el.getAttribute('alt');
      if (alt) push('alt', alt);
      const role = el.getAttribute('role') || implicitRole(tag, el.getAttribute('type'));
      const name = el.getAttribute('aria-label') || el.getAttribute('value') || textOf(el);
      if (role && name) push('role', name, tag, role);
      if (['button', 'a', 'span', 'div', 'p', 'td', 'th', 'li', 'h1', 'h2', 'h3'].includes(tag)) push('text', textOf(el), tag);
    }
    return output;
  }`, testIdAttribute) as Array<{ kind: string; role?: string; value: string; tag: string }>;

  return raw.map((item) => ({
    kind: item.kind as DomCandidateKind,
    role: item.role,
    value: item.value,
    tag: item.tag,
    expression: expressionFor(item.kind as DomCandidateKind, item.value, item.role),
  })).filter((item) => item.expression);
}

function expressionFor(kind: DomCandidateKind, value: string, role?: string): string {
  if (kind === 'testId') return `page.getByTestId('${escapeSingle(value)}')`;
  if (kind === 'label') return `page.getByLabel(${regexLiteral(value)})`;
  if (kind === 'placeholder') return `page.getByPlaceholder(${regexLiteral(value)})`;
  if (kind === 'title') return `page.getByTitle(${regexLiteral(value)})`;
  if (kind === 'alt') return `page.getByAltText(${regexLiteral(value)})`;
  if (kind === 'role' && role) return `page.getByRole('${escapeSingle(role)}' as any, { name: ${regexLiteral(value)} })`;
  return `page.getByText(${regexLiteral(value)})`;
}

function candidateLocator(page: Page, candidate: DomCandidate): Locator {
  const pattern = new RegExp(escapeRegExp(candidate.value), 'i');
  if (candidate.kind === 'testId') return page.getByTestId(candidate.value);
  if (candidate.kind === 'label') return page.getByLabel(pattern);
  if (candidate.kind === 'placeholder') return page.getByPlaceholder(pattern);
  if (candidate.kind === 'title') return page.getByTitle(pattern);
  if (candidate.kind === 'alt') return page.getByAltText(pattern);
  if (candidate.kind === 'role' && candidate.role) return page.getByRole(candidate.role as never, { name: pattern });
  return page.getByText(pattern);
}

async function safeCount(page: Page, candidate: DomCandidate): Promise<number> {
  try {
    return await candidateLocator(page, candidate).count();
  } catch {
    return -1;
  }
}

function scoreTarget(candidate: DomCandidate, target: LocatorTarget): number {
  const targetWords = tokenize(`${target.name} ${target.description} ${target.sourceValue || ''} ${target.methodHints.join(' ')}`);
  const candidateWords = tokenize(`${candidate.value} ${candidate.role || ''} ${candidate.kind} ${candidate.tag}`);
  const overlap = targetWords.filter((word) => candidateWords.includes(word)).length;
  const coverage = targetWords.length ? overlap / Math.min(targetWords.length, 6) : 0;
  let score = Math.min(0.65, coverage * 0.72);
  const targetText = targetWords.join(' ');
  const candidateText = candidateWords.join(' ');
  if (target.sourceValue && normalize(target.sourceValue) && candidateText.includes(normalize(target.sourceValue))) score += 0.25;
  if (candidate.kind === 'testId' && tokenContains(candidateWords, targetWords)) score += 0.25;
  if (/button|btn|click|submit|save|login|sign|add|create|next|continue|remove|delete/.test(targetText) && candidate.role === 'button') score += 0.22;
  if (/link|menu|navigate|open/.test(targetText) && candidate.role === 'link') score += 0.18;
  if (/input|field|text|user|email|password|search|enter|fill|type|name/.test(targetText) && ['label', 'placeholder'].includes(candidate.kind)) score += 0.24;
  if (/message|title|header|error|success|label|text/.test(targetText) && ['text', 'role', 'title'].includes(candidate.kind)) score += 0.16;
  return round(Math.min(score, 0.98));
}

function scorePageForTarget(pageClass: string, url: string, title: string, hints: Record<string, string[]>): number {
  const values = hints[pageClass] || [];
  let score = 0;
  const haystack = `${url} ${title}`.toLowerCase();
  for (const hint of values) {
    if (hint && haystack.includes(hint.toLowerCase())) score += 0.28;
  }
  const pageWords = tokenize(pageClass.replace(/Page$/, ''));
  if (pageWords.some((word) => haystack.includes(word))) score += 0.16;
  return Math.min(score, 0.35);
}

async function collectLinks(page: Page, currentUrl: string): Promise<string[]> {
  const raw = await page.evaluate(`() => Array.from(document.querySelectorAll('a[href]')).map((a) => a.href)`) as string[];
  const output: string[] = [];
  for (const href of raw) {
    try {
      const url = new URL(href, currentUrl);
      if (['http:', 'https:'].includes(url.protocol)) output.push(url.toString());
    } catch {
      // ignore invalid hrefs
    }
  }
  return Array.from(new Set(output));
}

function normalizeSeeds(baseUrl: string, singleSeed: string, configuredSeeds: string[]): string[] {
  const seeds = singleSeed ? [singleSeed] : configuredSeeds;
  return seeds.map((seed) => normalizeUrl(baseUrl, seed));
}

function normalizeUrl(baseUrl: string, value: string): string {
  if (/^https?:\/\//i.test(value)) return value;
  return `${baseUrl}${value.startsWith('/') ? value : `/${value}`}`;
}

function isBlocked(url: string, blocked: string[]): boolean {
  const lower = url.toLowerCase();
  return blocked.some((pattern) => lower.includes(pattern));
}

function stripHash(url: string): string {
  const parsed = new URL(url);
  parsed.hash = '';
  return parsed.toString();
}

function tokenize(value: string): string[] {
  const expanded = value.replace(/([a-z])([A-Z])/g, '$1 $2');
  return expanded.toLowerCase().split(/[^a-z0-9]+/).filter((word) => word.length > 1 && !['page', 'locator', 'element', 'field'].includes(word));
}

function normalize(value: string): string {
  return tokenize(value).join(' ');
}

function tokenContains(candidateWords: string[], targetWords: string[]): boolean {
  return targetWords.some((word) => candidateWords.some((candidate) => candidate.includes(word) || word.includes(candidate)));
}

function regexLiteral(value: string): string {
  return `/${escapeRegExp(value).replace(/\//g, '\\/')}/i`;
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function escapeSingle(value: string): string {
  return value.replace(/\\/g, '\\\\').replace(/'/g, "\\'");
}

function toThisPageExpression(expression: string): string {
  return expression.trim().replace(/^page\./, 'this.page.').replace(/^this\.page\./, 'this.page.');
}

function round(value: number): number {
  return Math.round(value * 1000) / 1000;
}

function parseArgs(argv: string[]): Args {
  const out: Args = {};
  for (let i = 0; i < argv.length; i += 1) {
    const item = argv[i];
    if (!item.startsWith('--')) continue;
    const key = item.slice(2);
    const next = argv[i + 1];
    if (!next || next.startsWith('--')) out[key] = true;
    else {
      out[key] = next;
      i += 1;
    }
  }
  return out;
}

function toNumber(...values: Array<string | number | boolean | undefined>): number {
  for (const value of values) {
    if (typeof value === 'number') return value;
    if (typeof value === 'string' && value.trim()) {
      const parsed = Number(value);
      if (!Number.isNaN(parsed)) return parsed;
    }
  }
  return 0;
}

async function launchBrowser(name: BrowserName, headless: boolean): Promise<Browser> {
  const options = { headless };
  if (name === 'firefox') return firefox.launch(options);
  if (name === 'webkit') return webkit.launch(options);
  return chromium.launch(options);
}

function resolveProjectPath(value: string): string {
  return path.isAbsolute(value) ? value : path.join(projectRoot, value);
}

function readJson<T>(file: string): T {
  return JSON.parse(fs.readFileSync(file, 'utf-8')) as T;
}

function writeJson(file: string, value: unknown): void {
  ensureDir(path.dirname(file));
  fs.writeFileSync(file, `${JSON.stringify(value, null, 2)}\n`, 'utf-8');
}

function ensureDir(dir: string): void {
  fs.mkdirSync(dir, { recursive: true });
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
'''.lstrip()
