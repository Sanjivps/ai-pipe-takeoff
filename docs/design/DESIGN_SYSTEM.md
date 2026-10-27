# Estimator design system

The definitive spec for how Estimator looks, moves and speaks. Screen engineers build on it;
if a screen needs something this document doesn't cover, add it here first.

- **Tokens:** `frontend/src/index.css` (CSS variables) and `frontend/tailwind.config.ts`
  (Tailwind names).
- **Components:** `frontend/src/components/ui` (primitives, import from `@/components/ui`)
  and `frontend/src/components/layout` (app shell, import from `@/components/layout`).
- **Motion helpers:** `frontend/src/lib/motion.ts`.
- **Living gallery:** run the dev server and open **`/dev/ui`**. It shows every token and
  primitive in every state. It is compiled out of production builds.
- **Background:** [RESEARCH.md](RESEARCH.md) (Stripe, Ramp and Apple patterns, with measured values)
  and [AUDIT.md](AUDIT.md) (what was wrong, screen by screen).

---

## 1. Principles

Estimators spend their day in drawings and numbers, so the product's job is to make those
easy to read and to trust. Everything below follows from four principles.

1. **Calm.** The chrome is quiet so the drawing and the quantities are the loudest thing on
   screen. Neutral greys, one accent, 1px borders, no gradients, no decoration. Pipe-system
   colors are the only saturated hues in the viewer.
2. **Precise.** Numbers are tabular and right-aligned, units are consistent, and every status
   has exactly one look and one word. If two screens show the same figure, they use the same
   name and the same definition.
3. **Fast.** Motion is short (120 to 240 ms) and never blocks input. Frequent actions (pan,
   zoom, tool switching, selection, review stepping) don't animate at all. ⌘K reaches any
   project, sheet or action. Spinners appear only after 250 ms, so fast work never flickers.
4. **Honest.** Say what happened in plain words, show warnings once and near their cause, and
   never hide a number's caveat. Errors say what to do next. Reversible actions offer Undo
   instead of asking "Are you sure?".

When in doubt, remove. A screen that needs a fourth color, a second primary button or a
longer animation usually needs less, not more.

---

## 2. Tokens

All colors are CSS variables holding RGB channels, exposed as Tailwind colors, so opacity
modifiers work (`bg-accent/10`). Feature code uses the Tailwind names, never hex.

### 2.1 Neutrals (surfaces, text, lines)

| Token | Value | Use |
| --- | --- | --- |
| `canvas` | #F7F8FA | App background behind pages |
| `surface` | #FFFFFF | Cards, panels, top bar, inputs, dialogs |
| `subtle` | #F8FAFC | Row hover, table header, dialog footer, wells |
| `muted` | #F1F5F9 | Chips, pressed state, segmented track |
| `ink` | #0F172A | Primary text (17.9:1 on white) |
| `ink-muted` | #475569 | Secondary text (7.6:1) |
| `ink-subtle` | #5B6B80 | Tertiary text and icons (5.4:1 on white, 5.1:1 on canvas) |
| `ink-faint` | #8A97A8 | Placeholders, disabled, decorative marks only. Never meaningful text |
| `line` | #E2E8F0 | Default 1px borders and dividers |
| `line-strong` | #CBD5E1 | Input borders, emphasized dividers |
| `line-hover` | #94A3B8 | Input and secondary-button border on hover |
| `control-border` (`line-control`) | #7C8A9E | Unchecked checkbox border and off switch track: 3.5:1 on white, 3.35:1 on subtle (WCAG 1.4.11). Hover darkens to `ink-subtle` |
| `scrim` | ink | Dialog overlay at 30% (`bg-scrim/30`) |

Use three text colors: `ink`, `ink-muted`, `ink-subtle`. `ink-subtle` was darkened from
#64748B so it passes 4.5:1 on the grey page background.

### 2.2 Accent: deep drafting blue

| Token | Value | Use |
| --- | --- | --- |
| `accent` | #1F4BB5 | Primary buttons, links, focus ring, selected row edge, active tab and tool |
| `accent-hover` / `accent-active` | darker steps | Hover and press on accent fills |
| `accent-subtle` | #EEF3FC | Selected row, active tool wash |
| `accent-muted` | #C7D5F2 | Border on `accent-subtle` |
| `accent-fg` | #1A3F98 | Text on `accent-subtle` |

The accent means **interactive or selected**. It is never decoration and never static text.

### 2.3 Semantic colors

Each meaning has a base (icons, dots), a `-subtle` fill and an `-fg` text color.

| Meaning | Token | Example |
| --- | --- | --- |
| Success, done | `success` (#15803D) | Approved, Reviewed, Verified |
| Needs attention | `warning` (#B45309; text uses `warning-fg`) | Needs review, Changed since approval, scale not confirmed |
| Error, destructive | `danger` (#B91C1C) | Analysis failed, Delete |
| Informational, in progress | `info` (same hue as the accent) | Analyzing, tips |
| Needs-review mark on the drawing | `review` (#F59E0B fill), `review-edge` (#92400E, 7.1:1 on white), `review-halo` (#FFFFFF) | The amber diamond on an item that needs review: amber fill, dark amber edge, white halo underneath so it reads over linework. Viewer only; SVG CSS uses `rgb(var(--review-edge))`, markup `stroke-review-edge` / `fill-review-halo`. Never hard-code the hex |

A status is **always** an icon or dot plus a word. Color alone never carries meaning.

### 2.4 Pipe-system colors

System colors come from the server (`/api/meta`) through `useVocabulary().systemColor(code)`.
They are **data, not UI**:

- Use them for drawing overlays, legends and `ColorDot`s, always next to the system's name.
- Never use them for buttons, badges, backgrounds or states. No UI state may borrow a
  system-like hue (that is why "needs review" is an amber ring, not an amber fill).
- In legends, also show the line style (solid, dashed) so color-blind users can tell systems
  apart.
- Selection on the drawing is an accent and white halo, not a recolor of the pipe.
- The palette lives in `backend/app/systems.py`; `frontend/src/lib/systems.ts` keeps a
  fallback copy for an older server. Every system color is at least 3:1 on white, and hues
  that sit near each other are pulled apart so they stay distinguishable on the drawing and
  from each other (sanitary `#624230`, a muted brown kept clear of the warning and review
  ambers; gas `#A28E42`, a light mustard kept apart from sanitary and the ambers in hue and
  lightness; vent `#15803D`; condensate drain, chilled water and
  condenser water are three clearly different blue-greens).
- Pipe with no system (code `UNKNOWN`) is called **No system** everywhere: the inspector,
  filters, the takeoff, exports and Compare. Never "Unknown", "Unassigned" or "Other".

### 2.5 Typography

**Inter**, self-hosted as a variable font (`@fontsource-variable/inter`, imported in
`main.tsx`). No third-party font request. Features `cv11` (single-storey a) and `ss03` are on
globally.

| Class | Size / line | Weight | Tracking | Role |
| --- | --- | --- | --- | --- |
| `text-4xl` | 30/36 | 600 | -0.02em | Reserved. Not used in the product (see below) |
| `text-3xl` | 24/32 | 600 | -0.015em | Page title (`PageHeader`), the project name, sign-in and setup titles |
| `text-xl` | 18/28 | 600 | -0.01em | Section title (`SectionHeader`) |
| `text-lg` | 16/24 | 600 | -0.006em | Dialog title, empty-state title |
| `text-base` | 14/20 | 400 (600 for card titles) | 0 | Body, card titles |
| `text-sm` | 13/20 | 400 / 500 | 0 | Dense UI: tables, inputs, buttons, menus |
| `text-xs` | 12/16 | 500 | 0 | Labels, column headers, help text |
| `text-2xs` | 11/16 | 500 | 0 | Key caps, count chips |

- Sign-in and first-run setup titles are 24px (`text-3xl`), the same as a page title. The
  card around them already sets them apart; 30px read as a marketing page next to the app.
- **Weights 400, 500 and 600 only.** No 700, no light weights.
- **Sentence case** everywhere. No all-caps labels in our own UI.
- Drawing titles arrive in capitals ("PLUMBING PLAN – LEVEL 1"). Show them as written but
  never larger than 13px/500, so they don't shout.
- **Numbers:** add `num` (tabular figures) to every quantity, KPI, count and the zoom level.
  Numeric table cells (`TD numeric`) and `NumberInput` already do.
- **Measurements in `num`:** Inter's tabular figures also widen the hyphen, so `1-1/2"` and
  `12'-8"` read as `1 - 1/2"`. In a column (`TD numeric`, inspector facts) the digits stay
  tabular and `Measure` keeps the hyphens proportional (`TD numeric` applies it to its text).
  A measurement that isn't in a column (a scale headline, a chip, "+94'-0" existing") is plain
  text without `num`. Percentages and plain numbers stay on `num`.
- Monospace only for ids and raw technical text.

### 2.6 Spacing

A 4px base. Prefer these steps:

| px | Tailwind | Use |
| --- | --- | --- |
| 4 / 8 | `1` / `2` | Icon to label, chip padding, tight stacks |
| 12 | `3` | Control padding, gap between related controls |
| 16 | `4` | Card padding, gap between fields |
| 24 | `6` | Gap between sections inside a page |
| 32 | `8` | Page gutter (≥1280px), header to content |
| 48 | `12` | Between major sections on long pages |

A label sits 6px above its field; fields sit 16px apart, so the label belongs to its field.

### 2.7 Radii

| Class | Value | Use |
| --- | --- | --- |
| `rounded-sm` | 4px | Inner elements: checkboxes, menu items, key caps |
| `rounded` | 6px | Controls: buttons, inputs, selects, segmented controls, badges |
| `rounded-md` | 8px | Cards, panels, tables, callouts, toasts, popovers, menus |
| `rounded-lg` | 12px | Dialogs, drawers, the command palette |
| `rounded-full` | pill | Count chips, dots, switches |

Keep corners concentric: a 12px dialog with 24px padding holds 6px controls.

### 2.8 Borders and elevation

Borders draw structure; shadows are only for things that float above the page.

| Level | Token | Use |
| --- | --- | --- |
| 0 | border only | Cards, tables, panels, callouts. No shadow |
| 1 | `shadow-xs` | Buttons and inputs (a hint of lift) |
| 2 | `shadow-sm` | Interactive card on hover, the segmented thumb |
| 3 | `shadow-popover` / `shadow-toast` | Menus, popovers, tooltips, select lists, toasts |
| 4 | `shadow-dialog` | Dialogs, drawers, command palette |

Floating chrome over the drawing (zoom bar, tool hints) uses the `glass` class: border,
95% surface and `shadow-popover`, so it stays legible on a white sheet.

Z-order: `z-header` (30) < `z-overlay` (40) < `z-modal` (50) < `z-popover` (60) < `z-toast`
(70) < `z-palette` (80).

### 2.9 Focus

Every interactive element shows a **2px solid accent ring with a 2px offset** on keyboard focus
(`focus-ring`). Inside clipped containers (rows, list items) use `focus-ring-inset`. The ring
is the full accent (7.7:1 on white); never thin it with opacity, a focus indicator needs 3:1
against every surface it sits on (`/80` is the floor). Text
inputs show an accent border plus a soft 3px ring. Never remove an outline without one of
these.

### 2.10 Dark mode (later)

Only the light theme ships. Every color is a variable, so dark mode is a token swap: redefine
the same variables under `:root[data-theme='dark']` (and under `prefers-color-scheme` when no
theme is chosen). Components never hard-code colors, so none of them change.

---

## 3. Layout

### 3.1 App shell: a refined top bar (decision)

Estimator uses **a single 52px top bar, not a left sidebar.**

- There are only two top-level areas (Projects, and Users for admins). A sidebar pays off at
  around a dozen sections (Stripe's dashboard has about 15); with two it would be empty chrome
  eating 240px of every table.
- Estimators work **inside one project at a time**. The project's own tabs (Sheets, Takeoff,
  Compare, Activity, Settings) are the real navigation, and they are routes, so Back and
  bookmarks work.
- The viewer needs every pixel of width for the drawing, the inspector and the items table.
  It is a full-screen workspace outside the shell, and a top bar collapses into it cleanly
  (its own header with "← Sheets").
- Moving between projects and sheets is a jump, not a browse: **⌘K** handles it from anywhere,
  including the viewer, with recent items first.

Top bar, left to right: logo (links to Projects), divider, breadcrumb trail, the search
field (opens ⌘K), a red "Server offline" pill only when the server can't be reached, the
account menu. Nothing shows server status while all is well: AI assist on or off and the server
version are one quiet line at the foot of the account menu (and project settings explain AI
assist), so no top-bar icon reads as an AI feature that people in the browser can't turn on. A 2px progress line runs along its bottom
while a page's code loads. When the server is offline, a slim warning banner sits under the
bar: "Can't reach the server. Changes won't save until it's back."

### 3.2 Page container

`PageContainer`: content up to 1280px wide (`wide`: 1600px), gutters 16px on phones, 24px
on tablets and laptops, 32px from 1280px up. Pages start 24px below the top bar.

### 3.3 Page header

`PageHeader` is the same on every page:

```
Title (24/600)  [StatusBadge]                         [Secondary] [Primary]
Client · Updated 3 min ago   (13px, ink-muted, items separated by <MetaDot/>)
Optional one-line description
```

- One `h1` per page. At most one primary action, last on the right. Other actions are
  secondary buttons or a `…` menu.
- A project page shows its header, then the KPI strip (`StatGroup`), then `NavTabs`.
- Every tab begins with a `SectionHeader` (18px title, one-line description, actions on the
  same row), so Sheets, Takeoff, Compare, Activity and Settings all start the same way.

### 3.4 Breadcrumbs

Only where depth exists: Projects › Project (› Sheet in the viewer's own header). Set them
with `useBreadcrumbs([{ label: 'Projects', to: '/' }, { label: project.name }])`. They replace a
separate Back button everywhere except the viewer.

### 3.5 Density

Desktop B2B density: 14px body, 13px dense UI. Tables use 40px rows (32px with `dense` in the
viewer items table and Activity). Inspector fields are 32px controls. Don't pad a dense
screen to look airy; group with spacing instead.

---

## 4. Components

Import from `@/components/ui` unless noted. Each one is in the `/dev/ui` gallery.

### 4.1 Buttons

| Variant | Use | Look |
| --- | --- | --- |
| `primary` | The one main action of a view ("Create project", "Approve takeoff") | Accent fill, inner highlight |
| `secondary` (default) | Every other action | White, `line-strong` border, darker on hover |
| `ghost` | Toolbars, row actions, dialog Cancel in dense places | No border until hover |
| `danger` | The confirm button of a destructive dialog only | Red fill |

Sizes `sm` 28px, `md` 32px (default), `lg` 40px (auth screens). `loading` shows a spinner,
disables the button and sets `aria-busy` (no double submits). `IconButton` is square and
**requires** a `label`, shown as its tooltip; add `shortcut={<Kbd>P</Kbd>}` when one exists.
Use `buttonClasses()` to style a router `Link` as a button.

Labels are verbs that name the result: "Add drawings", "Export to Excel", "Delete
project". Never "OK", "Submit", "Yes".

### 4.2 Form controls

- `Field` wraps a control: label above (13/500), help text below (12px, `ink-muted`). An
  error replaces the help text, in `danger-fg` with an icon, and fades in (no layout jump
  beyond the one line). Controls inside a `Field` pick up id, `aria-describedby` and invalid
  state automatically.
- `Input` (with `leftIcon` / `rightSlot`), `Textarea`, `NumberInput` (fractions, clamping,
  ↑/↓ steps, unit `suffix` inside the field: "10 %", "12 ft"), `Select` (options with color
  dots, groups), `Switch`, `Checkbox` (with `indeterminate`), `SegmentedControl` (2 to 4
  options; the selected thumb slides).
- Heights match buttons: 28 / 32 / 40px.
- Validate on blur and on submit, not on every keystroke. Errors say how to fix it: "Enter a
  waste factor from 0 to 50%."
- **Switch vs checkbox:** a `Switch` applies immediately; a `Checkbox` is part of a form that
  is saved. Each switch has a label plus a one-line description of what it does when on.
- **One save model per section:** either instant (switches, inline edits, with an undo toast
  where it matters) or one "Save changes" button that is enabled only when the form is dirty.
  Never both in one section.
- Mark a page's search field with `data-page-search` so `/` focuses it.

### 4.3 Tables

`TableContainer` › `Table` (`dense`) › `THead` (sticky) / `TBody` / `TFoot` › `TR` › `TH` /
`TD`.

- Rows 40px (32px dense), hairline dividers, **no zebra striping**, no vertical rules.
- Header: 12px/500 `ink-muted` on `subtle`, sentence case, units in the header when every row
  shares them ("Length (ft)", "Qty"). Sortable headers (`sort` + `onSort`) show their arrow
  when sorted and a faint one on hover, on the side away from the alignment edge, on the same
  baseline as plain headers.
- **Text left, numbers right** (`numeric`: right-aligned tabular figures). Sizes compared down
  a column are right-aligned too. Never wrap a numeric cell.
- `TR interactive` gives clickable rows a hover tint; Enter must do the same as a click.
  `TR selected` is `accent-subtle` plus a 2px accent edge (distinct from hover without
  relying on color). Keyboard focus on a row is an inset accent outline.
- `RowActions` holds trailing actions (a `…` menu, "Show on drawing"): in the DOM always,
  visible on hover, focus, selection or while its menu is open, always on touch.
- Batch selection: a checkbox column plus `SelectionBar` ("3 selected · actions · Clear"),
  which replaces the filter bar while anything is selected.
- Loading: `TableSkeletonRows`. Empty: `TableEmptyRow` with call-and-response copy ("No
  items match these filters." + Clear filters).
- Long text truncates (`TD truncate`) with the full text in a tooltip or `title`.
- Grouped tables (Takeoff): group rows 13px/600 with a count, on `subtle`, collapsible.

### 4.4 Cards and stat tiles

- `Card` is a bordered 8px surface, no shadow. `interactive` adds the hover lift (border
  darkens, `shadow-sm`, 120ms) for clickable cards. Don't nest cards.
- `CardHeader` (14px/600 title, optional description, actions right), `CardBody` (16px
  padding), `CardFooter` (on `subtle`, buttons right).
- `StatTile` is label over value: 12px label, 20px/600 tabular value, muted unit ("LF"),
  optional one-line `note` ("+94 LF existing") and an `info` tooltip that explains how the
  figure is counted (the info icon is `ink-subtle`, so it passes 3:1). `StatGroup` puts
  tiles in one bordered strip with hairline dividers (the project header's KPI strip).
- **Count-up rule:** pass a *number* plus `format` and the tile counts to a new value
  (≤320 ms); pass a formatted *string* and it only flashes. Only number and string values
  flash or count; a JSX value renders as is (it is a new object on every render, so keying a
  flash on it would remount the value each time). `useChangeKey` accepts primitives only for
  the same reason. The first render never animates, and reduced motion jumps to the value.
- The unit or suffix follows a real space, so the tile reads "1,456 LF" and "3 of 18" when
  copied or announced; the visual gap is the same.

### 4.5 Badges and status

- `StatusBadge status="…"` is **the** status vocabulary. Use it instead of a hand-made badge
  whenever the thing has a status:

  | `status` | Label | Tone | Mark |
  | --- | --- | --- | --- |
  | `detected` | Detected | neutral | dot |
  | `needs_review` | Needs review | warning | dot |
  | `reviewed` | Reviewed | success | check |
  | `verified` | Verified | success | dot |
  | `unverified` | Unverified | neutral | outlined |
  | `not_started` | Not started ("No drawings yet" on a project) | neutral | dot |
  | `to_review` | To review (analyzed, no sheet reviewed yet) | neutral | dot |
  | `in_review` | In review (some sheets reviewed, not all) | neutral | dot |
  | `queued` | Waiting to start | neutral | dot |
  | `analyzing` | Analyzing | info | spinner |
  | `ready` | Ready to approve | accent | dot |
  | `approved` | Approved | success | check |
  | `changed` | Changed since approval | warning | dot |
  | `failed` | Failed | danger | dot |

  Children may refine the label but not the meaning ("Analysis failed", "3 need review").
- `Badge` for attributes: `outline` neutral for metadata ("Vector", "CAD", "Scanned"), a
  tinted tone only when the attribute is itself a warning ("Half-size set?"). View-only is a
  neutral or info badge with an eye icon, not a warning.
- `CountBadge` for counts beside labels (tabs, filters).

### 4.6 Tabs and segmented controls

- Route tabs: `NavTabs` (project sections). In-page tabs: `Tabs` / `TabsList` /
  `TabsTrigger` / `TabsContent`. Both share one look, and the underline slides to the active
  tab (180ms). Counts go after the label; a status goes in `badge`.
- `SegmentedControl` for 2 to 4 mutually exclusive view options (ft-in | decimal, All |
  Plumbing | Mechanical). It is a radio group: arrow keys move the selection.

### 4.7 Dialogs, drawers, popovers, menus, tooltips

Choose by the job:

| Need | Use |
| --- | --- |
| A focused task start to finish (New project, Add user, column mapping) | `Dialog` + `DialogContent` |
| Create or edit in context while the page stays visible | `Drawer` + `DrawerContent` (right side panel) |
| Editing an item on the drawing | The viewer's inspector panel, never a modal |
| An irreversible action (delete a project, delete a user, re-analyze and discard edits) | `ConfirmDialog tone="danger"` |
| A reversible action (delete an item, a document, an override) | Do it, then `toast.undo(...)`. No confirm |
| Reversible, but it affects someone else at once (deactivate a user: signed out everywhere) | `ConfirmDialog tone="danger"`, then still `toast.undo(...)` |
| A few related controls next to their trigger (scale, tolerances, filters) | `Popover` (saves on close, one at a time, never a warning) |
| A list of actions | `DropdownMenu` (destructive items last, `danger`, with a separator) |
| A one-line hint and its shortcut | `Tooltip` (never essential information; longer content goes in a Popover) |

Dialog rules:

- Anchored at 12% from the top, so validation text never re-centers it. 12px radius,
  title 16/600, optional description, body, footer on `subtle` with buttons right:
  **Cancel, then the primary action last**.
- Initial focus: an element marked `data-autofocus`, else the first field, else the primary
  button. Never the close button. A destructive confirm focuses Cancel.
- On close, focus returns to the control that opened it (a menu item's menu button). Dialogs
  are controlled, so `DialogContent` / `DrawerContent` do this with `useReturnFocus`; a custom
  `DialogPrimitive.Content` (the palette) wires it the same way.
- Confirm titles read "Delete {thing}?"; the body states the consequence; the button is verb
  + noun ("Delete project").
- One dialog at a time. Escape closes unless the dialog is saving.

### 4.8 Toasts

`toast.success(title, description?)`, `toast.error`, `toast.warning`, `toast.info`,
`toast.undo(title, onUndo)`, or `toast({ ... })` with `id` to replace one (progress → done).

- Toast **only** when the result is off-screen or reversible: exports, approvals, background
  jobs finishing, Undo for a delete. Don't toast what the screen already shows.
- Title under about 4 words, the same verb as the button ("Project deleted", "Takeoff
  approved"). Optional one-line description.
- Success and info leave after 4s, warnings after 6s, a toast with an action (Undo) after
  10s, **errors stay until dismissed**. The timer pauses on hover and focus. At most three are shown, newest at the
  bottom; the others glide into place.
- Bottom-right on app pages. The viewer calls `useToastPlacement('bottom-center')` so toasts
  don't cover the inspector.
- Failed mutations already toast their `meta.errorMessage`; don't add a second error toast.
- An action sits beside a title-only toast; with a description it gets its own line under the
  text, left-aligned with it, so the message keeps the width. Its label is the same as the
  page's control for the same step ("Review next sheet" in the toast and in the viewer header).
- **F8** focuses the newest toast's action (or its Dismiss button). A toast with an action says
  so to screen readers ("Press F8 to undo."), and the shortcuts sheet lists it.
- When a toast that holds keyboard focus goes (Dismiss, Undo), focus moves to the next
  toast's Dismiss button, else back to where it was before it entered the toasts.
- Job toasts show the server's summary as is ("Analysis finished: 7 sheets, 1,445 LF of
  pipe"); don't prefix or rewrite it.

### 4.9 Callouts and banners

`Callout tone="info|success|warning|danger|neutral"` with a title, body, optional `actions`
and `onDismiss`. `variant="banner"` spans the page under the header.

- One callout **per condition per screen**. If the same warning appears in the banner, the
  inspector and a popover, keep it in one place and link to it from the others.
- The action names the fix ("Set scale", "Review sheets").
- A callout is persistent; transient feedback is a toast.

### 4.10 Loading

- Order of precedence: loading, then error, then empty, then content.
- **Known shapes get skeletons** (`Skeleton`, `SkeletonText`, `TableSkeletonRows`) that
  mirror the final layout. `Loaded` swaps a skeleton for content with a 120ms fade.
- **Unknown shapes get a spinner after 250ms** (`DelayedSpinner`, `useDelayedFlag`). Known
  slow work (analysis, export) shows progress immediately.
- Analysis progress is determinate and specific with `ProgressBar`, always in the same place.
  The text is the job's own `message`, a short full sentence ("Reading sheet 3 of 7",
  "Tracing pipes on P1.1"). When the server reports `step` / `steps`, show "Step 2 of 3"
  (`jobStepLabel` in `lib/projectStats.ts`) next to it.
- Keep headers and tabs visible while their content loads: load inside a tab, never around
  the tabs.

### 4.11 Empty states

`EmptyState` with an icon, a title stating what is missing, a description of when or how
data appears (under 14 words) and **one** action that matches the title.

| Variant | Use |
| --- | --- |
| `page` (default) | A page or tab with nothing in it yet |
| `section` | One panel on a busy page; dashed border, so it doesn't dominate |
| `inline` | Inside a table body or a small panel |

"No drawings yet." pairs with "Add drawings", never "Get started". Filtered-empty is
different: "No sheets match these filters." with "Clear filters", never a create action.

The title is an `h3` by default. When the empty state *is* the page (not found, a project or
sheet that no longer exists) pass `headingLevel={1}` so the page still has one `h1`; a tab's
own empty state under the project header can use 2. The look doesn't change.

An empty state that asks for a file is a `FileDropzone` (first drawing set, first manual
takeoff, the Excel template). Its type is fixed: title 14px semibold ("Drop the … here, or
choose a file"), help 13px `ink-muted` in a 576px column, the upload tile above. Pass plain
text; only the height changes with the context (`className`: `py-16` on Sheets, the column
height on Compare). `compact` (one row, 13px medium over 12px) is for re-uploads inside a panel.

### 4.12 Errors

`ErrorPanel` (layout) for a failed section or page: "Couldn't load {thing}", the cause in
plain words (network and server failures are translated; the raw detail is one click away
under "Copy error details"), **Try again**, and "Go to projects" when the whole page failed.
Scope errors to the section that failed and keep the rest of the page usable. Form errors
sit next to their field (§4.2).

- `secondaryAction` adds a second way out after Try again (usually "Back to sheets" as a
  secondary link-button); "Go to projects" still comes last when `showHomeLink` is on.
- The title is an `h2`; pass `headingLevel={1}` when the panel replaces the whole page (route
  errors, the app-wide boundary, a project or sheet that failed to load).
- Network and server failures use one wording app-wide, in panels and toasts alike:
  "Can’t reach the server. Check your connection, then try again." and "Something went wrong
  on the server. Try again in a moment." (`NETWORK_ERROR_DETAIL`, `SERVER_ERROR_DETAIL` in
  `api/client.ts`). Never "backend", a status code or "Internal Server Error".
- Mutation toasts name the thing in glossary words: "Couldn’t delete the drawing set", not
  "document" or "file".

### 4.13 Command palette and shortcuts

- **⌘K / Ctrl+K** opens the palette everywhere (also in the viewer, and while typing). The
  top bar's search field opens it too.
- It lists, in order: Recent (projects and sheets opened in this browser), Actions for the
  current project (Add drawings, Review next sheet, Approve takeoff… / Re-approve takeoff…,
  Export to Excel / CSV / marked-up PDF), Tools (in the viewer: Calibrate scale, Draw pipe,
  … with their keys; view-only accounts get Select, Pan and Measure), Go to (the project's
  tabs, and Excel template for editors), Sheets (while searching: type "P1.1"), Projects,
  and General (New project, All projects, Manage users and Add user… for admins, Keyboard
  shortcuts). Every step of the flow has a command, the decision included: off the Takeoff
  tab "Approve takeoff…" opens the tab at the approval (`#takeoff-approval`); on it the
  approval panel's own command opens the approve dialog, and once approved it offers
  "Withdraw approval…" instead. A view-only account sees none of them. Links into a page
  section use its id (`/settings#settings-template`, `/admin/users?add=1` opens Add user).
- **While searching the palette ranks, it doesn't just filter.** Each row is scored on its
  label (a label match counts more), hint and keywords; scattered-letter matches (score
  under 0.1, e.g. "Cedar" in "Export to Excel"; under 0.2 for project rows, whose long
  name and client hold a scattered "appro" in nearly every row) are dropped; rows sort by score within their
  group and groups by their best row. The first row is the best match, so Enter does what
  the user typed: "Northgate" opens the Northgate project, never an export. React owns the
  order (`shouldFilter={false}`), and the palette renders its own "No results for “…”." line.
- Pages add their own actions with `useRegisterCommands([...], deps)` from
  `@/components/layout`. Reusing a built-in id (`upload-drawings`, `export-xlsx`,
  `export-csv`, `export-pdf`, `review-queue`, `approve-takeoff`, `keyboard-shortcuts`,
  `new-project`) replaces the default, so the page's own flow runs; where the built-in is not
  offered (`approve-takeoff` on an approved takeoff, or for view-only) the page's is hidden
  too. Page-only ids: `withdraw-approval` (approval panel), `tool-<id>` (viewer tools, group
  "Tools"). A command that puts focus on the page itself (Excel template focuses the
  section title) keeps it: the palette doesn't pull focus back to its opener. The palette closes before a command runs. An
  export from the palette toasts "Takeoff exported" with the file name, like the export
  menu.
- `F8` goes to the newest toast's action (Undo) from anywhere (§4.8).
- `?` opens the shortcuts sheet (the viewer has its own on `?`). `/` focuses the page's
  search field (`data-page-search`). Esc closes the topmost layer.
- Show shortcuts where people look: in tooltips (`shortcut={<Kbd>P</Kbd>}`) and in menus
  (`DropdownMenuItem shortcut`). `Kbd combo="mod+z"` renders ⌘Z on a Mac and Ctrl Z elsewhere.
- A key hint **inside** a control is `<Kbd decorative>` (hidden from screen readers, so the
  button is "Mark verified", not "Mark verified down-left arrow") and the control carries
  `aria-keyshortcuts` ("Enter", "K", "Meta+K Control+K"). `DropdownMenuItem` hides its
  `shortcut` the same way and takes `keyshortcuts`. Where the key is the content (the
  shortcuts sheet, the palette footer, "press N to…" text) `Kbd` stays readable.
- Never override a browser or OS shortcut.

---

## 5. Motion

Short, functional and consistent. The values are tokens (CSS variables in `index.css`,
Tailwind `duration-*` / `ease-*`, and `duration` / `easing` in `lib/motion.ts`).

| Token | Value | Use |
| --- | --- | --- |
| `instant` | 0ms | Pan, zoom, tool switching, selection, review-queue stepping, typing. **Never animate these** |
| `fast` | 120ms | Hover and press colors, focus, checkbox and switch, tooltips, inline errors |
| `base` | 180ms | Menus, popovers, select lists, tab underline, segmented thumb, toasts in, collapsibles, page transitions |
| `slow` | 240ms | Dialogs, drawers, the command palette |
| (cap) | 320ms | Nothing in the product UI is longer, except progress loops and count-ups |
| `ease-out` | cubic-bezier(0.2, 0, 0, 1) | Everything that appears or expands |
| `ease-in` | cubic-bezier(0.4, 0, 1, 1) | Things leaving, at about 70% of the enter time (`exit-fast` 90, `exit-base` 120, `exit-slow` 160) |
| `ease-standard` | cubic-bezier(0.4, 0, 0.2, 1) | State changes in place (color, width) |

What moves, and how:

| Element | Enter | Exit |
| --- | --- | --- |
| Menu, popover, select | Fade + 4px slide from the trigger + scale 0.97, 180ms | Fade + scale, 120ms |
| Tooltip | After 400ms (instant when moving between tooltips): fade + 2px, 120ms | Fade, 90ms |
| Dialog | Overlay fade 180ms; content fade + scale 0.98 + 8px rise, 240ms | 160ms |
| Drawer | Fade + 24px slide from the right, 240ms | 160ms |
| Toast | Rise 8px + fade, 180ms; the stack glides (FLIP) | Fade + scale 0.98, 120ms |
| Tabs, segmented control | Underline / thumb slides, 180ms | — |
| Page change | Content fades and rises 4px, 180ms; nothing remounts | — |
| Inline error, callout | Fade + 2px drop, 120ms | — |
| Skeleton | Slow 1.6s low-contrast shimmer | Content fades in, 120ms |
| Progress bar | Width, 300ms ease-out | — |
| Totals (KPIs) | Numbers count to the new value (≤320ms) after an edit, numbers and strings get a brief highlight; nothing else animates (§4.4). First render shows the value as-is | — |
| List reorder | Items glide to new positions (`useFlip`), 180ms | — |

How to build it:

- Radix layers (`Dialog`, `Popover`, `DropdownMenu`, `Select`, `Tooltip`) already animate
  through `data-state`; Radix keeps a closing layer mounted until its exit animation ends.
  For a custom Radix layer, use the class strings in `components/ui/motion-classes.ts`.
- Inline appearances: `animate-in fade-in-0 duration-fast` (tailwindcss-animate utilities).
- Hover and state colors: `transition-colors duration-fast`.
- Page transitions: `AppLayout` animates each page. Inside a project, wrap the tab
  `<Outlet />` in `<RouteTransition>` so switching tabs fades only the tab content.
- `lib/motion.ts`: `animateEnter`, `useFlip`, `useCountUp` / `AnimatedNumber`,
  `useDelayedFlag`, `useChangeKey`, `useReducedMotion`. Helpers use the Web Animations API
  and do nothing in tests (jsdom), so tests never wait on motion.
- No new motion libraries: CSS and these helpers cover the product. If a screen truly needs
  shared-layout animation, discuss it first and lazy-load the library with that screen.

**Reduced motion** (`prefers-reduced-motion: reduce`): fades stay, movement and scale go
(the slide and zoom variables are zeroed globally; transform transitions such as the switch
thumb and rotating chevrons use `motion-reduce:transition-none`, and `.transition-transform`
is switched off globally as a catch-all), count-ups jump to the
value, list reorders and the tab underline snap, toasts leave at once, and the shimmer
becomes a static block. Spinners and indeterminate progress keep moving because they
are status, not decoration.

---

## 6. Iconography

- **lucide-react**, stroke **1.75** app-wide (set once by `LucideProvider` in
  `AppProviders`). Use 1.5 for 20px+ icons in the viewer toolbar.
- Sizes: **16px** in buttons, menus, tables and inputs; **14px** inline with 12-13px text and
  in badges; **20px** in the viewer toolbar and empty-state tiles. No large illustrations.
- Icons take `currentColor` (`ink-subtle` beside text). Semantic color only for status icons.
- Every icon-only control is an `IconButton` with a label (aria-label and tooltip).
  Universal icons (close, back, more, search, undo, redo, zoom, delete, download) may stand
  alone; anything else gets a text label too.
- **One icon per concept, app-wide:**

  | Concept | Icon |
  | --- | --- |
  | Needs review / warning | `TriangleAlert` |
  | Error | `CircleAlert` |
  | Done / approved | `CircleCheck`, `Check` |
  | Info | `Info` |
  | Scale | `Ruler` |
  | Add drawings | `Upload` |
  | Export | `FileSpreadsheet` (Excel, CSV), `FileDown` (PDF), `Download` (generic) |
  | Sheet | `FileText` |
  | Project | `FolderOpen` |
  | Show on drawing | `Eye` |
  | Delete | `Trash2` |
  | More actions | `MoreHorizontal` |
  | AI assist | `Sparkles` |

- The product mark is the pipe elbow (`Logo`, `LogoMark` in `@/components/layout`); it is also
  the favicon.

---

## 7. Voice and microcopy

Write like a careful senior estimator explaining something to a colleague: plain, specific,
short.

### 7.1 Rules

- **Sentence case** for everything: titles, buttons, tabs, menu items, column headers.
- **Buttons are verbs that name the result:** "Add drawings", "Export to Excel", "Mark sheet
  reviewed", "Delete project", "Save changes". Not "OK", "Submit", "Yes", "Get started".
- **The toast repeats the verb:** "Delete project" → "Project deleted".
- **No "we", "oops", "sorry" or "please".** No exclamation marks. No possessives in titles
  ("Projects", not "Your projects").
- **Errors say what happened and what to do**, next to the problem, without blame: "Couldn't
  read this PDF. It may be password-protected. Upload an unlocked copy." Use "Couldn't" /
  "Can't", never "Error:" or a status code in the main text.
- **Confirmations** (irreversible only): title "Delete {thing}?", body the consequence ("All
  drawings, sheets and takeoff items are removed. This can't be undone."), button verb + noun.
- **Empty states:** "No {things} yet." + when they appear + one matching action. Filtered:
  "No {things} match these filters." + "Clear filters".
- **Settings:** describe what a switch does when it is on ("Count existing pipe and
  fittings in the totals").
- **Progress messages** are short full sentences without a prefix: "Reading sheet 3 of 7",
  "Tracing pipes on P1.1", "Analysis finished: 7 sheets, 1,445 LF of pipe". Not "Done —",
  and say "pipe" / "pipes", never "pipe runs".
- **Write for estimators, not engineers.** No `LLM`, API keys, env variable names, "OCR",
  "vector", "raster", "pt", hex colors or internal ids in the main UI. If a technical term
  matters, pair it with plain words ("Scanned page: text read automatically").
- Use the curly apostrophe (’) and the ellipsis character (…). An item that opens a dialog
  ends with "…" ("Rename…").

### 7.2 Numbers and units

- Digits always, with thousands separators: "1,456 LF". Format with `lib/format`
  (`formatInteger`, `formatFeet`, `formatFeetInches`, `formatSize`, `formatFraction`); a
  missing value shows as an em dash (—).
- A space before units, a real one in the text (not only a CSS gap). Units: **LF** for pipe length in tables and totals, **ft-in** as
  `12'-8"` on the drawing and in the inspector, **EA** for counts, `"` for pipe sizes
  (`1-1/2"`), **%** with no space.
- Tables: decimal LF to one place where precision matters, integers in totals and KPIs. Say
  which in the column header ("Length (LF)").
- "0 of 4 reviewed", not "0/4". Plurals are handled ("1 sheet", "2 sheets").
- Secondary figures follow the main one, muted: "529 LF" then "+94 LF existing · +154 LF
  reference". Always spell out "existing" and "reference" (not "(E)" or "ref") in the UI.
- Relative times in lists ("3 min ago") with the absolute time in a tooltip; absolute dates
  in history ("Oct 21, 2026, 2:14 PM").

### 7.3 Glossary (one word per concept)

| Use | Not |
| --- | --- |
| drawing set (the uploaded file) | PDF, document, upload |
| sheet (one page of a set); a sheet with no number is "Sheet 3 (unnumbered)" (`sheetLabel` in `lib/sheetLabel.ts`) | page, drawing, "Page 3" |
| a sheet's title as shown: `displayTitle` ("PLUMBING PLAN - LEVEL 1" → "Plumbing Plan – Level 1"; trade codes such as HVAC, PVC, P1.1 kept) on cards, lists, filters, the palette and the viewer; the raw title stays in tooltips, search keywords and exports | the drawing's capitals in the UI |
| takeoff | estimate, BOM, purchase totals |
| item (a pipe, fitting, fixture, valve, coupling) | object, entity, element |
| needs review (a flagged item) / not reviewed (a sheet not yet marked reviewed) / reviewed | flagged, checked |
| verified (one item confirmed) | accepted, OK'd |
| approve / approved (the takeoff) | sign off, lock |
| existing | (E), demo |
| reference only | ref, NIC |
| scale, set scale, calibrate | ratio, factor |
| measured pipe (plan + vertical pipe; "Measured pipe (LF)" in the projects list, the project header and the Takeoff tab all show the same figure) | plan pipe, total pipe |
| No system (pipe with no system assigned; code `UNKNOWN`) | Unknown, Unassigned, Other |
| Add drawings (the action, buttons and the palette) | Upload drawings, Upload PDF |
| View only (the role, in labels) / view-only (in sentences: "a view-only account") | Viewer, read-only |
| manual takeoff (for Compare) | benchmark |
| Compare: line (one size/system/category total, takeoff vs manual: "Lines within tolerance 13 of 74") vs spreadsheet row (a row of the uploaded manual takeoff: "105 spreadsheet rows compared", "row 19") | "rows" for both |
| pipe with no size: "Pipe, no size" / "{system}, no size" (takeoff, Compare, exports, reports) | Size not stated, unsized, without a size |
| AI assist | LLM, magic, smart |
| line styles | Layers panel |
| Open (the projects filter: every project not approved, or changed since approval) | In progress, Active |

---

## 8. Accessibility

- Contrast: 4.5:1 for text up to 17px, 3:1 for larger or bold text and for icons. The text
  tokens above pass on both `surface` and `canvas`; `ink-faint` never carries meaning.
- Visible focus on everything (§2.9). Targets at least 24×24px; viewer toolbar buttons 36px.
- Never color alone: status = mark + word; selected = tint + edge.
- Every dialog traps focus and returns it to its opener on close (`useReturnFocus`, §4.7). Every icon-only control has a
  label. Live regions: each toast (`status` / `alert`; the Notifications region around them
  is labelled but not live, so a toast is read once), the palette (combobox + listbox), and
  `RouteAnnouncer`.
- Page changes (`RouteAnnouncer`, in `RootLayout`): after a client-side navigation to a new
  page (another page, a project, the viewer, the next sheet with `]` / `[`) the polite live
  region reads the new tab title without " – Estimator", once the page has set it (it waits
  up to 3 s for the data). Focus then moves to the page's `h1` (`main h1` or
  `[data-route-heading]`: the viewer's sheet heading, outside its drawing `main`), as a page load would, unless focus is still on something on the
  page (a project tab link, the top bar), and never between sheets in the viewer, whose keys
  work from the drawing. A project's tab switches are one page: the focused tab link says
  where you are. Pages set their tab title with `useDocumentTitle` (null while loading),
  which never leaves a closed page's title behind.
  Signing in is a page change too: AuthGate swaps the sign-in, setup or "Choose a new
  password" screen for the app at the same URL and leaves a one-shot signal
  (`markAuthTransition`, route-context.ts), so the announcer reads "Projects" (or the deep
  link's page) and focuses its heading. A page load with a valid session stays the browser's.
- Forced colors (Windows High Contrast): every button and badge variant has a 1px border
  (`border-transparent` where none shows), so the system draws a box around it; color swatches
  (`ColorDot`) and chart bars (pipe by system) set `forced-color-adjust-none`, since their
  colors are the information; progress bars use an outlined track and a `Highlight` fill.
  Tailwind's `outline-none` only paints while `:focus-visible` under forced colors (index.css).
- Non-text contrast (WCAG 1.4.11): a control identified only by its border or track (an
  unchecked checkbox, an off switch) uses `control-border` (3:1 or more on `surface` and
  `subtle`). Text inputs and secondary buttons keep `line-strong`; their label and text carry
  them.
- **Focus after an upload:** when choosing a file replaces the dropzone (first drawing set,
  first manual takeoff, the Excel template), the upload handler calls
  `requestFocusWhenReady(key)` and the replacing content's heading (`tabIndex={-1}`, ring only
  for keyboard focus) calls `useFocusWhenReady(key, ref)` (`SectionHeader headingRef` for a
  section). It takes focus only if focus fell to `<body>` on the way, never from somewhere
  the user moved to. A dropzone that is busy reading the file stays mounted and disabled, so
  focus stays on it meanwhile.
- A menu or popover that closes returns focus to its trigger without bringing up the
  trigger's tooltip; the tooltip shows again once the pointer leaves or focus moves on.
- Respect reduced motion (§5).

---

## 9. Component reference (quick)

`@/components/ui`: `Button`, `buttonClasses`, `IconButton`, `Field`, `Input`, `Textarea`,
`NumberInput`, `Select`, `Switch`, `Checkbox`, `SegmentedControl`, `Badge`, `StatusBadge`,
`CountBadge`, `STATUS_SPECS`, `Callout`, `Card` (`interactive`), `CardHeader`, `CardBody`,
`CardFooter`, `StatTile`, `StatGroup`, `AnimatedNumber`, `Tabs`, `TabsList`, `TabsTrigger`,
`TabsContent`, `Dialog`, `DialogContent`, `DialogFooter`, `Drawer`, `DrawerContent`,
`ConfirmDialog`, `Popover*`, `DropdownMenu*`, `Tooltip`, `toast` (`success`, `error`,
`warning`, `info`, `undo`, `dismiss`), `useToastPlacement`, `Skeleton`, `SkeletonText`,
`Loaded`, `DelayedSpinner`, `Spinner`, `ProgressBar`, `EmptyState`, `Table`,
`TableContainer`, `THead`, `TBody`, `TFoot`, `TR`, `TH`, `TD`, `RowActions`,
`TableSkeletonRows`, `TableEmptyRow`, `SelectionBar`, `FileDropzone`, `Kbd`, `ColorDot`,
`Collapse` (height-animated disclosure body, 180 ms ease-out; a fade under reduced motion).

`@/components/layout`: `AppLayout`, `RootLayout`, `TopBar`, `PageContainer`, `PageHeader`,
`SectionHeader`, `MetaDot`, `NavTabs`, `Breadcrumbs`, `useBreadcrumbs`, `RouteTransition`,
`ErrorPanel`, `ErrorBoundary`, `NotFoundPage`, `FullPageSpinner`, `Logo`, `LogoMark`,
`CommandPalette`, `useRegisterCommands`, `openCommandPalette`, `ShortcutsDialog`, `RouteAnnouncer`,
`openShortcutsDialog`, `useHealthState`, `recordRecent`, `forgetRecent`.

`@/lib/motion`: `duration`, `easing`, `animateEnter`, `useFlip`, `useCountUp`,
`useDelayedFlag`, `useChangeKey`, `useReducedMotion`, `prefersReducedMotion`.

`@/lib/sheetLabel`: `sheetLabel`, `unnumberedSheetLabel` ("Sheet 3 (unnumbered)", never
"Page 3"), `displayTitle` (a drawing title for display, §7). `@/lib/useDocumentTitle`: the
tab title, read by `RouteAnnouncer`. `@/lib/projectStats`: `measuredPipeFt` (measured pipe with the older-server
fallback), `jobStepLabel` ("Step 2 of 3").

### Checklist for a screen

- [ ] `PageHeader` / `SectionHeader` at the top; one primary action.
- [ ] Only tokens; no hex, no raw Tailwind palette colors (`text-slate-500`, `bg-amber-50`).
- [ ] Statuses through `StatusBadge`; warnings in one `Callout`, once.
- [ ] Numbers `num`, right-aligned, formatted with `lib/format`, units consistent.
- [ ] Loading (skeleton), error (`ErrorPanel` + Try again), empty (`EmptyState` + one action)
      and filtered-empty states.
- [ ] Reversible deletes use `toast.undo`; irreversible ones use `ConfirmDialog`.
- [ ] Icon-only buttons are `IconButton`s with labels; shortcuts shown in tooltips.
- [ ] Copy checked against §7 and the glossary.
- [ ] Looks right at 1440 and 1280 wide.
