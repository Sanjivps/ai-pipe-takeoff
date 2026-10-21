/**
 * Test helpers for the project screens: a mock backend for one project (built on
 * `mockApi`) and a fake XMLHttpRequest for uploads (`uploadDocument` uses XHR for progress).
 * Imported only by tests.
 */
import { vi } from 'vitest';

import type {
  DocumentOut,
  JobOut,
  ProjectOut,
  ProjectSettings,
  SheetOut,
  Takeoff,
} from '@/api/types';
import { makeHealth, makeMeta, makeProject, makeSettings, makeTakeoff } from '@/test/fixtures';
import { mockApi } from '@/test/mockApi';

export const PROJECT_ID = 'p1';

export interface ProjectServerState {
  project: ProjectOut;
  documents: DocumentOut[];
  sheets: SheetOut[];
  jobs: JobOut[];
  settings: ProjectSettings;
  takeoff: Takeoff;
  llmAvailable: boolean;
}

type Handlers = Parameters<typeof mockApi>[0];

/**
 * Mock API for project `p1`. State is mutable: tests change `state.*` to simulate the
 * backend moving on (e.g. a job finishing). `extra` handlers add routes or replace defaults.
 */
export function mockProjectServer(initial: Partial<ProjectServerState> = {}, extra: Handlers = {}) {
  const state: ProjectServerState = {
    project: makeProject({ id: PROJECT_ID, name: 'Riverside MOB', client: 'Hartwell' }),
    documents: [],
    sheets: [],
    jobs: [],
    settings: makeSettings(),
    takeoff: makeTakeoff({ project_id: PROJECT_ID }),
    llmAvailable: false,
    ...initial,
  };
  const api = mockApi({
    'GET /api/health': () => makeHealth({ llm_available: state.llmAvailable }),
    'GET /api/meta': () => makeMeta({ llm_available: state.llmAvailable }),
    'GET /api/projects': () => [state.project],
    'GET /api/projects/:pid': () => state.project,
    'PATCH /api/projects/:pid': ({ body }) => {
      state.project = { ...state.project, ...(body as Partial<ProjectOut>) };
      return state.project;
    },
    'GET /api/projects/:pid/documents': () => state.documents,
    'GET /api/projects/:pid/sheets': () => state.sheets,
    'GET /api/projects/:pid/jobs': () => state.jobs,
    'GET /api/projects/:pid/settings': () => state.settings,
    'PUT /api/projects/:pid/settings': ({ body }) => {
      state.settings = body as ProjectSettings;
      return state.settings;
    },
    'GET /api/projects/:pid/takeoff': () => state.takeoff,
    'PATCH /api/sheets/:sid': ({ params, body }) => {
      const sheet = state.sheets.find((s) => s.id === params.sid);
      if (!sheet) return { status: 404, body: { detail: 'Sheet not found' } };
      const next = { ...sheet, ...(body as Partial<SheetOut>) };
      state.sheets = state.sheets.map((s) => (s.id === next.id ? next : s));
      return next;
    },
    // Same patterns replace the defaults above; matching is by pattern, so order is irrelevant.
    ...extra,
  });
  return { api, state };
}

// ------------------------------------------------------------------ XHR

export interface FakeUpload {
  url: string;
  body: FormData | null;
  /** Report upload progress (0..1). */
  progress: (fraction: number) => void;
  /** Finish with a status and JSON body. */
  respond: (status: number, body: unknown) => void;
  aborted: boolean;
}

/**
 * Replace XMLHttpRequest with a controllable fake. Each `send` pushes a `FakeUpload` the
 * test drives (progress, respond).
 */
export function installFakeXhr(): FakeUpload[] {
  const uploads: FakeUpload[] = [];

  class FakeXhr {
    status = 0;
    statusText = '';
    responseText = '';
    upload: { onprogress: ((e: ProgressEvent) => void) | null } = { onprogress: null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;
    private url = '';
    private headers = new Map<string, string>();

    open(_method: string, url: string) {
      this.url = url;
    }
    setRequestHeader() {}
    getResponseHeader(name: string) {
      return this.headers.get(name.toLowerCase()) ?? null;
    }
    abort() {
      const entry = uploads.find((u) => u.url === this.url && !u.aborted);
      if (entry) entry.aborted = true;
      this.onabort?.();
    }
    send(body: FormData | null) {
      uploads.push({
        url: this.url,
        body,
        aborted: false,
        progress: (fraction) =>
          this.upload.onprogress?.({
            lengthComputable: true,
            loaded: fraction * 100,
            total: 100,
          } as ProgressEvent),
        respond: (status, json) => {
          this.status = status;
          this.responseText = JSON.stringify(json);
          this.headers.set('content-type', 'application/json');
          this.onload?.();
        },
      });
    }
  }

  vi.stubGlobal('XMLHttpRequest', FakeXhr);
  return uploads;
}
