# Estimator UX/UI audit

Audit of the whole web app against the bar the client asked for: enterprise-grade SaaS with
the calm and clarity of Stripe's dashboard, Ramp and Apple, and "the most simple and
intuitive experience" for an estimator. Each finding names the screen, what is wrong, a
severity and a specific fix, with the source file where one is obvious. Cross-screen
inconsistencies and the known leftovers come after the per-screen tables.

**Method.** An isolated install (own `DATA_DIR`, `LLM_DISABLED=1`) on ports 8801 / 5801,
seeded only with the synthetic fixtures:

| Project | State | Source |
|---|---|---|
| Lakeview Library addition | empty, no drawings | none |
| Riverside Fire Station 4 | captured while analyzing (upload, progress, skeletons) | `set_extended_outlined.pdf` |
| Northgate Medical Office | ready, every sheet reviewed, approved | `set_basic.pdf` |
| Harbor Point Senior Living | edits, verifications, a deleted fitting, approval, admin edit after approval, 2 manual takeoffs (Compare), Excel template | `set_extended.pdf`, `estimator_c_by_system.xlsx`, `estimator_b_markups.csv`, `acme_material_takeoff.xlsx` |
| Cedar Ridge Middle School | scanned set (half-size estimate, traced items) | `set_raster.pdf` |

Accounts: Avery Admin, Erin Estimator, Vic Viewer and Pat Newhire (temporary password).
First-run setup was captured on the empty install. Loading, error, stale-approval and
session-expired states were forced with Playwright route interception. More than 120 states
were captured at 1440×900 and 1280×800 (deviceScaleFactor 2). They were kept outside the repo
in the auditor's working directory and are not part of the handover (the index at the end of
this document lists what was captured). No client drawings were used.

**Severity.**
- **P0**: hurts trust in the numbers, or confuses users enough to cause a wrong takeoff.
- **P1**: clearly below the enterprise bar. Visible on a main path, or a pattern repeated across screens.
- **P2**: polish on a secondary path, or density and spacing problems.
- **P3**: nits.

---

## 1. Executive summary

The foundation is good. The tokens, the type scale and the Radix primitives are sound. The
copy is plain, specific and mostly free of jargon. Empty states offer the next step, and the
viewer's review queue is a strong core loop. The app does not yet feel enterprise-grade for
five reasons:

1. **The page is the same shade everywhere.** Every surface is white on `#F7F8FA` with 1px
   slate borders. Cards, callouts, tables and banners share one weight, so nothing leads and
   long pages (Takeoff, Settings, Compare, Activity) read as walls of equal boxes. Stripe and
   Ramp use one strong primary region, quieter secondary regions and a lot of rhythm.
2. **Warnings are repeated and loud.** The same message appears up to four times on one screen
   (the scanned sheet: banner, inspector warning list, scale card callout and scale popover).
   Amber is the most-used accent color after blue. Warnings become noise, and estimators stop
   reading them.
3. **Numbers disagree across screens without an explanation.** The project header says *Plan
   pipe 529 LF*, the Takeoff card says *705 LF* (641 measured + waste) and the group header
   says *529 LF new +1 LF existing*. Each is right, but nothing explains the relationship. For
   a quantities product this is the biggest trust risk.
4. **Motion is nearly absent and abrupt.** There are only 14 `transition-*` uses and no exit
   animations. Dialogs, popovers, menus and toasts pop out of existence. Tabs, panels, the
   items table and the inspector swap without a transition. Layout jumps on validation
   errors. Enterprise polish needs quiet, consistent motion: 120–200 ms ease-out enter,
   80–120 ms exit, with `prefers-reduced-motion` respected.
5. **Internal vocabulary leaks into the UI.** Examples: `LLM_DISABLED`, `ANTHROPIC_API_KEY`,
   "Layers panel", `0.50 pt solid #7a7a7a`, "ref", "(E)", "Unclassified Pipe", "purchase
   totals", "reference-only areas", "Detected automatically · Confidence 95%" on every row.

### Top 15 fixes in order of impact

| # | Fix | Sev | Area |
|---|---|---|---|
| 1 | Reconcile the pipe numbers. Use one name ("Measured pipe") and one definition in the header, Projects list, group headers and Takeoff, and add a "How this is counted" popover that breaks down new, existing, reference-only and vertical pipe, plus waste. | P0 | Project header, Takeoff, Sheets |
| 2 | Scale chip: flag any view whose scale has a `warning` and is not `calibrated`, and show the scale source and warning for **every** view in ScaleCard (known leftover, §5). | P0 | Viewer |
| 3 | Viewer Systems panel totals include reference-only pipe. Exclude it, or show it as "+N ref" the way the sheet cards do (known leftover, §5). | P0 | Viewer |
| 4 | Collapse duplicate warnings: one banner per condition per screen, and fold the rest into a single "N things to check" disclosure. | P1 | Viewer, Sheets, Takeoff |
| 5 | Add the motion system: enter and exit for dialogs, popovers, menus and toasts; animated tab underline; inspector and table slide/fade; skeleton-to-content crossfade; no layout jumps. | P1 | Global (Foundation) |
| 6 | Give the page one hero region. On Takeoff, merge the approval panel and the 4 KPI cards into one summary header. On Projects, show a status column. On Settings, add sticky section navigation. | P1 | Takeoff, Projects, Settings |
| 7 | Rewrite internal jargon (list in §4.6), and move backend warning text from "Layers panel" to "Line styles" with plain line descriptions (no pt/hex). | P1 | Backend + viewer |
| 8 | Settings has two save models (sticky "Save changes" bar versus "saved right away"). Make it one (autosave with an inline "Saved" tick), or label each section clearly. | P1 | Settings |
| 9 | Export actions are enabled on an empty project ("From 0 sheets"). Disable them with a tooltip, or hide them and show the empty state. | P1 | Takeoff |
| 10 | Duplicate upload is reported twice (inline row and toast), both with "Upload anyway". Keep the inline row only. | P1 | Sheets |
| 11 | Add a **Status** column (Not started / In review / Approved / Changed since approval) and an "Analyzing" chip to the Projects list. Today you cannot see approval state without opening each project. | P1 | Projects |
| 12 | Riser diagrams / NTS sheets show "No scale", "Set scale" in amber and "too little drawn linework". Show "Not to scale (riser diagram), vertical pipe counted from the plans" instead. | P1 | Viewer, backend |
| 13 | Errors: projects list shows a skeleton for many seconds on a 500 (retries), and the viewer error shows raw "Internal server error". Show a friendly title, the cause as secondary text, Retry, and a "Copy details" link. | P1 | Global |
| 14 | Self-host Inter (`@fontsource-variable/inter`, OFL) instead of Google Fonts: offline installs, no third-party request, no FOUT. | P1 | Foundation |
| 15 | Refresh the guide screenshots after the polish pass. They date from before the latest UI changes (Compare, line styles, reference-only views). | P2 | Docs |

---

## 2. Cross-screen patterns and inconsistencies

| Pattern | What varies today | Standard to adopt | Sev |
|---|---|---|---|
| Page width and gutters | At 1440 the content is centered (~1150px max) with 145px gutters. At 1280 it goes nearly full-bleed with 38px gutters, so cards grow and the 4-column sheet grid falls to 3 with one orphan gap. | One `PageContainer` with `max-w-[1200px] px-8` (24px below 1280). Grid by `auto-fill, minmax(260px,1fr)`. | P1 |
| Page title vs tab title | Project pages show an H1 project name, then each tab repeats its own H2 ("Takeoff", "Compare with a manual takeoff", "Activity"), with descriptions on some (Compare, Activity) and not others (Sheets, Settings). | Every tab gets a compact section header: title, one-line description, and actions right-aligned on one baseline. Sheets and Settings too. | P2 |
| Callouts and banners | At least six styles: green success callout (Sheets "Every takeoff sheet is reviewed"), amber callout with a list (Takeoff checks), amber full-width banner (scanned viewer), plain bordered info box (Settings view-only), info box inside a card (AI assist), amber pill-badge inside a thumbnail. Padding, icon size and title weight all differ. | One `Callout` primitive (info / success / warning / danger; title + body + optional action; 16px icon; 12/16px padding). Use banners only for page-level state. | P1 |
| Dialog footers | Most use right-aligned **Cancel + Primary**. Change password and Setup/Choose password use a full-width primary with no Cancel. The Comparison report puts a text link next to two buttons. | Dialogs: right-aligned Secondary + Primary. Auth cards: full-width primary is fine, but keep it to auth. | P2 |
| Dialog initial focus | Change password, Count by example and Keyboard shortcuts focus the **close ×** on open (visible focus ring). New project focuses the first field. | Always focus the first input. If there are no inputs, focus the primary button. Never focus the close button. | P2 |
| Layout shift on validation | Sign-in, Setup and New project dialogs re-center vertically when error text appears (the card jumps 8–20px). | Reserve helper-text height, or anchor auth cards to the top third (`pt-[18vh]`). Pin dialogs to a top offset rather than vertical centering. | P2 |
| Destructive confirmations | Good copy and a red primary everywhere ("Delete file", "Withdraw approval", "Delete manual takeoff"), but the title style varies ("Delete set_extended.pdf?" vs "Withdraw the approval?"). | Title "Delete {thing}?", body = consequence, primary = verb + noun. | P3 |
| Badges and status pills | "Ready" (green text, no border), "Vector" (outlined), "Scanned" (amber outlined), "Analyzing" (blue with spinner), "Reviewed" (green check on thumbnail), "Temporary password" (amber fill), "Active" (green dot), "Under/Over" (amber dot pill), "Not met" (red dot pill), "Detected/Verified" (grey/green dot pill). | One Badge with `tone` + optional dot. Status = dot + label, attribute = outlined neutral. Document a fixed map from status to tone. | P1 |
| Numbers and units | "529 LF", "116'-2"", "9'-10"", "641 LF", "183.7 LF", "6.5 LF". The viewer uses ft-in, the Takeoff decimals, Compare one decimal and the Projects list integers. | Use ft-in on the drawing and in the inspector and decimal LF in tables and exports, and say so: a unit toggle in the viewer, or a tooltip with the other form. Use consistent decimals in tables (1 dp). | P2 |
| Secondary metric suffixes | "+1 (E) +94 ref", "+1 LF existing · +154 LF reference", "+211 LF existing", "528 LF +74 (E)". | Always "N LF existing" and "N LF reference", in muted 12px, on a second line in cards. | P2 |
| Empty / loading / error | Skeletons are good on Projects, Sheets and Takeoff. Settings and Compare loading show plain skeleton blocks with no shape. The viewer shows a spinner. Errors use `ErrorPanel` (icon, title, grey pill with raw detail, Retry), but the pill is unexplained. | Skeletons mirror the final layout everywhere. Errors read "Couldn't load X" + human cause + Retry + "Copy error details" (detail collapsed). | P2 |
| Tooltips | The dark tooltip is used for long multi-bullet warning lists (sheet card), at 12px over 6 lines. | Tooltips hold one short line. Long content goes in a Popover with a title, or in the card itself. | P1 |
| Icon-only buttons | Most have tooltips (good). Some have none: the sheet card "…" and check, the inspector crosshair (top-right of the inspector), the takeoff row eye, the dimmed-drawing sun icon in the zoom bar. | `IconButton` everywhere (required label + tooltip). The sun icon for "Dim drawing" is not discoverable; use an eye/contrast icon and a tooltip. | P2 |
| Motion | See §1. Only the dialog/popover enter and the toast enter animate. Nothing animates on exit; the tab underline, collapses (Plumbing / Other sheets, Correction effort), the inspector and the items table snap. | Foundation motion tokens: `--ease-out: cubic-bezier(.2,0,0,1)`, 150ms enter, 100ms exit, 200ms layout. Radix `data-[state=closed]` exit animations. Height-animated collapsibles. Crossfade skeleton to content. | P1 |
| Hairline vs elevation | Popovers use `shadow-popover`, but cards, the zoom bar and the floating tool hint mix shadows and borders. The tool hint and zoom bar float over the drawing with a weak shadow and get lost on white sheets. | Floating chrome over the canvas: `bg-surface/95 backdrop-blur shadow-popover border`. In-page cards: border only. | P2 |
| Truncation | "Domestic Hot Wa…", "Domestic Cold …" (Compare pipe by system), "STO…" (Storm chip), "ENLARGED RESTROOM PLAN - LE…" (ScaleCard views), "Black Steel Sch 40 (ASTM A5" (spec materials input), coupling keywords cut mid-word, Sheet filter titles. | Give names room (two-line clamp, or a wider column). Use a Tooltip on truncation. Never truncate system codes; use a short code (`STM`) or let the chip grow. | P2 |
| Uppercase titles from drawings | Sheet titles are shown as written (ALL CAPS) on cards, in the viewer header and in the inspector, beside sentence-case UI. | Show them title-cased for display (`Plumbing Plan – Level 1`); keep the original in a tooltip and in exports. | P2 |
| Clickable affordance | Sheet card titles turn blue on hover only. Project rows are clickable but have no chevron or hover tint beyond the row. Takeoff checks use blue links to sheets (good). | Rows: hover tint + cursor + chevron on hover. Cards: hover lift (border-strong + shadow-sm, 120ms). | P2 |
| Brand | The wordmark is plain "Estimator" text in 15px semibold. There is no product mark or favicon on the auth screens, and the browser title is always "Estimator". | A small logomark (pipe-elbow glyph), a wordmark lockup and per-page document titles ("Takeoff · Harbor Point – Estimator"). Auth screens use the lockup. | P2 |

---

## 3. Per-screen findings

### 3.1 First-run setup, sign-in, choose password, change password
Shots: `a02-setup`, `a03-setup-validation`, `b01-signin`, `b02-signin-error`, `b03-choose-password`, `c07-change-password-dialog`, `q11-session-expired`.

| Issue | Sev | Fix |
|---|---|---|
| The auth card floats at mid-height with a tiny plain-text "Estimator" and a muted tagline. It feels unbranded and like a prototype. | P1 | Logomark + wordmark, 24px title, card `w-[400px]` placed at ~18vh from the top, a subtle background (canvas plus a faint top gradient or grid pattern). Footer: version line. |
| On error the card jumps (it re-centers when the error box appears). | P2 | Anchor to the top (above), so errors push content down without moving the card. |
| The error box "Email or password is incorrect." is a red-filled box between the fields and the button. | P3 | Keep it, but add an icon and shake-free motion (fade-in 120ms). Clear it on input change. |
| Setup: "Confirm password" shows no error when empty, while the other fields do. | P3 | Validate all fields on submit. |
| Setup: no password-strength hint beyond "At least 8 characters. A short phrase works well." | P3 | Fine for the scope. Optionally show a strength meter. |
| Choose password: "Sign out" sits as a tiny link under the card. | P3 | Keep it, but use `text-sm` and a clear "Not you? Sign out". |
| Change password dialog: the close × has initial focus, the primary button is full-width and there is no Cancel. | P2 | Focus "Current password", footer Cancel + "Save password". |
| Session expired: the sign-in card says "Your session has ended…". Good. | ok | Keep. Consider showing the user's email prefilled. |
| The top bar on an open install shows "Set up sign-in" next to "AI assist off". This is an admin action in global chrome. | P2 | Move it into a user/settings menu or a dismissible admin banner. |

### 3.2 App shell / top bar
Shots: every page; `c02-user-menu`, `l06-admin-user-menu`, `q10-server-unreachable`.

| Issue | Sev | Fix |
|---|---|---|
| "AI assist off" with a grey dot sits permanently in the top bar for everyone. It is server state that estimators cannot act on, and it reads as an error-ish status. | P1 | Show health only when degraded ("Server offline", red), and keep AI status in Settings. |
| The breadcrumb has only "Projects > Name". There is no quick project switcher and no global search. | P2 | Add a ⌘K command palette (cmdk, MIT): jump to project, sheet or tab; actions (New project, Upload, Export). |
| The user menu (Manage users for admins, Change password, Sign out) has no help or shortcuts entry. There is no in-app route to the user guide. | P2 | Add "Keyboard shortcuts" and "Help / User guide" entries, and give the menu a hover tint on the name/avatar trigger. |
| The View-only badge is amber fill (warning tone) in the top bar. | P3 | Use a neutral outlined badge with an eye icon. View-only is not a warning. |
| The page-navigation progress bar (2px indeterminate) is good. | ok | Keep it. Add the same for tab switches inside a project. |

### 3.3 Projects list (empty, full, search, row menu, new project)
Shots: `a01-projects-empty-openmode`, `c01-projects-full`, `c03-projects-search-empty`, `c04-project-row-menu`, `c05/c06-new-project-*`, `q01-projects-loading`, `q02-projects-error`, `h03-projects-with-analyzing`, `m01-viewer-projects`.

| Issue | Sev | Fix |
|---|---|---|
| No approval or work status per project. The table shows Sheets, Review progress, Plan pipe and Updated, but not whether the takeoff is approved, changed since approval or still analyzing. | P1 | Add a Status column with badges (Analyzing · Needs review · Ready to approve · Approved · Changed since approval). Make it sortable and filterable (segmented: All / In progress / Approved). |
| "Plan pipe" with "+1 LF existing · +154 LF reference" on a second line in the numeric column. It is dense and the meaning is unclear. | P2 | One number: "Measured pipe". Put the breakdown in a tooltip. |
| Empty state (first run): a 3-step card, left-aligned at 2/3 width, with no page-header "New project" button. Good content, but the hierarchy is weak and the page looks half-empty. | P2 | Center the card, max-w 720, illustration or icon, primary CTA. Keep the header button visible too. |
| No client column filter and no grouping by client. Fine at 5 projects, weak at 50. | P3 | Later: a filter chip for the client. |
| Row menu has only Open / Delete. No Rename, Duplicate settings or Archive. | P3 | Add "Rename…" (inline edit exists on the project page), and consider Archive over Delete. |
| On a 500 error the list keeps showing skeleton rows for several seconds (query retries) before the error panel appears. | P2 | Show the error after the first retry fails (≤3 s), or show "Still trying…" text under the skeleton. |
| New project dialog: good copy and placeholder. The dialog re-centers when the error appears. | P3 | Fixed by the dialog top-anchoring above. |
| View-only users still see the row "…" menu (only Open). | P3 | Hide the menu when Open is the only item; the row is clickable. |

### 3.4 Project header and tabs
Shots: `d01`, `e01`, `f01`, `g01`, `i08-inline-rename`, `a05-project-404`.

| Issue | Sev | Fix |
|---|---|---|
| The KPI box (Sheets / Reviewed / Plan pipe) uses different definitions from the Takeoff tab (see #1). "Reviewed 1 of 4" vs "Sheets 7" invites the question "why 4?". | P0 | Label "Reviewed: 1 of 4 takeoff sheets". Rename "Plan pipe" to "Measured pipe" with the same definition as Takeoff, and add an info tooltip. |
| The pencil icons beside the name and the client are low-contrast and always visible, which adds noise. | P3 | Show on hover/focus only (keep keyboard access). |
| Inline rename turns the H1 into a large blue-outlined input with selected text. Fine, but there is no Save/Cancel hint. | P3 | Add a muted "Enter to save · Esc to cancel" below the field. |
| The tabs have no counts or status. Compare and Activity look equal to Sheets and Takeoff. | P2 | Badges: Sheets "2 need review", Takeoff a status dot (approved = green, changed = amber). |
| No approval state in the header. | P2 | A small status badge next to the client line. |
| Project 404: the breadcrumb shows a literal "Project" placeholder. The not-found content is left-aligned while the global 404 is centered. | P2 | Breadcrumb "Not found". Use the same centered NotFound layout. |
| "Updated 3 min ago" sits beside the client with the same weight. | P3 | Muted, separated by a dot. |

### 3.5 Sheets tab: documents, upload, analysis, cards
Shots: `d01-project-empty-sheets`, `h01-upload-progress`, `h02-analyzing-*`, `h05-duplicate-upload`, `h06-upload-wrong-type`, `e01-sheets`, `f01-sheets`, `g01-sheets`, `i01-other-sheets-full`, `i02-needs-review-filter`, `i03-sheet-card-menu`, `i04-edit-sheet-dialog`, `i05-card-warning-tooltip`, `i06-card-scale-tooltip`, `i07-delete-document-confirm`, `m02-viewer-sheets`, `q05-sheets-loading`, `q12-tooltip-mark-reviewed`.

| Issue | Sev | Fix |
|---|---|---|
| Sheet card thumbnails carry four overlays (type chip top-left, Reviewed top-right, scale chip bottom-left, warning count bottom-right). Scanned cards add "Traced from scan" and "(estimated)". It is busy and the drawing disappears. | P1 | Thumbnail: only the review state (corner check) and a warning dot. Move type and scale into the meta row below ("Plan · 1/4" = 1'-0""). |
| The title (ALL CAPS) and the sheet number sit in two boxed cells with a vertical divider, so the number reads like a button. | P2 | Number first in semibold (`P1.0`), title below in sentence case, muted. No divider. |
| The metrics row "20 pipes 15 fixtures 241 LF +1 (E) +94 ref" is jargon. | P1 | "241 LF · 20 pipes · 15 fixtures". Existing and reference go in a tooltip or a second muted line ("+94 LF shown for reference"). |
| Footer row: toggle "Include in takeoff", a check icon button with no visible label and a "…" menu. The check button's meaning is only discoverable via tooltip ("Reviewed. Click to undo."). | P1 | Replace it with a labelled pill button "Mark reviewed" / "✓ Reviewed" (toggle). Keep the toggle labelled. |
| The warning tooltip on a card lists 6 long bullets in a dark tooltip, including backend text "set it in the Layers panel" and "(0.50 pt solid #7a7a7a)". | P1 | A Popover titled "6 things to check on P1.0" with grouped, plain bullets and an "Open sheet" button. Backend copy fixed per §5. |
| Duplicate upload shown twice: an amber inline row ("Not uploaded … Upload anyway ×") and a toast ("Already in this project … Upload anyway"). | P1 | Inline row only (it persists and is contextual). Drop the toast. |
| Wrong file type toast: "notes.txt isn't a PDF, DXF or DWG file. Upload PDF, DXF or DWG drawings." is repetitive. | P3 | "notes.txt isn't a drawing. Upload a PDF, DXF or DWG." |
| Analyzing: a progress strip under the tabs (good) + an "Analyzing" badge with spinner on the document row + "Reading pages of …" + 7 grey skeleton cards. Three progress indicators for one job. | P2 | Keep the strip (file, step, %) and skeleton cards. Make the document badge static "Analyzing…" without a second spinner. Animate the progress bar width (200ms) and shimmer the skeletons. |
| Scanned project: an amber banner ("Scanned drawings…", 3 lines) + an info box ("Next: review each sheet…") + amber "(estimated)" on every scale chip + "Traced from scan" on every card. | P1 | One callout: "Scanned set: check every item and calibrate each sheet's scale" with "Learn more". Drop the per-card "Traced from scan" (the document row already says Scanned). |
| "Every takeoff sheet is reviewed" green callout with "View takeoff". Good, but it is visually louder than the content. | P3 | A slimmer success row (40px), or merge it into the tab header actions. |
| Segmented "All 7 / Plumbing 3 / Mechanical 0": a zero-count segment stays clickable. | P3 | Disable zero segments, or hide Mechanical when 0. |
| The "Needs review" toggle beside the segmented control. Two filter idioms side by side. | P3 | Make it a filter chip ("Needs review · 2") that matches the segmented style. |
| "Other sheets 4 sheets" is collapsed by default (good). The cards inside say "Not analyzed" in a chip. Riser diagram P2.1 is listed here but is **included in takeoff** and appears in the Takeoff sheet filter. | P1 | Exclude non-analyzed sheets from the takeoff sheet filter, or explain why a riser sheet is included (its levels feed vertical pipe). Show a "Feeds vertical pipe" chip. |
| View-only card footer reads "Included in takeoff" as plain text, while editors see a toggle. Good. | ok | Keep. |
| Sheet card menu: "Open in new tab / Edit sheet details… / Re-analyze sheet". Good. | ok | Add an icon for "Open in new tab" consistent with the others (it has one). |
| Edit sheet dialog: compact and clear. | ok | Keep. |
| At 1280 the 4-column grid becomes 3 columns full-bleed and cards get very wide (thumbnails 450px). | P2 | Container max-width and an auto-fill grid (§2). |

### 3.6 Takeoff tab
Shots: `d02-project-empty-takeoff`, `e02-takeoff(-full)`, `f02-takeoff(-full)`, `g02-takeoff`, `j01–j08`, `q03`, `q04`, `q08-changed-since-approval`, `m03-viewer-takeoff`, `h04-takeoff-while-analyzing`.

| Issue | Sev | Fix |
|---|---|---|
| The first viewport holds 4 export buttons, an approval panel, 4 KPI cards, a bar chart and an amber checklist, all at equal weight. The table starts below the fold at 1440 and 1280. | P1 | One summary header: status (Approved / Changed / Not approved), Approve/Re-approve, and **Export** as a split button (Excel default; menu: Client template, CSV lines, CSV items, Marked-up PDF, Print). Below it a single KPI strip and a collapsible "Things to check (6)". Bring the table up. |
| Five separate export controls (print icon, Marked-up PDF, CSV ▾, Export to client template, Export to Excel). | P1 | One primary "Export to Excel" + an "Export ▾" menu. The print icon goes into the menu. |
| Empty project: export buttons enabled, header "From 0 sheets, calculated just now". | P1 | Hide exports and the subtitle until there is a takeoff. The empty state then stands alone. |
| While analyzing, Takeoff shows a partial takeoff with no "analysis in progress" notice. | P2 | A slim info row: "Analysis is running; quantities will update." |
| "Pipe, with waste 705 LF / 641 LF measured + 10% waste" vs the header "Plan pipe 529 LF". 641 includes vertical risers and reference handling differs. | P0 | See #1. Add a breakdown line: "529 plan + 112 vertical = 641 measured · +10% waste". |
| The approval panel is a full-width green box when approved. It works, but it is the loudest element on the page. | P2 | A neutral card with a green status badge and the note. Green only on the badge. |
| The approval panel keeps saying "Approved" when "Include existing work" is toggled and the quantities shown (707 LF) differ from the approved ones (705 LF). | P2 | Show "Viewing with existing work. Approval covers new work only." when the filters differ from the approved state. |
| "Changed since approval — re-approve" (amber) works and the "See what changed" link is good. | ok | Make "Re-approve takeoff" the only primary button on the page in this state. |
| The "Things to check before exporting" bullets are long; each repeats sheet links inline, and the "Show all 6" link is a plain text button. | P2 | Group them by type with counts (Flagged items 30 · Unreviewed sheets 2 · Reference-only 2 · Existing 1 · Unsized 1). Expand per group. |
| Table: Description repeats the material ("2" Cast Iron No-Hub (CISPI 301)") **and** the Material column shows it again, wrapped onto 2 lines. Riser lines run to 2–3 lines ("— Sanitary / Waste — vertical (risers)" + basis). | P1 | Description = item ("2" pipe", "4" riser WS-1"). Material in its own column, single line, truncated with a tooltip. Basis as a muted second line only for vertical and coupling lines. |
| The eye "Show on drawing" icon sits between Description and Size and reads as part of the description. | P2 | Last column, appearing on row hover with a tooltip (keep it focusable). |
| Numeric columns (Qty, With waste, Sticks) have tabular figures (good) but mixed decimals (6.5, 8.0, 39.0) with no thousands separators on large values. | P3 | `formatNumber` with 1 dp for LF and integers for EA. |
| The bar chart "Measured pipe by system" is fine. The bars use system colors (allowed, since they are data). | ok | Add hover values and click-to-filter the table. |
| Withdraw approval confirm: good copy. | ok | Keep. |
| Approve dialog: the review-work warning is a long amber block that repeats the checks. | P2 | Summarize in one line ("30 flagged items and 2 unreviewed sheets") with a "View" link. |
| Takeoff error state is centered with a raw detail pill. | P2 | §2 error standard. |
| The CSV menu has good descriptive labels. | ok | Fold it into the Export menu. |

### 3.7 Compare tab
Shots: `d03-project-empty-compare`, `f05-compare(-full)`, `k01–k08`, `m05-viewer-compare`, `q07-compare-loading`.

| Issue | Sev | Fix |
|---|---|---|
| The header row has 6 controls (Check columns, Tolerances, Export, Comparison report (primary), delete, plus the selector and Upload another above it). | P1 | Selector + "Upload" on the page header. File row: primary "Comparison report", then "⋯" (Check columns, Tolerances, Export ▸, Delete). |
| 5 KPI cards with tiny secondary text ("Manual 1,445 LF · −55.6% · 0 of 22 rows match") wrapped to 2 lines; the Under/Over pills are amber for both. | P2 | 4 cards (Pipe, Fittings, Valves, Fixtures), each with ours vs manual as a mini bar plus the delta in red/green. "Rows within tolerance" becomes the page's headline metric. |
| "Pipe by system" truncates names ("Domestic Hot Wa…", "Domestic Cold …"). | P2 | 2-column list, full names, delta pill right-aligned. |
| Three lines of grey prose under the filters ("Fittings are compared by type…", "Valves…", "Hangers are not compared…"). | P2 | Collapse into one "How rows are compared ⓘ" popover. |
| Table "Where" column ("P1.1 · 2 rows") and the eye icon at the far right. Long rows. | P3 | Fine. Add a row hover tint and a sticky header. |
| Tolerances popover: clear. Segmented Auto/Compare/Leave out. | ok | Keep it, and add a one-line explanation for "Auto". |
| Check columns dialog: excellent. The column role selectors sit above the preview. | ok | Highlight the header row in the preview, and use a sticky first column on wide files. |
| Comparison report dialog: a nested scroll inside the dialog plus a page-in-page look. | P2 | Full-screen sheet (Radix Dialog at 95vw/95vh) with a sticky footer. |
| Acceptance checklist: good table. "Not met" red pills dominate. | P3 | Fine for validation. Add a summary line on top ("2 met · 6 not met · 2 to confirm"). |
| Empty state: the dropzone and the "What gets compared" card have unequal heights. | P3 | Match heights or stack. |
| The selector shows the benchmark name without the file extension; the file row shows the same. Fine. In the upload toast the name differs. | P3 | Same display name everywhere. |

### 3.8 Activity tab
Shots: `d04-project-empty-activity`, `f03-activity`, `q13-activity-filter`.

| Issue | Sev | Fix |
|---|---|---|
| Every entry has a bordered detail box (key/value table). 3–4 entries fill a viewport, which is heavy to scan. | P1 | Compact timeline: one line per event (icon, sentence, actor, time) with the details collapsed behind "Details ▸". Show before → after inline when short ("Size 1-1/4" → 3""). |
| Undo creates "Deleted …" + "Restored …" pairs that read as noise. | P3 | Collapse pairs that cancel within a minute ("Deleted and restored by Erin"). |
| The filters are three selects on the right; they work. | ok | Add filter chips that show the active filters, plus "Clear". |
| Day grouping header ("Today") is good. | ok | Make it sticky while scrolling. |

### 3.9 Settings tab
Shots: `e04/f04/g04-settings(-full)`, `crop-settings-*`, `m04-viewer-settings`, `q06-settings-loading`.

| Issue | Sev | Fix |
|---|---|---|
| A very long single page (7 sections, ~3,500px) with no section navigation. | P1 | Sticky left sub-nav (Takeoff defaults · Materials · Materials from specs · Vertical pipe · Couplings · Excel template · Pricing · AI assist) with scroll-spy, or split into sub-tabs. |
| Two save models: Takeoff defaults and Materials save via a sticky "Save changes" bar; Specs, Template, Vertical pipe and Couplings save instantly. Users cannot tell which is which. | P1 | Make everything autosave with a debounce and an inline "Saved ✓" per section, plus Undo. Or keep the explicit bar and label instant sections "Changes save automatically". |
| The AI assist notice exposes env vars ("LLM_DISABLED", "ANTHROPIC_API_KEY"); see `settings/settingsModel.ts:150-160`. | P1 | Estimators: "AI assist is turned off for this workspace. An administrator can turn it on." Admins: the technical detail behind "Details". |
| The Materials table is 15 rows of selects and inputs, all with full chrome. Very heavy. | P2 | Read-mode rows (text) that become inputs on hover/focus/edit, or quieter `bg-transparent` inputs with a border only on hover. |
| Materials from specifications: the material input truncates ("Black Steel Sch 40 (ASTM A5"); the source column has 2-line muted text. | P2 | A wider material column, the source as a link with the paragraph in a popover. |
| Couplings: keyword inputs truncate mid-word ("…CISPI, CAST IRO"). Stick-length inputs show the placeholder "material" inside an "ft" field, which is confusing. | P2 | Tag-style chips for keywords; placeholder "—" with helper text "uses the material's stick length". |
| Vertical pipe: good content. "Floor elevations entered here (they win over the drawings)". | P3 | "Your floor elevations (override the drawings)". |
| The Excel template section is excellent: preview and mapping. The line "108 lines go to Material Takeoff, rows 8–115. The form has room for 21, so 87 rows are added above row 29…" is technical. | P3 | "108 lines will be written. Your form has 21 blank rows; 87 more are inserted above the totals." |
| Section label column (left, 1/4 width) + content card (right). Good pattern, but the left descriptions are long. | P3 | Keep the descriptions to ≤2 lines and move the detail into helper text. |
| View-only: a bordered info box at the top and disabled inputs. Good. | ok | Use a neutral Callout (§2). |

### 3.10 Admin: Users
Shots: `l01-users(-full)`, `l02-add-user`, `l03-temp-password`, `l04-user-row-menu`, `l05-role-select`, `m06-viewer-admin-denied`.

| Issue | Sev | Fix |
|---|---|---|
| The three role-description cards take a full row above the table on every visit. | P2 | Put them in a "Roles ⓘ" popover beside the Role column header, or show them only when there are fewer than 3 users. |
| The role select is an inline full-size select in every row; the current admin row shows plain text, so the column misaligns. | P2 | Show the role as text with a hover edit affordance, or use borderless selects. |
| The "Account changes" log repeats full detail boxes per event (same issue as Activity). | P2 | Use the same compact timeline as Activity. Show the last 5 with "Show all". |
| "4 active users" subtitle + description: two lines of muted text. | P3 | One line. |
| The temporary-password dialog is good (monospace, Copy, guidance). | ok | Add a "Copy sign-in instructions" button (URL + email + password). |
| The access-denied page is centered with an icon. | ok | Add a "Back to projects" button. |

### 3.11 Sheet viewer
Shots: `n00–n16`, `o01–o17`, `p01–p12`, `a06-viewer-missing-sheet`.

**Header**

| Issue | Sev | Fix |
|---|---|---|
| Header actions: "Needs review 4 ›" (amber pill), the scale chip, "Mark sheet reviewed" and "Re-analyze ▾" all have similar weight; "Mark sheet reviewed" is a ghost button. | P1 | When the queue is empty, make "Mark sheet reviewed" the primary (filled) button. Move Re-analyze into a "⋯" menu (it is rare and risky). |
| The scale chip ignores per-view warnings (known leftover, §5). | P0 | See §5. |
| The sheet title is ALL CAPS beside the number. The prev/next chevrons are tiny. | P2 | Title case, tooltips with the target sheet number, and a sheet switcher popover with thumbnails. |
| Riser diagram (P2.1): an amber "Set scale" chip + "No scale / Not set" + "Pipe lengths can't be measured until the scale is set" + "This sheet has too little drawn linework to analyze automatically. Take it off with the manual tools." All wrong for an NTS riser sheet. | P1 | Recognize riser/detail sheets: chip "Not to scale" (neutral), copy "Riser diagram: vertical pipe is counted from the plans' riser notes and floor elevations (Settings › Vertical pipe)". Backend: `orchestrator.py:83` / `pipe_network.py:142` should not emit the "too little linework" warning for riser/detail sheet types. |

**Toolbar, canvas, floating chrome**

| Issue | Sev | Fix |
|---|---|---|
| Tool rail icons are 20px outline glyphs with no labels. The fixture icon (plus-in-square) and fitting icon (circle-dot) are hard to tell apart, and calibrate vs measure look similar. | P2 | Distinct glyphs (fixture: toilet/sink pictogram; fitting: elbow), group separators with tooltips showing the key, and an active-tool label in the hint bar (already present). |
| The tool hint bar floats at the top center. With Draw pipe it carries the "Unclassified Pipe" system chip as the default. | P1 | Default new pipe to the last-used system/size, or the most common on the sheet. "Unclassified" is an error state, not a default. |
| The zoom bar has a sun icon for "Dim drawing" (non-obvious) and no fit-to-width option. | P3 | Contrast icon + tooltip. |
| Hovering over pipes shows no tooltip in the capture (o16). Hover feedback relies on stroke highlight only. | P3 | A subtle hover halo plus a delayed (400ms) mini tooltip "4" SAN · 28'-0"". |
| Measure tool result label "41'-3"" floats as a dark chip, and the line is black. | P3 | Use the accent color for measurement lines and a white label with a border (matches the design system). |
| Drawing pipe: the draft label "18'-7" total 51'-10"" has no breathing room. | P3 | Padding 4/6px, rounded, a background matching other canvas labels. |
| First-run hints card overlaps the drawing bottom-left, with "Got it". | P3 | Good content. Anchor it to the tool rail as a popover, with a step counter. |

**Inspector (right panel)**

| Issue | Sev | Fix |
|---|---|---|
| With nothing selected, the top shows up to 6 amber warnings (each 2–3 lines) before Scale. On P1.0 the warning list is ~370px tall. | P1 | Collapse into "6 things to check ▸" with the first item visible. The review queue already covers item-level flags. |
| Warning text exposes backend internals: "(0.50 pt solid #7a7a7a)", "set it in the Layers panel" (the panel is called **Line styles**). | P1 | Backend copy (§5). Describe the line in plain words ("thin grey solid line") with a "Show lines" action that opens Line styles filtered to it. |
| Systems panel: "Click to show or hide" aside; the totals include reference-only pipe (§5). Vent shows "2 items" when no length, a different format. | P0 | Exclude reference (show "+N ref"), and use one format (length, or "N items" muted). |
| Item inspector: the "Shown for reference, counted on P1.1" info box + the "Needs review / No size." amber box are two stacked callouts. The reference text repeats the sheet-level warning verbatim. | P2 | One compact line under the title ("Reference only, counted on P1.1 ↗"), and the review reason as a single amber line. |
| System chips: 4-column grid truncates "STORM" to "STO…". 13 chips + "Unclassified" for every pipe is heavy. | P2 | 3-column, or show the top 6 used on this sheet + "More ▾". Use the display code (`STM`). Never truncate. |
| "Existing pipe is left out of purchase totals by default." ("purchase totals" is not used anywhere else). | P2 | "Existing work is left out of the takeoff unless you include it." (`ItemInspector.tsx:150,225`, `MultiInspector.tsx:148`) |
| Review section: "Status Detected · Source Detected automatically · Confidence 61%". Three rows for one fact. | P3 | "Detected automatically · 61% confidence" on one line. |
| The sticky footer "Mark verified ↵" + bin is a good pattern. With multi-select "Verify 79" + "Delete". Good. | ok | Show "Verify 79" only for unverified items; the count already does this. |
| Multi-select (Ctrl+A) selects reference-only items too (85 selected incl. reference). | P2 | Exclude reference-only items from select-all, or say "incl. 9 reference-only". |
| ScaleCard shows view scales without source or warning (known leftover, §5). View names truncate ("ENLARGED RESTROOM PLAN - LE…"). | P0 | See §5. |
| Scanned ScaleCard: "Estimated from lettering size … noted as "1/4" = 1'-0""". The nested quotes around inch marks read badly, and the same warning shows in the popover and the card. | P2 | "Printed scale: 1/4" = 1'-0"" on its own row. Show the warning once. |

**Items table**

| Issue | Sev | Fix |
|---|---|---|
| Reference-only rows are dimmed with a hollow circle and no legend. | P2 | Tooltip on the circle ("Shown for reference, counted on P1.1") and a filter chip "Hide reference". |
| "Confidence 95%" on every row is noise for estimators. | P2 | Show confidence only when < 80% (amber), or hide the column by default. |
| Status pills (Detected/Verified) on every row. | P3 | A dot only, with the pill on hover. |
| The table header uses sort chevrons on every column (busy). | P3 | Show the sort icon on hover and for the active sort only. |
| The table opens to 40% of the viewport height and squeezes the drawing at 1280×800 (the drawing gets ~330px). | P2 | Default to 280px, resizable with a drag handle, remembered per user. |

**Dialogs, banners, states**

| Issue | Sev | Fix |
|---|---|---|
| Count by example dialog: close × focused on open, thumbnail preview tiny, "Find matches" disabled until a type is chosen (good). | P3 | Focus the type select. Show a larger symbol preview (96px). |
| Calibrate dialog: clear. The "Apply to" segmented control holds a long quoted view name. | P3 | "This view only" with the view name as helper text. |
| Keyboard shortcuts dialog: excellent. | ok | Also open it from the user menu. |
| Re-analyze menu: good descriptions, destructive item in red. | ok | Keep it (moved to the ⋯ menu). |
| Scanned banner: a full-width amber 2-line banner above the drawing that repeats the Sheets-tab scanned callout. | P2 | One line plus "Details", dismissible per sheet. |
| Highlight bar ("Showing 3 items from the takeoff · … Zoom to them · Back to takeoff ×"): good. | ok | Keep. Animate it in (slide-down 150ms). |
| Delete → toast with Undo: works, but the toast sits bottom-right over the inspector footer. | P2 | Toasts bottom-center in the viewer (above the items table), or bottom-left over the canvas. |
| Viewer error: a top bar with only "← Sheets", centered error with "Internal server error" in a grey pill. | P1 | "This sheet couldn't be opened" + human text + Retry + Back to sheets, with the raw detail collapsed. Keep sheet navigation. |
| Missing sheet: centered vertically (other 404s are top-aligned). | P3 | Same layout as NotFound. |
| View-only viewer: the tool rail shows only Select / Pan / Measure, with a "View only" badge in the header; the inspector shows disabled controls (greyed chips, disabled select). | P2 | In view-only, show values as text instead of disabled controls. Disabled controls look broken. |

### 3.12 Toasts, menus, tooltips, popovers
Shots: `j07-export-toast`, `h05`, `h06`, `o17-delete-undo-toast`, `c02`, `c04`, `i03`, `j01`, `k04`, `l04`, `i05`, `q12`.

| Issue | Sev | Fix |
|---|---|---|
| Toasts animate in but vanish on dismiss; they stack bottom-right with full borders and an icon. They sit over the content in the viewer. | P2 | `sonner` (MIT) or the current store with exit animation, stacking and swipe; bottom-right for app pages and bottom-center in the viewer. |
| Menus are good (icons, destructive in red, separators). Item height ~32px, consistent. | ok | Add keyboard shortcuts on the right where they exist (e.g., "Re-analyze", "Delete ⌫"). |
| Dark tooltips are used for long content (sheet card warnings). | P1 | §2: short tooltips only. |
| Popovers (scale, tolerances, sheet filter) look consistent. | ok | Add exit animation. |

### 3.13 Loading, errors, 404
Shots: `q01–q07`, `a04-404`, `a05`, `a06`, `p10-viewer-error`, `q10-server-unreachable`, `n00-viewer-loading`.

| Issue | Sev | Fix |
|---|---|---|
| The 404 copy "The link may be out of date, or the project was deleted." is used for every unknown URL. | P3 | Generic: "This page doesn't exist." Project-specific variant on project routes. |
| Error panels show the raw API `detail` in a grey pill under the title. | P2 | §2 error standard. |
| Server offline: a red dot "Server offline" in the top bar (good), but the page keeps stale data with no banner. | P2 | A slim top banner "Can't reach the server. Changes won't save until it's back." with auto-retry. |
| Viewer loading is a spinner on a blank canvas. | P3 | A skeleton of the 3-pane layout, with the sheet thumbnail blurred in as a placeholder. |

---

## 4. Copy, vocabulary and jargon

### 4.1 Terms to standardize

| Today (varies) | Use |
|---|---|
| Plan pipe / Measured pipe / Pipe, with waste / LF new | **Measured pipe** (new work, plan + vertical) and **With waste** |
| (E) / existing / Existing work | **Existing** (badge "Existing"); "(E)" only inside drawing labels |
| ref / reference / reference-only areas / Shown for reference | **Reference only** ("counted on P1.1") |
| Unclassified Pipe / Unclassified / Unknown system | **No system** (an action: "Set system") |
| Layers panel / Line styles | **Line styles** |
| purchase totals / totals / takeoff | **takeoff** |
| Detected / Detected automatically / Auto | **Detected** |
| Re-analyze / Retry analysis / Analyze again | **Re-analyze** (Retry only for failed jobs) |
| Manual takeoff / benchmark / estimator's spreadsheet | **Manual takeoff** |

### 4.2 Strings to rewrite (examples)

| Where | Today | Proposed |
|---|---|---|
| Settings › AI assist (`settingsModel.ts:150-160`) | "AI assist is turned off on this server (LLM_DISABLED)…" | "AI assist is off for this workspace. An administrator can turn it on." (env vars only for admins, behind "Details") |
| Backend pipe-style warning (`pipe_network.py:1846`) | "1 VENT label sits on a line style that was not recognized as pipe (0.50 pt solid #7a7a7a). If it is piping, set it in the Layers panel." | "A VENT label is on a line that wasn't read as pipe. If it's pipe, set its line style to Vent in Line styles." |
| Backend (`pipe_network.py:244,249`) | "Mark the pipe layers in the Layers panel" | "Set the pipe line styles in Line styles" |
| Sheet card metrics (`SheetCard.tsx:151,162`) | "241 LF +1 (E) +94 ref" | "241 LF" (tooltip: "+1 LF existing, +94 LF shown for reference") |
| Takeoff subtitle (`TakeoffTab.tsx:104`) | "From 0 sheets, calculated just now" | hidden when empty; otherwise "4 sheets · updated just now" |
| Item inspector (`ItemInspector.tsx:150,225`) | "Existing pipe is left out of purchase totals by default." | "Existing work is left out of the takeoff unless you include it." |
| Riser sheet (`orchestrator.py:83`) | "This sheet has too little drawn linework to analyze automatically." | riser/detail: "Riser diagram: vertical pipe is counted from the plans." |
| Wrong file type toast | "notes.txt isn't a PDF, DXF or DWG file. Upload PDF, DXF or DWG drawings." | "notes.txt isn't a drawing. Upload a PDF, DXF or DWG." |
| ScaleCard (`ScaleCard.tsx:92`) | `, noted as "1/4" = 1'-0""` | separate row: "Printed: 1/4" = 1'-0"" |

---

## 5. Known leftovers (verified in code)

1. **Scale chip ignores per-view warnings.** `scaleNeedsAttention()` in
   `frontend/src/features/viewer/lib/measure.ts:136` only checks `sheet.scale` (`warning` or
   no scale). A view with a numeric scale and a `warning` (half-size suspicion, measured ≠
   noted) that is not `calibrated` leaves the chip neutral. **Fix:** `warn = sheetWarn ||
   sheet.views.some(v => v.scale.warning && v.scale.source !== 'calibrated' && !v.scale.nts)`.
   Use the same rule for the sheet card scale chip and update the chip's aria-label.
2. **ScaleCard does not show the source or warning per view.**
   `frontend/src/features/viewer/inspector/ScaleCard.tsx:38,103-110` lists
   `viewsWithScale` with name + scale text only, and only when there are more than one. **Fix:**
   for every view, show name, scale, source label ("Read from the drawing / Measured /
   Estimated / Set by you / Not to scale") and an amber warning line when `v.scale.warning`,
   with per-view "Calibrate this view". Also show it when there is a single view with a
   warning that differs from the sheet's. Do not truncate view names (two-line clamp).
3. **`TakeoffSummary.couplings` missing from the TS type.** The backend
   `backend/app/schemas.py:443` has `couplings: int = 0`. `frontend/src/api/types.ts:648-655`
   `TakeoffSummary` lacks it. **Fix:** add `couplings: number;` and show couplings in the
   Takeoff KPI ("Fittings 94 · Couplings 95"), since they are a separate line category.
4. **Viewer Systems panel totals include reference-only pipe.** `systemRows()` in
   `frontend/src/features/viewer/inspector/SheetPanel.tsx:41-60` sums every pipe's
   `length_ft` (existing split out, reference not). On P1.0 of the extended set, Vent shows
   9'-10" even though that run is reference-only. **Fix:** use the shared uncounted-view
   rule (`lib/referenceViews.ts`, as the Items tab and marked PDF now do). Keep counted
   length as the figure and show reference as a muted "+N ref" (or in the tooltip).
5. **Backend warning text says "Layers panel".** The UI calls it **Line styles**.
   Occurrences: `backend/app/pipeline/pipe_network.py:244`, `:249`, `:1846` (user-facing),
   plus comments in `pipe_styles.py:5` and `raster_extract.py:1317`. **Fix:** rewrite as in
   §4.2 and update any backend tests that assert the string.
6. **Guide screenshots are outdated.** `docs/screenshots/*` and `docs/screenshots/guide/*`
   were last regenerated on 2026-10-21 14:01, before the later UI changes (reference-only
   views, line styles, review reasons, approval panel). **Fix:** after the polish pass,
   re-run `node frontend/scripts/screenshots.js` (README set) and `--guide` against a
   throwaway install, then quantize to 256 colors as the script header says.

---

## 6. Motion and interaction spec (proposal for Foundation)

| Element | Enter | Exit | Notes |
|---|---|---|---|
| Dialog | overlay fade 150ms; content scale .98→1 + fade 160ms `cubic-bezier(.2,0,0,1)` | 100ms fade + scale .98 | Top-anchored at 12vh so validation never re-centers |
| Popover / dropdown / select | 120ms fade + 4px slide from the trigger side | 80ms fade | Radix `data-side` |
| Tooltip | 100ms fade after 400ms delay (0 when moving between tooltips) | 60ms | |
| Toast | slide-up 8px + fade 180ms; stack shifts 200ms | slide-right + fade 150ms | swipe to dismiss |
| Tabs (NavTabs, segmented) | underline / thumb slides 200ms | none | shared layout animation |
| Collapsible sections | height + fade 200ms | 160ms | sheet groups, correction effort, checks |
| Inspector content swap | 120ms crossfade + 4px rise | none | on selection change |
| Items table open/close | height 200ms | 160ms | |
| Skeleton → content | 150ms crossfade | none | skeleton shimmer 1.4s |
| Progress bars | width 300ms ease-out | none | upload, analysis |
| Hover (rows, cards, buttons) | bg/border 100ms | 100ms | cards: border-strong + shadow-sm |
| Number changes (KPIs) | 300ms count tween (optional) | none | only on user-initiated recalculation |

Keep `prefers-reduced-motion` (already global in `index.css`). Prefer CSS and
`tailwindcss-animate` (MIT). Bring in `framer-motion`/`motion` only for layout animations
(tab underline, list reordering), lazy-loaded with the viewer to keep the main bundle small.

---

## 7. Accessibility notes

| Issue | Sev | Fix |
|---|---|---|
| Amber text on amber-subtle (warning-fg #92400E on #FFFBEB) passes AA, but `text-warning` (#B45309) used for 13px text on white is borderline (4.6:1). | P3 | Keep `warning-fg` for text and `warning` for icons only. |
| `text-ink-faint` placeholders (#94A3B8) on white are 2.6:1. | P2 | Use `ink-subtle` (#64748B, 4.8:1) for placeholders. |
| System chips use color dots as the only distinction in some legends (bar chart, Systems panel). | P3 | The name is always present (ok). Add the line-style pattern for color-blind users in the viewer legend. |
| The icon-only check button on sheet cards relies on its tooltip for meaning. | P2 | Visible label (§3.5). |
| The close button receives initial focus in several dialogs (§2). | P2 | Initial focus on the first field. |
| Raw hex colors in the viewer (`ViewerHeader.tsx` `bg-[#D97706]`, `HoverTooltip.tsx` `#FCD34D/#F59E0B`, `ItemsTable.tsx`). | P3 | Tokens (`warning`, a `review` token). |
| 223 uses of odd spacing steps (`gap-3`, `py-3`, `px-3`, `gap-1.5`) against the stated 8px grid. Not wrong, but rhythm varies between screens (CompareTab 16, ItemInspector 10, TakeoffTab 9). | P3 | Allow a 4px base, and standardize section padding (16/24) and stack gaps (8/12/16). |

---

## 8. Libraries (all permissive) worth adopting

- `@fontsource-variable/inter` (OFL): self-hosted Inter. Removes the Google Fonts request in
  `index.html`, works offline, and gives the variable weight and the `cv11`/`ss03` features
  already set in CSS.
- `tailwindcss-animate` (MIT): enter/exit utilities for the Radix `data-state` attributes.
- `sonner` (MIT): toasts with stacking, exit animations, promise toasts for exports and
  uploads.
- `cmdk` (MIT): a ⌘K palette for projects, sheets and actions.
- `motion` / `framer-motion` (MIT), optional: shared-layout tab underline and inspector
  transitions. Lazy-load it.

---

## 9. Screenshot index

The shots were kept in the auditor's working directory, outside the repository (they are not
part of the handover), each as `<name>@1440.png` and `<name>@1280.png` (2× density). Full-page
variants end in `-full@1440.png`, and `cs*.png` / `contact-q.png` are contact sheets.

| Prefix | States |
|---|---|
| a01–a06 | empty install (open mode), first-run setup + validation, 404, project 404, missing sheet |
| b01–b03 | sign-in, sign-in error, choose password (temporary) |
| c01–c08 | projects list full, user menu, search empty, row menu, new project + validation, change password |
| d01–d04 | empty project: sheets (dropzone), takeoff, compare, activity |
| e01–e05 | set_basic project (approved): sheets, takeoff, activity, settings, compare |
| f01–f05 | set_extended project: sheets, takeoff (approved), activity, settings, compare with benchmark |
| g01–g05 | scanned set_raster project: sheets, takeoff, activity, settings, compare |
| h01–h06 | upload progress, analyzing ×4, projects with analyzing, takeoff while analyzing, duplicate upload, wrong type |
| i01–i08 | other sheets, needs-review filter, card menu, edit sheet dialog, warning tooltip, scale tooltip, delete document, inline rename |
| j01–j08 | CSV menu, sheet filter, withdraw confirm, checks expanded, include existing, show-on-drawing tooltip, export toast, approve dialog |
| k01–k08 | benchmark select, column mapping, tolerances, export menu, comparison report, delete benchmark, acceptance + correction effort, missing filter |
| l01–l06 | users, add user, temporary password, row menu, role select, admin user menu |
| m01–m06 | view-only: projects, sheets, takeoff, settings, compare, users denied |
| n00–n16 | viewer loading, first-run hints, overview, scale popover, zoomed, review queue ×2, items table, fitting/fixture selected, filter, multi-selection, sheet panel scrolled |
| o01–o17 | each tool active (pan, pipe, drawing, fixture picker, fitting picker, count by example + dialog, calibrate + dialog, measure), shortcuts, re-analyze menu, toolbar tooltip, canvas hover, delete + undo toast |
| p01–p12 | enlarged plan, reference plan, riser diagram (NTS), specs sheet, highlight bar, scanned viewer + scale popover + review item, basic P1.0A, viewer error, view-only viewer + item |
| q01–q13 | projects loading/error, takeoff loading/error, sheets/settings/compare loading, changed since approval, after creating a project, server unreachable, session expired, mark-reviewed tooltip, activity filter |
