from __future__ import annotations

from pathlib import Path

from ..utils.fs import ensure_dir


def write_integration_support(output_dir: str | Path) -> None:
    """Write Playwright-side DB/API helpers and fixtures.

    These helpers are intentionally generated for every project because source
    Java frameworks often hide JDBC/API calls in core/ui_base/support folders.
    Playwright tests can opt into these fixtures only when needed.
    """
    out = ensure_dir(output_dir)
    ensure_dir(out / "src" / "support" / "api")
    ensure_dir(out / "src" / "support" / "db")
    ensure_dir(out / "src" / "fixtures")
    ensure_dir(out / "tools")
    ensure_dir(out / "tests" / "examples")
    ensure_dir(out / "docs")

    (out / "src" / "support" / "env.ts").write_text(env_ts(), encoding="utf-8")
    (out / "src" / "support" / "api" / "apiClient.ts").write_text(api_client_ts(), encoding="utf-8")
    (out / "src" / "support" / "db" / "dbClient.ts").write_text(db_client_ts(), encoding="utf-8")
    (out / "src" / "fixtures" / "testFixtures.ts").write_text(test_fixtures_ts(), encoding="utf-8")
    (out / "tools" / "db-api-doctor.ts").write_text(db_api_doctor_ts(), encoding="utf-8")
    (out / "tests" / "examples" / "dbApiCapability.example.spec.ts").write_text(db_api_example_spec_ts(), encoding="utf-8")
    (out / "docs" / "DB_API_CAPABILITIES.md").write_text(db_api_docs_md(), encoding="utf-8")


def env_ts() -> str:
    return r'''
import dotenv from 'dotenv';

dotenv.config();

export function optionalEnv(name: string, fallback = ''): string {
  const value = process.env[name];
  return value === undefined || value === '' ? fallback : value;
}

export function requiredEnv(name: string): string {
  const value = optionalEnv(name);
  if (!value) throw new Error(`Required environment variable is missing: ${name}`);
  return value;
}

export function envBool(name: string, fallback = false): boolean {
  const value = optionalEnv(name).trim().toLowerCase();
  if (!value) return fallback;
  return ['1', 'true', 'yes', 'y', 'on'].includes(value);
}

export function envInt(name: string, fallback: number): number {
  const value = Number(optionalEnv(name));
  return Number.isFinite(value) ? value : fallback;
}

export function csvEnv(name: string): string[] {
  return optionalEnv(name)
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean);
}
'''.lstrip()


def api_client_ts() -> str:
    return r'''
import type { APIRequestContext, APIResponse } from '@playwright/test';
import { expect } from '@playwright/test';
import { optionalEnv } from '../env';

export type ApiHeaders = Record<string, string>;
export type ApiQuery = Record<string, string | number | boolean | null | undefined>;

export type ApiRequestOptions = {
  headers?: ApiHeaders;
  query?: ApiQuery;
  data?: unknown;
  form?: Record<string, string | number | boolean>;
  timeout?: number;
  failOnStatusCode?: boolean;
};

export class ApiClient {
  constructor(
    private readonly request: APIRequestContext,
    private readonly baseUrl: string = optionalEnv('API_BASE_URL', optionalEnv('BASE_URL')),
    private readonly defaultHeaders: ApiHeaders = defaultApiHeaders(),
  ) {}

  async get(pathOrUrl: string, options: ApiRequestOptions = {}): Promise<APIResponse> {
    return this.fetch('GET', pathOrUrl, options);
  }

  async post(pathOrUrl: string, options: ApiRequestOptions = {}): Promise<APIResponse> {
    return this.fetch('POST', pathOrUrl, options);
  }

  async put(pathOrUrl: string, options: ApiRequestOptions = {}): Promise<APIResponse> {
    return this.fetch('PUT', pathOrUrl, options);
  }

  async patch(pathOrUrl: string, options: ApiRequestOptions = {}): Promise<APIResponse> {
    return this.fetch('PATCH', pathOrUrl, options);
  }

  async delete(pathOrUrl: string, options: ApiRequestOptions = {}): Promise<APIResponse> {
    return this.fetch('DELETE', pathOrUrl, options);
  }

  async fetch(method: string, pathOrUrl: string, options: ApiRequestOptions = {}): Promise<APIResponse> {
    const url = this.resolveUrl(pathOrUrl, options.query);
    const headers = { ...this.defaultHeaders, ...(options.headers ?? {}) };
    return this.request.fetch(url, {
      method,
      headers,
      data: options.data,
      form: options.form,
      timeout: options.timeout,
      failOnStatusCode: options.failOnStatusCode ?? false,
    });
  }

  async json<T = unknown>(response: APIResponse): Promise<T> {
    const text = await response.text();
    if (!text) return undefined as T;
    return JSON.parse(text) as T;
  }

  async expectOk(response: APIResponse): Promise<void> {
    expect(response.status(), `API response status for ${response.url()}`).toBeGreaterThanOrEqual(200);
    expect(response.status(), `API response status for ${response.url()}`).toBeLessThan(300);
  }

  async health(pathOrUrl = optionalEnv('API_HEALTH_PATH', '/health')): Promise<APIResponse> {
    const response = await this.get(pathOrUrl);
    await this.expectOk(response);
    return response;
  }

  private resolveUrl(pathOrUrl: string, query: ApiQuery = {}): string {
    const raw = pathOrUrl.trim();
    const absolute = /^https?:\/\//i.test(raw);
    const base = this.baseUrl.replace(/\/$/, '');
    const path = absolute ? raw : `${base}${raw.startsWith('/') ? raw : `/${raw}`}`;
    const url = new URL(path);
    for (const [key, value] of Object.entries(query)) {
      if (value !== undefined && value !== null) url.searchParams.set(key, String(value));
    }
    return url.toString();
  }
}

function defaultApiHeaders(): ApiHeaders {
  const headers: ApiHeaders = {};
  const token = optionalEnv('API_BEARER_TOKEN');
  if (token) headers.Authorization = `Bearer ${token}`;
  const correlationId = optionalEnv('API_CORRELATION_ID');
  if (correlationId) headers['X-Correlation-Id'] = correlationId;
  return headers;
}
'''.lstrip()


def db_client_ts() -> str:
    return r'''
import { Pool as PgPool, type PoolClient, type QueryResultRow } from 'pg';
import mysql, { type Pool as MySqlPool, type PoolConnection as MySqlConnection } from 'mysql2/promise';
import { envBool, envInt, optionalEnv } from '../env';

export type DbVendor = 'postgres' | 'mysql' | 'disabled';
export type DbParams = readonly unknown[];
export type DbRow = Record<string, unknown>;
export type DbExecutionResult<T extends DbRow = DbRow> = {
  rows: T[];
  rowCount: number;
  raw: unknown;
};

export type DbTransaction = {
  query<T extends DbRow = DbRow>(sql: string, params?: DbParams): Promise<T[]>;
  execute<T extends DbRow = DbRow>(sql: string, params?: DbParams): Promise<DbExecutionResult<T>>;
};

export class DbClient {
  private pgPool?: PgPool;
  private mysqlPool?: MySqlPool;

  constructor(private readonly vendor: DbVendor = resolveDbVendor()) {}

  isEnabled(): boolean {
    return this.vendor !== 'disabled';
  }

  async connectIfEnabled(): Promise<void> {
    if (!this.isEnabled()) return;
    if (this.vendor === 'postgres') {
      this.ensurePgPool();
      return;
    }
    if (this.vendor === 'mysql') {
      this.ensureMySqlPool();
    }
  }

  async query<T extends DbRow = DbRow>(sql: string, params: DbParams = []): Promise<T[]> {
    const result = await this.execute<T>(sql, params);
    return result.rows;
  }

  async execute<T extends DbRow = DbRow>(sql: string, params: DbParams = []): Promise<DbExecutionResult<T>> {
    this.assertEnabled();
    if (this.vendor === 'postgres') {
      const result = await this.ensurePgPool().query<T & QueryResultRow>(sql, [...params]);
      return { rows: result.rows as T[], rowCount: result.rowCount ?? result.rows.length, raw: result };
    }
    const [raw] = await this.ensureMySqlPool().execute(sql, [...params] as any);
    const rows = Array.isArray(raw) ? (raw as T[]) : [];
    const rowCount = Array.isArray(raw) ? raw.length : Number((raw as { affectedRows?: number }).affectedRows ?? 0);
    return { rows, rowCount, raw };
  }

  async scalar<T = unknown>(sql: string, params: DbParams = []): Promise<T | undefined> {
    const rows = await this.query(sql, params);
    const first = rows[0];
    if (!first) return undefined;
    const [value] = Object.values(first);
    return value as T;
  }

  async ping(): Promise<void> {
    if (!this.isEnabled()) return;
    if (this.vendor === 'postgres') {
      await this.scalar('SELECT 1 AS ok');
      return;
    }
    await this.scalar('SELECT 1 AS ok');
  }

  async transaction<T>(work: (tx: DbTransaction) => Promise<T>): Promise<T> {
    this.assertEnabled();
    if (this.vendor === 'postgres') return this.pgTransaction(work);
    return this.mysqlTransaction(work);
  }

  async close(): Promise<void> {
    const pg = this.pgPool;
    const my = this.mysqlPool;
    this.pgPool = undefined;
    this.mysqlPool = undefined;
    if (pg) await pg.end();
    if (my) await my.end();
  }

  private async pgTransaction<T>(work: (tx: DbTransaction) => Promise<T>): Promise<T> {
    const client = await this.ensurePgPool().connect();
    try {
      await client.query('BEGIN');
      const tx = this.pgTxAdapter(client);
      const result = await work(tx);
      await client.query('COMMIT');
      return result;
    } catch (error) {
      await client.query('ROLLBACK');
      throw error;
    } finally {
      client.release();
    }
  }

  private async mysqlTransaction<T>(work: (tx: DbTransaction) => Promise<T>): Promise<T> {
    const connection = await this.ensureMySqlPool().getConnection();
    try {
      await connection.beginTransaction();
      const tx = this.mysqlTxAdapter(connection);
      const result = await work(tx);
      await connection.commit();
      return result;
    } catch (error) {
      await connection.rollback();
      throw error;
    } finally {
      connection.release();
    }
  }

  private pgTxAdapter(client: PoolClient): DbTransaction {
    return {
      query: async <T extends DbRow = DbRow>(sql: string, params: DbParams = []) => {
        const result = await client.query<T & QueryResultRow>(sql, [...params]);
        return result.rows as T[];
      },
      execute: async <T extends DbRow = DbRow>(sql: string, params: DbParams = []) => {
        const result = await client.query<T & QueryResultRow>(sql, [...params]);
        return { rows: result.rows as T[], rowCount: result.rowCount ?? result.rows.length, raw: result };
      },
    };
  }

  private mysqlTxAdapter(connection: MySqlConnection): DbTransaction {
    return {
      query: async <T extends DbRow = DbRow>(sql: string, params: DbParams = []) => {
        const [raw] = await connection.execute(sql, [...params] as any);
        return Array.isArray(raw) ? (raw as T[]) : [];
      },
      execute: async <T extends DbRow = DbRow>(sql: string, params: DbParams = []) => {
        const [raw] = await connection.execute(sql, [...params] as any);
        const rows = Array.isArray(raw) ? (raw as T[]) : [];
        const rowCount = Array.isArray(raw) ? raw.length : Number((raw as { affectedRows?: number }).affectedRows ?? 0);
        return { rows, rowCount, raw };
      },
    };
  }

  private ensurePgPool(): PgPool {
    if (!this.pgPool) {
      const connectionString = optionalEnv('DB_CONNECTION_STRING');
      this.pgPool = new PgPool(connectionString ? {
        connectionString,
        max: envInt('DB_POOL_MAX', 5),
        ssl: envBool('DB_SSL', false) ? { rejectUnauthorized: envBool('DB_SSL_REJECT_UNAUTHORIZED', true) } : undefined,
      } : {
        host: optionalEnv('DB_HOST', 'localhost'),
        port: envInt('DB_PORT', 5432),
        database: optionalEnv('DB_NAME'),
        user: optionalEnv('DB_USER'),
        password: optionalEnv('DB_PASSWORD'),
        max: envInt('DB_POOL_MAX', 5),
        ssl: envBool('DB_SSL', false) ? { rejectUnauthorized: envBool('DB_SSL_REJECT_UNAUTHORIZED', true) } : undefined,
      });
    }
    return this.pgPool;
  }

  private ensureMySqlPool(): MySqlPool {
    if (!this.mysqlPool) {
      this.mysqlPool = mysql.createPool({
        uri: optionalEnv('DB_CONNECTION_STRING') || undefined,
        host: optionalEnv('DB_HOST', 'localhost'),
        port: envInt('DB_PORT', 3306),
        database: optionalEnv('DB_NAME'),
        user: optionalEnv('DB_USER'),
        password: optionalEnv('DB_PASSWORD'),
        waitForConnections: true,
        connectionLimit: envInt('DB_POOL_MAX', 5),
        ssl: envBool('DB_SSL', false) ? {} : undefined,
      });
    }
    return this.mysqlPool;
  }

  private assertEnabled(): void {
    if (!this.isEnabled()) {
      throw new Error('DB client is disabled. Set DB_ENABLED=true and DB_VENDOR=postgres or mysql in .env.');
    }
  }
}

function resolveDbVendor(): DbVendor {
  if (!envBool('DB_ENABLED', false)) return 'disabled';
  const configured = optionalEnv('DB_VENDOR', '').trim().toLowerCase();
  if (configured === 'postgres' || configured === 'postgresql') return 'postgres';
  if (configured === 'mysql' || configured === 'mariadb') return 'mysql';
  const connection = optionalEnv('DB_CONNECTION_STRING').toLowerCase();
  if (connection.startsWith('postgres://') || connection.startsWith('postgresql://')) return 'postgres';
  if (connection.startsWith('mysql://') || connection.startsWith('mariadb://')) return 'mysql';
  throw new Error('Unsupported DB_VENDOR. Supported values: postgres, mysql. Disable with DB_ENABLED=false.');
}
'''.lstrip()


def test_fixtures_ts() -> str:
    return r'''
import { test as base, expect } from '@playwright/test';
import { ApiClient } from '../support/api/apiClient';
import { DbClient } from '../support/db/dbClient';
import { getBaseUrl, getTestData, type TestData } from './testData';

export type AppFixtures = {
  api: ApiClient;
  db: DbClient;
  data: TestData;
  baseUrl: string;
};

export const test = base.extend<AppFixtures>({
  api: async ({ request }, use) => {
    await use(new ApiClient(request));
  },

  db: async ({}, use) => {
    const db = new DbClient();
    try {
      await db.connectIfEnabled();
      await use(db);
    } finally {
      await db.close();
    }
  },

  data: async ({}, use) => {
    await use(getTestData<TestData>());
  },

  baseUrl: async ({}, use) => {
    await use(getBaseUrl());
  },
});

export { expect };
'''.lstrip()


def db_api_doctor_ts() -> str:
    return r'''
import { request as playwrightRequest } from '@playwright/test';
import dotenv from 'dotenv';
import { ApiClient } from '../src/support/api/apiClient';
import { DbClient } from '../src/support/db/dbClient';
import { envBool, optionalEnv } from '../src/support/env';

dotenv.config();

async function main(): Promise<void> {
  const results: string[] = [];

  if (envBool('API_ENABLED', false)) {
    const context = await playwrightRequest.newContext({ baseURL: optionalEnv('API_BASE_URL', optionalEnv('BASE_URL')) });
    const api = new ApiClient(context);
    try {
      const response = await api.health(optionalEnv('API_HEALTH_PATH', '/health'));
      results.push(`API health passed: ${response.status()} ${response.url()}`);
    } finally {
      await context.dispose();
    }
  } else {
    results.push('API health skipped: API_ENABLED=false');
  }

  const db = new DbClient();
  try {
    if (db.isEnabled()) {
      await db.ping();
      results.push('DB ping passed.');
    } else {
      results.push('DB ping skipped: DB_ENABLED=false');
    }
  } finally {
    await db.close();
  }

  for (const result of results) console.log(result);
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
'''.lstrip()


def db_api_example_spec_ts() -> str:
    return r'''
import { test, expect } from '../../src/fixtures/testFixtures';

test.describe('DB/API capability examples', () => {
  test.skip('API client can verify a configured health endpoint', async ({ api }) => {
    const response = await api.health();
    await api.expectOk(response);
  });

  test.skip('DB client can query a configured database', async ({ db }) => {
    const value = await db.scalar<number>('SELECT 1 AS ok');
    expect(Number(value)).toBe(1);
  });
});
'''.lstrip()


def db_api_docs_md() -> str:
    return r'''# DB and API capabilities

The generated framework includes optional DB and API helpers because many enterprise Selenium projects keep JDBC and service calls in `core`, `ui_base`, `utils`, or adjacent support folders.

## API helper

Use the built-in Playwright request fixture through `ApiClient`:

```ts
import { test, expect } from '../src/fixtures/testFixtures';

test('verify API state', async ({ api }) => {
  const response = await api.get('/api/orders/123');
  await api.expectOk(response);
  const body = await api.json<{ status: string }>(response);
  expect(body.status).toBe('READY');
});
```

## DB helper

Supported DB vendors out of the box:

- PostgreSQL through `pg`
- MySQL/MariaDB through `mysql2/promise`

```ts
import { test, expect } from '../src/fixtures/testFixtures';

test('verify database state', async ({ db }) => {
  const status = await db.scalar<string>('select status from orders where id = $1', ['123']);
  expect(status).toBe('READY');
});
```

For MySQL use `?` parameters instead of PostgreSQL `$1` parameters:

```ts
await db.scalar<string>('select status from orders where id = ?', ['123']);
```

## Environment variables

Keep secrets in `.env` or your CI secret store. Do not commit real credentials.

```env
API_ENABLED=true
API_BASE_URL=https://your-app/api
API_HEALTH_PATH=/health
API_BEARER_TOKEN=

DB_ENABLED=true
DB_VENDOR=postgres
DB_CONNECTION_STRING=
DB_HOST=localhost
DB_PORT=5432
DB_NAME=appdb
DB_USER=app_user
DB_PASSWORD=
DB_SSL=false
```

Run connectivity checks:

```bash
npm run doctor:integration
```
'''
