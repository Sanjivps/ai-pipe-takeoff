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
    layout/              app shell: TopBar, Breadcrumbs, NavTabs, Page*, ErrorBoundary, 404
  dev/
    UiGallery.tsx        dev-only kitchen sink at /__ui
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
    exports/             ExcelTemplateCard (client template in Settings), TakeoffExports
                         (Takeoff tab); template / per-item CSV hooks in api.ts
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
  `features/exports/api.ts` adds the client template (`useExportTemplate`, `useUploadExportTemplate`,
  `useUpdateExportTemplate`, `useDeleteExportTemplate`; they keep `settings.export_template` in step)
  and `useExtraExport(projectId, query).run('template' | 'items')` for the filled template and the
  per-item CSV. Pricing is hidden unless `settings.show_pricing`: the takeoff's costs are then `null`.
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

The tool should be calm and trustworthy: light theme, neutral slate grays, one deep blue
accent, 1px borders rather than shadows, small radii, and no gradients or decorative motion.
The drawing and the numbers are the product, so the chrome stays quiet.

### Tokens (Tailwind classes)

| Token                                                                                              | Use                                                                              |
| -------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| `bg-canvas`                                                                                        | app background (#F7F8FA)                                                         |
| `bg-surface`                                                                                       | cards, panels, top bar, inputs (white)                                           |
| `bg-subtle` / `bg-muted`                                                                           | hover rows and zebra / chips, skeletons, pressed                                 |
| `text-ink`, `text-ink-muted`, `text-ink-subtle`, `text-ink-faint`                                  | primary, secondary, tertiary, placeholder text                                   |
| `border-line`, `border-line-strong`                                                                | default borders / inputs and emphasized dividers                                 |
| `accent` (`bg-accent`, `text-accent`, `bg-accent-subtle`, `text-accent-fg`, `border-accent-muted`) | the single accent, deep drafting blue #1F4BB5; primary actions, selection, focus |
| `success`, `warning`, `danger` (+ `-subtle`, `-fg`)                                                | status only, always paired with text or an icon                                  |

Piping **system colors** come from `/api/meta` through `useVocabulary().systemColor(code)`.
Use them for overlays, legends and `ColorDot`s, never for UI chrome.

- **Type**: Inter. Body text is 14px (`text-base`). Scale: `text-2xs` 11, `xs` 12, `sm` 13,
  `base` 14, `lg` 16, `xl` 18, `2xl` 20, `3xl` 24 (page titles), `4xl` 30. Use sentence case
  and no all-caps labels.
- **Numbers**: add `num` (tabular figures) to every quantity, and right-align numeric
  columns (`<TD numeric>`). Format with `lib/format` so missing values show as an em dash.
- **Spacing**: 8px grid. Use even Tailwind steps (`2`, `4`, `6`, `8` = 8/16/24/32px); `1`/`3`
  (4/12px) only inside controls.
- **Radii**: `rounded` 4px for controls and badges, `rounded-md` 6px for cards, dialogs and popovers.
- **Elevation**: `shadow-xs` on buttons/inputs, `shadow-popover` for menus, `shadow-dialog`
  for modals. Cards are flat with a border.
- **Controls**: heights are 28 (`sm`), 32 (`md`, the default) and 40px (`lg`).
- **Focus**: every interactive element shows a ring. Use the `focus-ring` class on custom ones.
- **Motion**: only in response to user actions (open, confirm). `prefers-reduced-motion` is respected globally.

### Components (`@/components/ui`)

`Button` (primary/secondary/ghost/danger, sm/md/lg, `loading`), `buttonClasses()` for links,
`IconButton` (required `label`, tooltip, `pressed`), `Field` (label/hint/error wiring),
`Input`, `Textarea`, `NumberInput` (fractions, clamp, arrow-key step, unit suffix), `Select`
(options with color dots, groups), `Switch`, `Checkbox` (indeterminate), `Badge` (tones, dot),
`Card`/`CardHeader`/`CardBody`/`CardFooter`, `Dialog`/`DialogContent`, `ConfirmDialog` (async
confirm), `DropdownMenu*`, `Tabs*`, `Tooltip`, `Popover*`, `toast`/`useToast` (+ `ToastProvider`),
`Spinner`, `ProgressBar` (determinate/indeterminate), `Skeleton`, `EmptyState`, `Kbd`
(`combo="mod+z"` renders per platform), table primitives (`TableContainer`, `Table`, `THead`
sticky, `TBody zebra`, `TR selected`, `TH numeric sort onSort`, `TD numeric`, `TFoot`,
`TableEmptyRow`), `SegmentedControl` (radio group), `FileDropzone` (validation, keyboard),
`ColorDot`.

In development, open **`/__ui`** to see every primitive and its states (`src/dev/UiGallery.tsx`;
the route is compiled out of production builds).

Layout (`@/components/layout`): `PageContainer`, `PageHeader`, `NavTabs`, `useBreadcrumbs`,
`ErrorBoundary`, `ErrorPanel`, `ComingSoon`, `FullPageSpinner`, `NotFoundPage`.

### Copy

Write plain, specific, sentence-case text. Buttons name their action ("Upload drawings",
"Delete project"), and the toast uses the same verb ("Project deleted"). Errors say what
happened and what to do, without apologizing. An empty state should offer the next step.
