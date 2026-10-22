# Estimator: frontend

React 18 + TypeScript (strict) + Vite, with Tailwind CSS 3, React Router 6, TanStack Query 5,
Radix primitives and lucide-react icons.

```bash
npm install
npm run dev         # http://localhost:5173, proxies /api -> http://localhost:8000
npm run build       # typecheck + production build into dist/
npm run preview     # serve dist/ (same /api proxy)
npm run lint        # ESLint (type-aware), zero warnings allowed
npm run typecheck
npm run test        # Vitest + Testing Library (jsdom)
npm run format      # Prettier
```

Set `VITE_API_PROXY` (or `ESTIMATOR_API_ORIGIN`) to proxy to a backend on a different origin and
`VITE_PORT` to change the dev port, e.g. `VITE_API_PROXY=http://localhost:8100 VITE_PORT=5180 npm run dev`. Set `VITE_API_BASE`
at build time if the API is not served at `/api`.

## Screenshots

![Sheets](../docs/screenshots/sheets.png)

`docs/screenshots/` holds `projects.png`, `sheets.png`, `viewer.png` (P1.0A with the takeoff
overlay), `viewer-review.png` (stepping through items that need review) and `takeoff.png`,
taken from the synthetic `set_basic.pdf` only. Regenerate them against a running app with
`node scripts/screenshots.js ../docs/screenshots http://localhost:5173 <projectId> <sheetId>`
(headless Chrome; set `CHROME` if it isn't installed in the default macOS location).
`docs/screenshots/guide/` holds the user guide, admin guide and training screenshots:
`node scripts/screenshots.js --guide ../docs/screenshots/guide <baseUrl> <projectId> <sheetId>`
against a throwaway install (it turns on accounts and approves the takeoff; see the comment at
the top of the script).

## Folder structure

```
src/
  main.tsx, App.tsx      entry; App creates the router inside AppProviders
  index.css              Tailwind layers + design tokens (CSS variables)
  app/
    routes.tsx           route table (feature pages are lazy-loaded by named export)
    AppProviders.tsx     QueryClient, tooltips, toasts, breadcrumbs
  api/
    types.ts             TS mirror of backend/app/schemas.py + /meta + /health
    client.ts            typed fetch functions for every endpoint, ApiError, upload, downloads
    queryKeys.ts         TanStack Query keys
    hooks.ts             query + mutation hooks (polling, optimistic updates, invalidation)
    queryClient.ts       QueryClient defaults (retry policy, global mutation error toasts)
  lib/
    format.ts            ft-in / decimal feet, sizes (1-1/2"), numbers, money, dates, parsing
    systems.ts           system / fixture / fitting / sheet vocabularies (useVocabulary)
    geometry.ts          polyline length, bboxes, hit testing, angle snapping (PDF points)
    useHotkeys.ts        keyboard shortcuts (mod+z, delete, ?, ...)
    cn.ts                class merge (clsx + tailwind-merge)
  components/
    ui/                  design-system primitives, import from '@/components/ui'
    layout/              app shell: TopBar, Breadcrumbs, NavTabs, Page*, command palette, 404
  dev/
    UiGallery.tsx        dev-only design-system gallery at /dev/ui
  features/
    projects/            ProjectsPage, ProjectPage (tab layout), SheetsTab, DocumentsPanel
                         (upload queue, re-analyze), CAD badges (cad.ts)
    takeoff/             TakeoffTab, TakeoffTable, ApprovalPanel, ShowOnDrawing, SheetFilter
    compare/             CompareTab (manual takeoff upload, column mapping, comparison, report);
                         its API calls, hooks and types live in the folder (api.ts, types.ts)
    history/             ActivityTab (project change history), HistoryList, approval hooks
    settings/            SettingsTab: MaterialsTable, SpecMaterials (material rules read from the
                         specifications), RiserCouplingSettings (floor levels, typical floor
                         height, coupling rules), UnitPrices when pricing is on
    specs/               notes / specification API: useSheetNotes, useMaterialRules,
                         useUpdateMaterialRule
    risers/              riser report API: useRiserReport, runForMark, verticalText
    exports/             ExcelTemplateCard (the Excel template, in Settings); Excel template /
                         per-item CSV hooks in api.ts (the Takeoff tab's ExportMenu runs them)
    viewer/              SheetViewerPage (full screen): canvas/ (SVG layers, highlight, drafts),
                         inspector/, notes/ (Notes panel, keyed-note markers), risers/ (riser
                         fields and labels), state/ (store, editor, hotkeys, job progress),
                         table/, lib/ (hit testing, snapping, undo, review queue, culling)
    auth/                AuthGate (setup / sign-in / choose password before any page), UserMenu,
                         useAuth(), useCanEdit()
    admin/               UsersPage (admins: add users, roles, reset password, deactivate),
                         AccountActivity
  test/
    setup.ts             jest-dom + jsdom shims for Radix
    fixtures.ts          makeProject(), makeSheet(), makePipe(), ... factories
    mockApi.ts           mockApi({ 'GET /api/projects': [...] }) fetch mock
    utils.tsx            renderWithProviders(), renderRoute(), createTestQueryClient()
```

Tests live next to the code (`*.test.ts(x)`).

### Routes

| Path                                   | Component                         | Notes                                                           |
| -------------------------------------- | --------------------------------- | --------------------------------------------------------------- |
| `/`                                    | `features/projects/ProjectsPage`  |                                                                 |
| `/projects/:projectId`                 | `features/projects/ProjectPage`   | header + tabs, renders `<Outlet/>`; index redirects to `sheets` |
| `/projects/:projectId/sheets`          | `features/projects/SheetsTab`     |                                                                 |
| `/projects/:projectId/takeoff`         | `features/takeoff/TakeoffTab`     |                                                                 |
| `/projects/:projectId/compare`         | `features/compare/CompareTab`     | validation against a manual takeoff; `?takeoff=<id>` selects one |
| `/projects/:projectId/activity`        | `features/history/ActivityTab`    | change history; `?type=&sheet=&person=` filters                 |
| `/projects/:projectId/settings`        | `features/settings/SettingsTab`   |                                                                 |
| `/projects/:projectId/sheets/:sheetId` | `features/viewer/SheetViewerPage` | full screen; `?review=1`, `?highlight=<ids>` (see below)        |
| `/admin/users`                         | `features/admin/UsersPage`        | admins only (others see a short explanation)                    |

Each feature file must keep its **named export** (`export function SheetsTab()`), because
`app/routes.tsx` lazy-loads it by name. Pages set the top-bar trail with
`useBreadcrumbs([{ label: 'Projects', to: '/' }, { label: project.name }])`.

## Data access

Use the hooks in `@/api/hooks`, never `fetch` directly in components.

- **Reads**: `useMeta`, `useHealth`, `useProjects`, `useProject(id)`, `useProjectSettings(id)`,
  `useDocuments(id)`, `useSheets(id)`, `useSheetDetail(sheetId)`, `useJob(jobId)`,
  `useActiveJobs(id)`, `useTakeoff(id, { includeExisting, sheetIds })`. Hooks accept
  `undefined` ids and stay idle until the id is set.
- **Polling**: `useSheets` polls every 2 s while a sheet is pending/analyzing, a document is
  processing or a job is active; `useDocuments`, `useJob`, `useActiveJobs` and
  `useSheetDetail` poll while their own subject is busy. When a job finishes, the project's
  queries are invalidated automatically.
- **Writes**: one hook per endpoint (`useCreateProject`, `useUploadDocument(id)`,
  `useReanalyzeDocument(id)`, `useUpdateSheet(id)`, `useSetSheetScale(id)`, `useReanalyzeSheet(id)`,
  `useCreatePipe(sheetId)`, `useUpdatePipe(sheetId)`, `useDeletePipe(sheetId)`, the same for
  fittings and fixtures, `useBulkItems(sheetId)`, `useFindSimilar(sheetId)`, ...). Item and sheet
  edits are optimistic and roll back on error. Takeoff, sheet counts and project stats are
  invalidated for you. The server re-derives detected fittings when a pipe is created, deleted or
  changes size, system, existing or geometry, so those pipe edits refetch the sheet once no other
  edit of it is in flight (`refreshFittingsWhenIdle`).
- **Errors**: every mutation sets `meta.errorMessage`. Failures show a toast with that title
  and the server's `detail`, so you don't need your own error toasts. Queries don't toast;
  render `ErrorPanel` or inline text from `query.error` (an `ApiError` with `status` and `detail`).
  A 401 unmounts every page (which also stops polling) and shows a sign-in screen: with user
  accounts, `features/auth/AuthGate`'s sign-in form, which returns to the same page after
  signing in; on a legacy `APP_PASSWORD` install, a "Sign-in required, reload the page" screen
  (`api/auth.ts`) so the browser doesn't keep prompting.
- **Who is signed in**: `useAuth()` (status, user, `isAdmin`, `canEdit`) and `useCanEdit()`
  from `@/features/auth`. Hide or disable edit controls with `useCanEdit()` for view-only
  accounts (the server refuses their changes with 403 anyway). Outside `AuthGate` (tests that
  render pages directly) `useAuth()` is null and `useCanEdit()` is true.
- **Uploads**: `upload.mutate({ file, onProgress })`. The result has the `job`; follow it with
  `useJob(job.id)` or rely on `useActiveJobs`. A file already in the project is refused with 409
  (`isDuplicateUpload(error)`); `allowDuplicate: true` uploads it anyway. The upload queue in
  `features/projects/api.ts` reports upload failures itself (the hook is `silent`). Drawings
  are PDF, DXF or DWG (`DRAWING_ACCEPT` in `features/projects/cad.ts`); a document with
  `source_format` `dxf` / `dwg` gets a CAD badge and counts sheets (layouts), not pages.
- **Exports**: `downloadExport(projectId, 'xlsx' | 'csv' | 'pdf', opts)` fetches the file and
  saves it under the server's filename (it rejects with `ApiError`), and `exportUrl(...)` gives a plain link.
  `features/exports/api.ts` adds the Excel template (`useExportTemplate`, `useUploadExportTemplate`,
  `useUpdateExportTemplate`, `useDeleteExportTemplate`, and `useExportTemplateSources` /
  `useCopyExportTemplate` to reuse another project's template; they keep `settings.export_template` in step)
  and `useExtraExport(projectId, query).run('template' | 'items')` for the filled Excel template and
  the per-item CSV (toast "Takeoff exported", or "Couldn’t export with the Excel template"; the main button reads "Export with Excel template"). Pricing is hidden unless `settings.show_pricing`: the takeoff's costs are then `null`.
- **Images**: `resolveApiUrl(sheet.image_url)` / `sheet.thumb_url`.
- **Notes, specifications, risers**: `useSheetNotes(sheetId)` (keyed / general notes, markers,
  schedule flags for the viewer's Notes panel), `useMaterialRules(projectId)` /
  `useUpdateMaterialRule(projectId)` (Settings › Materials from specifications) in
  `features/specs/api.ts`; `useRiserReport(projectId)` (vertical pipe per riser, for the
  viewer's riser fields and labels and the Settings riser card) in `features/risers/api.ts`.
- **Count-by-example over the project** runs as a server job (`POST
  /sheets/{id}/fixtures/find-similar/jobs`, then `GET /jobs/{id}/find-similar`):
  `runFindSimilar` in `api/findSimilarJob.ts` starts and polls it (one sheet stays
  synchronous), and the viewer shows a progress toast.
- **Manual takeoff comparison** (`features/compare/api.ts`): `useBenchmarks(projectId)`,
  `useBenchmark(projectId, id)`, `useComparison(projectId, id)` (recomputed by the server from
  the current takeoff; keys under `['project', projectId, 'benchmarks']`), `useReportHtml`,
  `useUploadBenchmark` (multipart via `fetch`), `useUpdateBenchmark` (name, column mapping,
  tolerances), `useDeleteBenchmark` and `useCompareDownload(id).run('xlsx' | 'html' | 'md' | 'source')`.
  The feasibility report is shown in a sandboxed `<iframe srcdoc>` (no scripts). Upload, column,
  tolerance and delete controls are hidden for view-only accounts (`useCanEdit()`).
- **History, approval, traceability** (`features/history`): `useProjectHistory(id, filters)` and
  `useSheetHistory(sheetId, itemId?)` are infinite queries (newest first, "show older" pages back);
  `useHistoryAutoRefresh()` refreshes every history list after any successful mutation.
  `useApproveTakeoff` / `useWithdrawApproval` show their errors in the approval dialog. "Show on
  drawing" links come from `highlightHref(projectId, sheetId, ids, { label, source })`
  (`features/viewer/lib/highlight.ts`): the viewer selects, traces (amber) and frames those items
  with a dismissible "Showing N items from the takeoff" bar; more than 120 ids travel through
  session storage (`?highlight=@token`) instead of the URL.

### Adding an endpoint / hook

1. Mirror the schema change in `api/types.ts` (same field names; response fields with defaults
   are non-optional, request fields with defaults are `?`).
2. Add a typed function in `api/client.ts` built on `apiFetch<T>(path, { method, body, query })`.
3. Add a key to `api/queryKeys.ts`. Project-scoped keys start with `['project', projectId]` so
   `invalidateQueries({ queryKey: queryKeys.project(id) })` refreshes everything for a project.
4. Add the hook in `api/hooks.ts`: `useQuery` with `queryFn: id ? (...) : skipToken`, or
   `useMutation` with `meta: { errorMessage }` and cache updates in `onSuccess`/`onSettled`.
5. Test it with `mockApi` + `renderHook(..., { wrapper: createWrapper() })`.

## Design system

The full specification is **[docs/design/DESIGN_SYSTEM.md](../docs/design/DESIGN_SYSTEM.md)**:
principles, tokens, layout, every component and when to use it, motion, icons and the voice
and microcopy guide. In short: calm, precise, fast and honest. A light theme of neutral slate
greys with one deep blue accent (#1F4BB5), 1px borders rather than shadows, radii of 6px
(controls), 8px (cards) and 12px (dialogs), self-hosted Inter, tabular numbers, and short
motion (120 / 180 / 240 ms, reduced to fades under `prefers-reduced-motion`).

- Tokens: CSS variables in `src/index.css`, Tailwind names in `tailwind.config.ts`
  (`bg-canvas`, `bg-surface`, `text-ink-muted`, `border-line`, `bg-accent`, `text-success-fg` ...).
  Never use hex or raw palette colors in feature code.
- Primitives: `@/components/ui`. App shell: `@/components/layout` (top bar, page and section
  headers, `NavTabs`, ⌘K command palette with `useRegisterCommands`, shortcuts sheet, error
  panel). Motion helpers: `@/lib/motion`.
- In development, open **`/dev/ui`** for every token and primitive in every state
  (`src/dev/UiGallery.tsx`; compiled out of production builds).
- Piping **system colors** come from `/api/meta` through `useVocabulary().systemColor(code)`.
  They are data: use them for overlays, legends and `ColorDot`s, never for UI chrome.
