/**
 * Minimal fetch mock for API tests:
 *
 *   const api = mockApi({
 *     'GET /api/projects': [makeProject()],
 *     'PATCH /api/pipes/:id': ({ params, body }) => ({ ...pipe, ...body }),
 *     'DELETE /api/pipes/:id': { status: 204 },
 *     'GET /api/meta': { status: 500, body: { detail: 'boom' } },
 *   });
 *   ...
 *   expect(api.calls).toContainEqual(expect.objectContaining({ method: 'PATCH' }));
 *
 * A handler value is either the JSON body to return (200), a `{ status, body, headers }`
 * reply, or a function returning either (may be async). Unmatched requests return 404.
 */
import { vi } from 'vitest';

export interface MockReply {
  status: number;
  body?: unknown;
  headers?: Record<string, string>;
}

export interface MockRequest {
  method: string;
  path: string;
  url: URL;
  params: Record<string, string>;
  query: URLSearchParams;
  body: unknown;
}

/** A JSON body (200) or a full reply. */
type HandlerValue = MockReply | object | string | number | boolean | null;
type HandlerFn = (req: MockRequest) => HandlerValue | undefined | Promise<HandlerValue | undefined>;
type Handler = HandlerValue | HandlerFn;

const isReply = (value: unknown): value is MockReply =>
  typeof value === 'object' &&
  value !== null &&
  'status' in value &&
  typeof (value as MockReply).status === 'number' &&
  Object.keys(value).every((k) => ['status', 'body', 'headers'].includes(k));

function compile(pattern: string): { method: string; regex: RegExp; keys: string[] } {
  const [method = 'GET', path = '/'] = pattern.trim().split(/\s+/, 2);
  const keys: string[] = [];
  const source = path
    .split('/')
    .map((part) => {
      if (part.startsWith(':')) {
        keys.push(part.slice(1));
        return '([^/]+)';
      }
      return part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    })
    .join('/');
  return { method: method.toUpperCase(), regex: new RegExp(`^${source}$`), keys };
}

export function mockApi(handlers: Record<string, Handler>) {
  const routes = Object.entries(handlers).map(([pattern, handler]) => ({
    ...compile(pattern),
    handler,
  }));
  const calls: MockRequest[] = [];

  const fetchMock = vi.fn(
    async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = new URL(
        typeof input === 'string' ? input : input instanceof URL ? input.href : input.url,
        'http://localhost',
      );
      const method = (init?.method ?? 'GET').toUpperCase();
      const rawBody = init?.body;
      let body: unknown = undefined;
      if (typeof rawBody === 'string') {
        try {
          body = JSON.parse(rawBody);
        } catch {
          body = rawBody;
        }
      }

      for (const route of routes) {
        if (route.method !== method) continue;
        const match = route.regex.exec(url.pathname);
        if (!match) continue;
        const params = Object.fromEntries(
          route.keys.map((k, i) => [k, decodeURIComponent(match[i + 1] ?? '')]),
        );
        const req: MockRequest = {
          method,
          path: url.pathname,
          url,
          params,
          query: url.searchParams,
          body,
        };
        calls.push(req);
        const value: unknown =
          typeof route.handler === 'function'
            ? await (route.handler as HandlerFn)(req)
            : route.handler;
        const reply: MockReply = isReply(value) ? value : { status: 200, body: value };
        const text =
          reply.status === 204 || reply.body === undefined ? null : JSON.stringify(reply.body);
        return new Response(text, {
          status: reply.status,
          headers: { 'content-type': 'application/json', ...reply.headers },
        });
      }
      calls.push({ method, path: url.pathname, url, params: {}, query: url.searchParams, body });
      return new Response(JSON.stringify({ detail: `No mock for ${method} ${url.pathname}` }), {
        status: 404,
        headers: { 'content-type': 'application/json' },
      });
    },
  );

  vi.stubGlobal('fetch', fetchMock);
  return { fetch: fetchMock, calls };
}
