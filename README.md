# Selenium Java POM → Functional Testcases → Playwright TypeScript Migrator

This repo is an LLM/RAG-assisted migration system for converting an existing Selenium Java/TestNG Page Object Model project into a clean Playwright TypeScript framework.

The migration is intentionally **not** direct Java-to-TypeScript translation.

```text
Selenium Java project
  → ingest/index all Java, YAML, DB/API, page, and test evidence
  → generate natural-language functional testcases in test-step Markdown
  → generate deterministic Playwright TypeScript framework
  → self-heal page/spec coupling
  → compile/typecheck/list Playwright tests
  → bootstrap SSO session
  → crawl/inspect AUT to improve Playwright-native locators
  → optionally repair scripts with DeepSeek/OpenAI/Claude/Qwen
```

Generated TypeScript keeps the Selenium flavor out. Java/Selenium code is used only as evidence for the functional testcase middle layer and the final Playwright architecture.

---

## 0. What this build guarantees

- `tests/*.java` files are scanned, not only `tests/<folder>/**/*.java`.
- Root-level Java test files are scanned.
- One Java test source file becomes one Playwright spec file.
- Multiple Java `@Test` methods in one Java file become multiple `test()` blocks in the same spec.
- Page methods are generated as async Playwright methods:

```ts
async methodName(input?: unknown): Promise<void> {
  // Playwright-native reusable page action
}
```

- Page-method self-healing runs before strict validation and before `npm run check:all` structure validation.
- Missing grouped spec files are also self-healed from `source-map/migration-contract.json`, so validation creates `tests/<module>/<JavaTestFile>.spec.ts` when a stale/partial generation left it absent.
- Locators are stored directly in `src/pages/*.ts`, not in a `pageObjects` folder.
- TestNG `dataProvider` evidence maps to `src/fixtures/dataProvider.ts` and generated YAML/JSON data files.
- DB/API capabilities are generated as TypeScript fixtures and helpers.

---

## 1. Install the migrator

From this repo root:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
```

Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .
```

Create `.env`:

```bash
cp .env.example .env
```

Recommended `.env`:

```env
DEEPSEEK_API_KEY=your_deepseek_key
DEEPSEEK_MODEL=deepseek-v4-pro
OPENAI_API_KEY=your_openai_key
OPENAI_EMBEDDING_MODEL=text-embedding-3-small
EMBEDDING_MAX_INPUT_TOKENS=7000
EMBEDDING_CHUNK_OVERLAP_TOKENS=200
EMBEDDING_BATCH_SIZE=32
NL_MAX_WORKERS=6
NL_CACHE_ENABLED=true
```

For local smoke testing without API calls, use `--offline --fast-deterministic`.

---

## 2. Place the existing Selenium Java project

Recommended:

```text
input/
  selenium-java-project/
    src/
      pages/
      core/
      ui_base/
      api/
      db/
    tests/
      LoginPageTest.java              # direct tests/*.java supported
      login/LoginJourneyTest.java     # nested tests/<module>/**/*.java supported
    config/
      testdata.yaml
```

The scanner supports complex layouts, including direct files under `tests/`, nested test folders, root-level Java files, `src/pages`, `src/core`, `src/ui_base`, support files, API helpers, DB/JDBC helpers, YAML/YML test data, and Page Object classes.

---

## 3. Start clean when changing builds or project structure

This avoids stale contract/spec/page-file mismatch.

Linux/macOS:

```bash
rm -rf workspace/my_migration generated-playwright
```

Windows PowerShell:

```powershell
Remove-Item -Recurse -Force workspace/my_migration, generated-playwright -ErrorAction SilentlyContinue
```

---

## 4. Phase 1 — ingest/index the existing Java project

```bash
python -m nl_playwright_rag ingest \
  --selenium-dir input/selenium-java-project \
  --workspace workspace/my_migration
```

Generated workspace files:

```text
workspace/my_migration/
  chunks.jsonl
  vector_store.json
  manifest.json
  project-structure-report.json
  migration-contract.json
  migration-contract.md
```

Check detected files:

```bash
python -m nl_playwright_rag list-java-files \
  --workspace workspace/my_migration
```

Check detected modules:

```bash
python -m nl_playwright_rag list-modules \
  --workspace workspace/my_migration
```

To confirm direct files under `tests/*.java`, open:

```text
workspace/my_migration/project-structure-report.json
```

Look for:

```text
directTestsFolderFiles
rootLevelTestFiles
```

---

## 5. Phase 2 — generate functional testcases from Java evidence

### 5.1 Generate functional testcases for the complete project

```bash
python -m nl_playwright_rag generate-functional-testcases \
  --workspace workspace/my_migration \
  --workers 6 \
  --fast-deterministic
```

Output:

```text
workspace/my_migration/functional_testcases/<module>/<JavaClass>_<testMethod>.md
workspace/my_migration/nl_flows/<module>/<JavaClass>_<testMethod>.json
```

### 5.2 Generate functional testcases for one module

```bash
python -m nl_playwright_rag generate-functional-testcases \
  --workspace workspace/my_migration \
  --module login-journey \
  --workers 6 \
  --fast-deterministic
```

### 5.3 Generate functional testcases for one Java file

Works for `tests/LoginPageTest.java`, `tests/login/LoginPageTest.java`, and root-level files.

```bash
python -m nl_playwright_rag generate-functional-testcases \
  --workspace workspace/my_migration \
  --java-file tests/LoginPageTest.java \
  --workers 6 \
  --fast-deterministic
```

### 5.4 Regenerate changed testcases

```bash
python -m nl_playwright_rag generate-functional-testcases \
  --workspace workspace/my_migration \
  --workers 6 \
  --fast-deterministic \
  --force
```

---

## 6. Phase 3 — generate final Playwright framework

After functional testcases are generated:

```bash
python -m nl_playwright_rag generate-framework \
  --workspace workspace/my_migration \
  --output-dir generated-playwright \
  --workers 6 \
  --fast-deterministic
```

Generated framework:

```text
generated-playwright/
  package.json
  tsconfig.json
  playwright.config.ts
  .env.example
  src/
    pages/*.ts
    fixtures/testData.ts
    fixtures/dataProvider.ts
    fixtures/testFixtures.ts
    support/semanticActions.ts
    support/api/apiClient.ts
    support/db/dbClient.ts
  tests/<module>/<JavaTestFile>.spec.ts
  functional_testcases/<module>/*.md
  test-data/testData.yaml
  test-data/testData.json
  locator-catalog/
  tools/
  source-map/
```

This command performs deterministic generation and page-method self-healing before validation.

### Module-only framework

```bash
python -m nl_playwright_rag generate-framework \
  --workspace workspace/my_migration \
  --output-dir generated-playwright-login \
  --module login-journey \
  --fast-deterministic
```

### Java-file-only framework

```bash
python -m nl_playwright_rag generate-framework \
  --workspace workspace/my_migration \
  --output-dir generated-playwright-login-file \
  --java-file tests/LoginPageTest.java \
  --fast-deterministic
```

---

## 7. Phase 4 — strict validation and self-healing

Run strict validation:

```bash
python -m nl_playwright_rag validate-strict \
  --workspace workspace/my_migration \
  --output-dir generated-playwright
```

This command now repairs missing page methods and missing grouped spec files before validating.

Manual page-method materialization:

```bash
python -m nl_playwright_rag materialize-page-methods \
  --workspace workspace/my_migration \
  --output-dir generated-playwright
```

Reports:

```text
generated-playwright/source-map/self-heal-page-methods-report.json
generated-playwright/source-map/self-heal-spec-files-report.json
generated-playwright/source-map/page-method-coupling-report.json
generated-playwright/source-map/spec-call-coupling-report.json
generated-playwright/source-map/strict-playwright-validation-report.json
```

---

## 8. Phase 5 — compile and validate the Playwright project

```bash
cd generated-playwright
npm install
npx playwright install chromium
npm run check:all
```

`npm run check:all` executes:

```text
npm run check:fixtures   # structure validation + page-method self-heal
npm run typecheck        # TypeScript strict compile
npm run check:playwright # Playwright test discovery
```

Python wrapper:

```bash
python -m nl_playwright_rag validate-generated-playwright \
  --output-dir generated-playwright \
  --install
```

---

## 9. Phase 6 — configure AUT, YAML/JSON data, DB, and API

Inside `generated-playwright`:

```bash
cp .env.example .env
```

Update:

```env
BASE_URL=https://your-secure-aut-url
TEST_ID_ATTRIBUTE=data-testid
AUTH_STORAGE_STATE=auth/storage-state.json

API_ENABLED=false
API_BASE_URL=https://your-api-base-url
API_HEALTH_PATH=/health
API_BEARER_TOKEN=

DB_ENABLED=false
DB_VENDOR=postgres
DB_CONNECTION_STRING=
DB_HOST=localhost
DB_PORT=5432
DB_NAME=appdb
DB_USER=app_user
DB_PASSWORD=
```

Generated test data:

```text
generated-playwright/test-data/testData.yaml
generated-playwright/test-data/testData.json
```

TestNG `dataProvider` evidence is accessed through:

```text
generated-playwright/src/fixtures/dataProvider.ts
```

Generated tests use:

```ts
const rows = getDataProviderRows('providerName');
for (const [dataIndex, data] of rows.entries()) {
  test(`${dataIndex + 1} - scenario`, async ({ page }) => {
    // page actions
  });
}
```

---

## 10. Phase 7 — SSO authentication bootstrap

The framework does not bypass SSO and does not store credentials. You authenticate manually once, then the crawler reuses the approved browser session.

```bash
cd generated-playwright
npm run auth:bootstrap -- --url https://your-secure-aut-url
```

Steps:

```text
1. A headed browser opens.
2. Complete SSO/MFA manually.
3. Navigate until the real AUT home page is visible.
4. Press ENTER in the terminal.
5. auth/storage-state.json is saved.
```

Never commit:

```text
.env
auth/storage-state.json
```

---

## 11. Phase 8 — authenticated crawler for locator enhancement

After SSO bootstrap:

```bash
npm run crawl:auth -- --base-url https://your-secure-aut-url
```

Or use `.env`:

```bash
npm run crawl:auth
```

Crawler behavior:

```text
uses auth/storage-state.json
stays same-origin by default
avoids logout/delete/destructive URLs
collects Playwright-native locator candidates
updates locator-catalog/locator-catalog.json
writes locator-catalog/crawl-report.json
```

Apply locators into page files:

```bash
npm run inspector:apply
npm run typecheck
```

Validate captured locators against the AUT:

```bash
npm run inspector:validate -- --base-url https://your-secure-aut-url
```

---

## 12. Phase 9 — manual Playwright Inspector/codegen refinement

Use this when the crawler cannot confidently identify locators.

```bash
npm run inspector:locators -- --page LoginPage --url /login
```

Then:

```bash
npm run inspector:apply
npm run inspector:validate -- --base-url https://your-secure-aut-url
npm run check:all
```

Locator location:

```text
src/pages/LoginPage.ts
src/pages/DashboardPage.ts
```

No `pageObjects` folder is generated.

---

## 13. Phase 10 — AI repair like Copilot/Codex

Use this after normal strict validation and TypeScript checks.

```bash
python -m nl_playwright_rag repair-scripts \
  --workspace workspace/my_migration \
  --output-dir generated-playwright \
  --provider deepseek \
  --max-files 1
```

Supported providers:

```text
deepseek
openai
claude
qwen
custom OpenAI-compatible gateway
```

Dry-run diagnostics:

```bash
python -m nl_playwright_rag repair-scripts \
  --workspace workspace/my_migration \
  --output-dir generated-playwright \
  --provider deepseek \
  --dry-run
```

Report:

```text
generated-playwright/source-map/script-repair-report.json
```

### Repair command for very large projects

`repair-scripts` is intentionally file/slice based. It should not send the whole generated framework or the full migration contract to the LLM. For large projects, run one spec at a time:

```bash
python -m nl_playwright_rag repair-scripts \
  --workspace workspace/my_migration \
  --output-dir generated-playwright \
  --provider deepseek \
  --spec tests/customer/CustomerLoginTest.spec.ts \
  --max-files 1
```

If your provider still reports context-length errors, reduce the repair budget in `.env`:

```env
REPAIR_MAX_PROMPT_CHARS=60000
REPAIR_MAX_FILE_CHARS=12000
REPAIR_MAX_REPORT_CHARS=4000
REPAIR_MAX_COMPLETION_TOKENS=4096
```

The repair prompt contains only:

```text
selected failing spec/page file
page classes used by that spec
fixtures/test-data helpers
small diagnostic output
compact migration-contract summary for that spec/module
```

It does not embed the full generated repository.

---

## 14. One-shot commands

Complete project:

```bash
python -m nl_playwright_rag run-all \
  --selenium-dir input/selenium-java-project \
  --workspace workspace/my_migration \
  --output-dir generated-playwright \
  --workers 6 \
  --fast-deterministic
```

Single module:

```bash
python -m nl_playwright_rag run-module \
  --selenium-dir input/selenium-java-project \
  --workspace workspace/login_migration \
  --output-dir generated-playwright-login \
  --module login-journey \
  --workers 6 \
  --fast-deterministic
```

Single Java file:

```bash
python -m nl_playwright_rag run-file \
  --selenium-dir input/selenium-java-project \
  --workspace workspace/login_file_migration \
  --output-dir generated-playwright-login-file \
  --java-file tests/LoginPageTest.java \
  --workers 6 \
  --fast-deterministic
```

---

## 15. Troubleshooting checklist

### Direct `tests/*.java` files are not appearing

Run a clean ingest:

```bash
rm -rf workspace/my_migration
python -m nl_playwright_rag ingest \
  --selenium-dir input/selenium-java-project \
  --workspace workspace/my_migration
python -m nl_playwright_rag list-java-files \
  --workspace workspace/my_migration
```

Open:

```text
workspace/my_migration/project-structure-report.json
```

Check `directTestsFolderFiles`.

### Missing async page method

Run:

```bash
python -m nl_playwright_rag materialize-page-methods \
  --workspace workspace/my_migration \
  --output-dir generated-playwright
python -m nl_playwright_rag validate-strict \
  --workspace workspace/my_migration \
  --output-dir generated-playwright
```

Then:

```bash
cd generated-playwright
npm run check:all
```

### Crawler opens wrong URL

Update `.env` inside `generated-playwright`, not the migrator root:

```env
BASE_URL=https://your-secure-aut-url
AUTH_STORAGE_STATE=auth/storage-state.json
```

Then run:

```bash
npm run auth:bootstrap -- --url https://your-secure-aut-url
npm run crawl:auth -- --base-url https://your-secure-aut-url
```

### Locator catalog has no entries for a page

Run manual inspector for that page:

```bash
npm run inspector:locators -- --page PageName --url /actual/page/path
npm run inspector:apply
npm run check:all
```

---

## 16. Bundled smoke test

```bash
python -m nl_playwright_rag run-all \
  --selenium-dir samples/complex-selenium-layout \
  --workspace workspace/sample_complex \
  --output-dir generated-playwright-sample \
  --offline \
  --workers 4 \
  --fast-deterministic

cd generated-playwright-sample
npm install
npm run check:all
```
