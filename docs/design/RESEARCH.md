# Design research: what makes Stripe, Ramp and Apple feel enterprise-grade

Study for the Estimator polish pass (October 2026). The goal is concrete, implementable patterns
for a data-heavy B2B web app: a drawing viewer, data tables and forms. Every recommendation is
mapped to our stack (React, Tailwind tokens in `frontend/tailwind.config.ts` and
`frontend/src/index.css`, Radix primitives, lucide icons).

**Sources.** Read directly, not from memory:

- Apple Human Interface Guidelines, from the HIG's own page data: Layout, Typography, Color,
  Dark Mode, Accessibility, Motion, Feedback, Loading, Progress indicators, Writing, Alerts,
  Sheets, Popovers, Panels, Split views, Sidebars, Toolbars, Keyboards.
- Stripe: the Stripe Apps design guidelines, which are the public specification of Dashboard
  patterns. That covers Design, Style (tokens), Patterns, Full-page apps, Empty state, Loading,
  Communicating state, Action buttons, Filter controls and DataTable. Also the Dashboard basics
  and Search docs, the "Designing accessible color systems" post, and the October 2020 Dashboard
  update post.
- Ramp: product pages (ramp.com, /accounts-payable, /expense-management) and their dashboard
  imagery, plus the Ramp Builders engineering blog. Ramp publishes very little written design
  guidance. What is credited to Ramp below comes from their shipped UI and its measured CSS.
- **Measurements.** Headless Chrome at 1440x900 and 2x on stripe.com/billing, stripe.com,
  docs.stripe.com, ramp.com, developer.apple.com/design and apple.com/macbook-pro. A script read
  the computed styles of every visible element: font sizes and weights, tracking, colors, radii,
  borders, shadows, and transition durations and easings. Results are in the Appendix.

The public pages studied for the patterns below are cited by name and address. No captures of
them are kept in this repository; open the pages to see the patterns:

| Reference | Page | Shows |
| --- | --- | --- |
| Stripe docs layout | Stripe Docs, "Accept a payment" (https://docs.stripe.com/payments/accept-a-payment) | Docs app shell: top bar with `/` search hint, product tabs, left section nav, breadcrumb, sentence-case headings, segmented control, "On this page" rail |
| Stripe table | Product illustrations on stripe.com and Stripe Billing (https://stripe.com, https://stripe.com/billing) | Dashboard-style table: quiet 12-13px medium headers, unit in the header ("Payment balance (USD)"), hairline row dividers, no zebra striping, no vertical rules |
| Stripe confirmation | Product illustrations on Stripe Billing (https://stripe.com/billing) | A form card with an elevated success confirmation ("Subscription created") layered over it |
| Ramp bill cards | Ramp Accounts Payable (https://ramp.com/accounts-payable) | Bill cards: small grey label above each value ("Total amt", "Due date"), right-aligned numbers, one high-contrast batch action ("Release all") |
| Apple HIG sidebar | Apple Human Interface Guidelines (https://developer.apple.com/design/human-interface-guidelines/) | Site shell: filter field at the top of the sidebar, two-level disclosure, monochrome icons, the current item marked by weight and not by color |

---

## 1. The common thread

All three brands get the same five things right. Everything else in this document follows from
them.

1. **Quiet chrome, loud content.** Apple's guidance is to differentiate controls from content and
   to use color "sparingly". Its HIG calls for a monochromatic appearance for toolbars over
   visually rich content. Stripe deliberately limits the colors an app may use in the Dashboard
   "because color contrast is an important aspect of accessible UI." Ramp's site uses one font
   weight (400) for every text element we sampled. It builds hierarchy only from size and from a
   60% ink color.
2. **One meaning per color.** Apple: "Avoid using the same color to mean different things." The
   accent means *interactive or selected*. Red means *destructive or failed*. Nothing else
   borrows those colors.
3. **Numbers are first-class.** Stripe sets tabular figures (`tnum`) on its numbers. Ramp puts
   right-aligned values under small labels. Stripe puts units in column headers
   ("Volume (USD)"), not in every cell.
4. **Motion is short and functional.** Apple: "Add motion purposefully … Don't add motion for
   the sake of adding motion." Also: "generally avoid adding motion to UI interactions that
   occur frequently", and "Let people cancel motion." Measured durations on all three sites fall
   between 100 and 320 ms.
5. **The words are plain.** Use sentence case, verbs on buttons, and no "we" or "oops". Name the
   empty state, then offer the action that fixes it: "No customers yet." followed by
   "Add customer".

---

## 2. Layout and navigation

**What they do**

- **Stripe Dashboard:** a left sidebar with about 15 top-level sections, plus Shortcuts (pinned
  and recent pages). Full-page views use a fixed anatomy:
  - A **page header** with the title, an optional **single primary page action**, and Settings.
  - **Tabs** that are routes (`/:tabId`), so they are bookmarkable and Back works.
  - List pages with a DataTable where clicking a row opens a **detail page**. A detail page has
    **breadcrumbs** (the tab bar disappears there), a two-column layout (primary content, plus a
    narrower secondary column of details), and page-level actions.
  - Create and edit flows use a **drawer** (FocusView) over the current page.
- **Stripe action buttons:** "Place action buttons in the header to make sure they're visible
  to users, even when content flows off-screen."
- **Stripe docs shell** (Stripe Docs, "Accept a payment"): a 64px top bar with search showing a `/` key
  hint, product tabs, a left section nav with uppercase group labels, a breadcrumb above the H1,
  and a right "On this page" rail.
- **Apple, on sidebars and tabs:** "Consider using a tab bar first" when there are few areas. In
  a sidebar, show "no more than two levels of hierarchy". Avoid "putting critical information
  or actions at the bottom of a sidebar".
- **Apple, on toolbars:** "Don't title windows with your app name". Keep a toolbar title under
  15 characters. Prefer the standard Back and Close symbols to text.
- **Apple, on split views:** "Prefer the thin divider style" (1 pt). "Persistently highlight the
  current selection". Let people hide panes, and "provide multiple ways to reveal hidden panes
  … including a keyboard shortcut". Set sensible minimum and maximum pane sizes.
- **Apple, on panels:** an **inspector** "displays the details of the currently selected item,
  automatically updating its contents when the item changes". Prefer simple adjustment controls
  in a panel.
- **Apple, on hierarchy:** "Align elements to make them easier to scan, and use indentation to
  convey hierarchy". Group related items with negative space, container shapes or separators.
  "Use progressive disclosure".

**For Estimator**

- **Keep the top bar and drop the idea of a sidebar.** We have two top-level areas (Projects and,
  for admins, Users). Both Apple ("tab bar first") and Stripe's own reasoning (a sidebar pays
  off at around 15 sections) say a sidebar would be empty chrome. The top bar is 48px: product
  name, then the breadcrumb, then (right) global search or the command palette trigger, health,
  and the user menu.
- **Project page = Stripe full-page anatomy.**
  - Header: title with inline edit, client and "Updated …" meta, and one primary action at the
    right that depends on the tab: Sheets → "Add drawings", Takeoff → "Export to Excel".
  - Tabs: Sheets · Takeoff · Compare · Activity · Settings. They are already routes; keep it
    that way.
  - The KPI strip lives in the header, not in each tab.
- **Viewer = a full-screen workspace (split view).**
  - Toolbar on the left, drawing in the center, inspector on the right, item table at the
    bottom.
  - Use 1px dividers, resizable panes with minimum and maximum widths, and collapse shortcuts.
    For example, `[` hides the inspector and `\` hides the table. Remember pane sizes per user
    in localStorage.
  - The inspector shows **the current selection**: one item, several items, or the sheet when
    nothing is selected. It never opens a modal to edit an item.
- **Breadcrumbs only where depth exists:** Projects › Project › Sheet. A breadcrumb replaces a
  separate Back button, except in the viewer, where "← Sheets" is the escape hatch.
- **Content width.** Stripe and Apple center content at about 1080-1200px with 32px or more of
  gutter. Our tables are wide, so cap ordinary pages at `max-w-[1280px]` with 32px gutters and
  let the viewer and wide tables use the full width.

## 3. Information density

- Stripe's docs body text is 14px with a 20px line height. Small UI text is 13/19. Captions and
  labels are 12/16. Apple's macOS body text is **13 pt** with a 16 pt line, its minimum is 10 pt,
  and its headline style is 13 pt bold. Desktop B2B density sits at **13-14px**, not the 16px
  used on marketing pages.
- Ramp's metadata is stacked: an 11-12px grey label above a 14px value, right-aligned
  (Ramp Accounts Payable page). This is the densest legible way to show "label: number" pairs.
- **For Estimator:**
  - 14px is the default body size (it already is).
  - **13px** for table cells, inspector fields and secondary meta.
  - 12px for labels, column headers and captions.
  - 11px only for badges and `Kbd`.
  - Rows: **40px** default, **32px** dense (viewer item table, Activity).
  - Use the label-over-value stack for KPI tiles and for the inspector's read-only facts:
    length, size, system, confidence.

## 4. Typography

**Measured** (see the Appendix):

| | Body | Small / UI | Label | Headings | Weights used | Tracking |
| --- | --- | --- | --- | --- | --- | --- |
| Stripe docs (app-like) | 14/20 | 13/19 | 12/16 | H1 32/40 700, H2 24/32 400, H3 16/24 600 | 400, 500, 600 (700 for H1) | normal |
| Stripe marketing | 16/22.4 300 | 14/19.6 | 12/16.8 | 32/35 300, -0.02em | 300, 400 | -0.02em at 32px, -0.01em at 22px |
| Ramp | 16/22-24 | 14/20 | 13/19 | 64/64, 48/50, 28/32, 24/28 | **400 only** | -0.01em at 48px and up |
| Apple HIG site | 17/25 | 14/20 | 12/16 | 48/52 700, 28/32 600, 24/28 600 | 400, 600 | -0.022em at 17px, -0.01em at 12px |
| Apple macOS text styles | Body 13/16 | Callout 12/15 | Subheadline 11/14 | Large title 26/32, Title 1 22/26, Title 2 17/22, Headline 13/16 bold | Regular, Bold | system-managed |

**Rules we adopt**

- **One family (Inter).** Apple: "Minimize the number of typefaces you use". Monospace is only
  for IDs and code.
- **Weights 400, 500 and 600 only.** Apple: "avoid light font weights". No 700 in UI chrome.
  Headings are 600, labels and table headers are 500, body text is 400.
- **Scale.** Keep the tokens and fix their roles:
  - 24/32 600: page title. Today's 30px `4xl` reads as marketing; reserve it for the sign-in
    and setup screens.
  - 18/28 600: section title.
  - 16/24 600: card or panel title.
  - 14/20: body.
  - 13/20: dense UI.
  - 12/16 500: labels and table headers.
  - 11/16: badges.
- **Tracking.** Use -0.01em at 18-20px, -0.015em at 24px and -0.02em at 30px; the existing tokens
  already do this. Never letter-space body text. Use uppercase plus +0.04em only for tiny
  group labels, if at all. Stripe uses it for docs nav groups; we prefer sentence case
  everywhere.
- **Tabular numbers everywhere numbers line up.** Apply the existing `.num` utility to every
  numeric table cell, every KPI, every count badge and the zoom percentage. Stripe ships
  `"tnum"`; Inter supports `tnum` and `cv11` (single-storey a), and we already enable `cv11` and
  `ss03`.
- **Hierarchy comes from size, weight and color together.** Apple says to change these
  together. Ramp shows that you can drop weight and lean on size plus a 60% ink. We use three
  text colors only: `ink` (primary), `ink-muted` (secondary) and `ink-subtle` (tertiary).
  `ink-faint` is for placeholders and disabled text only.
- **Drawing titles.** Drawing data arrives in uppercase ("PLUMBING PLAN"). Show it as-is but at
  13px/500 with +0.01em so it does not shout. Do not uppercase our own UI text.

## 5. Color

**What they do**

- **Stripe** built its palette in a perceptually uniform space (CIELAB) so every hue follows the
  same lightness curve. That gives guarantees: colors **5 or more steps apart** meet 4.5:1
  (small text), colors **4 steps apart** meet 3:1 (icons, large text), and default text and icon
  colors "pass on white and on the lightest tint of any hue". For badges, both the background
  and the text move up one level together, so every badge has the same contrast.
- **Stripe's neutrals are blue-grey:** text `#1A1F36`, secondary text `#50617A` (6.3:1), borders
  `#D4DEE9` and `#E3E8EE`. Our slate ramp is the same idea; keep it.
- **Apple:**
  - "Avoid relying solely on color to differentiate between objects, indicate interactivity,
    or communicate essential information."
  - "Avoid redefining the semantic meanings of dynamic system colors", for example never using
    the separator color as a text color.
  - Minimum contrast: 4.5:1 up to 17 pt, and 3:1 at 18 pt and above or for bold text.
- **Ramp** has one brand accent (a lime yellow) used only for the primary call to action.
  Everything else is near-black ink on white or warm grey.

**For Estimator**

- **One accent, our drafting blue `#1F4BB5` (7.7:1 on white),** and only for interactive or
  selected things: primary buttons, links, focus rings, the selected row, the active tab and
  the active tool. Never use it for decoration or for static text.
- **Semantic colors are a fixed vocabulary.** Each has a text, a subtle background and an icon:

  | Meaning | Color | Example |
  | --- | --- | --- |
  | Success, done | green | Approved, Reviewed |
  | Needs attention | amber | Needs review, size mismatch |
  | Error, destructive | red | Analysis failed, Delete |
  | Informational, in progress | accent blue or neutral | Analyzing, Detected |

  Neutral grey means "nothing to see". A status is **always an icon or dot plus a text
  label**, never color alone.
- **Pipe-system colors are data, not UI.** In the viewer the overlay palette (sanitary brown,
  domestic cold blue, vent green, …) must be the only saturated color on screen. So:
  - Keep toolbar and inspector chrome monochrome.
  - Do not use system-like hues for UI states. This is why "needs review" should be an amber
    *ring or badge* and not a fill that could be mistaken for a system color.
  - Selection on the drawing is drawn as a halo in the accent plus white, not as a recolor.
- **Contrast fixes found in our tokens:**
  - `ink-subtle` (`#64748B`) is 4.76:1 on white but **4.48:1 on `canvas` (`#F7F8FA`)**. That
    fails AA for small text on grey page backgrounds. Darken it to about `#5B6B80` or use
    `ink-muted` on `canvas`.
  - `ink-faint` (`#94A3B8`) is 2.56:1. It must never carry meaning; placeholders and disabled
    states only.
  - Input borders (`line-strong`, 1.48:1) are below the 3:1 non-text guidance. Stripe's
    `#D4DEE9` is similar, so this is industry-normal. Compensate with a clearly visible focus
    ring and a darker border on hover.
- **Dark mode is a non-goal for this pass.** Apple asks apps to support both appearances. Our
  tokens are already CSS variables, so a dark theme is a later token swap, not a rewrite.

## 6. Borders, shadows, elevation and radii

**Measured**

- **Stripe docs:** structure is drawn with **1px borders** (`#D4DEE9`) and **inset hairlines**
  (`inset 0 -1px 0 #E3E8EE` under tabs). Buttons use a ring-plus-drop shadow,
  `0 0 0 1px <border>, 0 1px 1px rgba(16,17,26,.16)`, instead of a real border, which gives a
  crisp edge and a hint of lift. Radii are 4px (most), 6px and 8px.
- **Stripe marketing, floating cards:**
  - `0 15px 35px rgba(23,23,23,.08)` (large lift).
  - `0 5px 14px rgba(0,55,112,.08), 0 2px 8px rgba(0,59,137,.05)` (medium).
  - `0 3px 6px rgba(23,23,23,.06)` (small).
  - Shadows are **tinted toward the brand navy**, not pure black.
- **Ramp:** radii are 6px (controls), 8px, 12px (cards) and 16px (feature panels). Almost no
  shadows; depth comes from a warm grey surface behind white cards.
- **Apple HIG site:** 1px `#D2D2D7` borders and **zero box-shadows** on the whole page. Radii are
  6px on controls and 12-18px on cards and media.

**For Estimator**

- **Borders for structure, shadows only for things that float.** Cards, tables and panels get a
  1px `line` border with no shadow, or at most `xs`. Shadows are reserved for three elevations:
  - `popover` for menus, popovers, tooltips and select lists.
  - `dialog` for modals and drawers.
  - `toast` for toasts, which can reuse `popover`.
- Tint shadow color toward our ink (`15 23 42`), as we already do.
- **Radii.** Use **6px for controls** (buttons, inputs, segmented controls, chips), **8px for
  cards, panels and table containers**, and **12px for dialogs and drawers**. Use full pills
  only for status badges and count chips. Today `DEFAULT` is 4px; moving controls to 6px is the
  single cheapest "feels newer" change.
- **Nested radii.** Apple says to keep corners concentric: inner radius = outer radius minus
  padding. Example: a 12px dialog with 16px padding contains 6-8px controls.

## 7. Spacing rhythm

- Stripe's spacing tokens: **2, 4, 8, 16, 24, 32, 48** (xxsmall to xxlarge). Note that the
  scale has no 12 or 20. Fewer steps produce a more consistent rhythm.
- **For Estimator,** use a 4px base and prefer these steps:
  - 4 / 8: icon-to-label gap, chip padding.
  - 12: control padding x.
  - 16: card padding, gap between fields.
  - 24: gap between sections inside a page.
  - 32: page gutter and the gap between header and content.
  - 48: page top padding on sparse pages.
- **Labels sit closer to their own field than to the next field:** label to input 6px, field to
  field 16px. That is the Gestalt grouping Apple describes.

## 8. Tables

**What they do**

- Stripe's table (product illustrations on stripe.com and stripe.com/billing):
  - Header text is 12-13px medium in ink, sentence case.
  - Units sit in the header ("Payment balance (USD)", "Volume (USD)").
  - **Hairline horizontal dividers only.** No zebra striping, no vertical rules.
  - The first column carries identity (avatar plus a medium-weight name); the other cells are
    regular weight in secondary ink.
- **Stripe DataTable features:**
  - Status cells driven by a map (`Active` → positive, `At risk` → warning, `Churned` →
    negative).
  - Currency cells.
  - Clickable rows that navigate to the detail view.
  - Batch selection with a checkbox column, row actions, column pinning, pagination.
  - A built-in `emptyMessage` that **switches by context**: "No customers yet." with an action
    when nothing exists, or "No customers match your filters." with no create action when
    filters hide everything.
- **Stripe filters:** a "suggested" chip shows `+ Status` and opens a menu. An active chip shows
  `Status: Needs review ×`. **Clear filters** appears only when a filter is active. Chip labels
  match the column headers. Search terms live in the URL, so a filtered view is bookmarkable and
  shareable.

**For Estimator** (`components/ui/Table.tsx` already has a sticky header, `numeric` and `dense`)

- **Rows:** 40px default and 32px with `dense`. Horizontal 1px `line` dividers. **Turn zebra off
  by default.** Stripe and Apple both rely on hairlines, and zebra fights with the selected and
  hover states.
- **Header:** 12px/500, `ink-muted`, sentence case, on `surface` with a bottom hairline (the
  current `subtle` fill is fine). Keep it sticky.
- **Sort affordance:**
  - Show the sort icon only on hover or when the column is sorted.
  - Put it *after* the label for left-aligned columns and *before* the label for right-aligned
    columns, on the same text baseline.
  - The current Projects table shows the numeric headers' icons nudging the label off the
    baseline ("Sheets" and "New pipe" sit 1-2px higher than "Project").
- **Alignment:**
  - Text is left-aligned.
  - **Every number is right-aligned with tabular figures.** That covers quantities, lengths,
    counts, percentages and money.
  - Short codes and sizes (2", 1-1/2") are right-aligned when they are compared down a column.
  - Units go in the header ("Length (ft)", "Qty") when every row shares them; ft-in strings
    stay in the cell.
- **Hover** is the row background `subtle`. **Selected** is `accent-subtle` plus a 2px accent
  inset on the leading edge, so it can be told apart from hover without relying on color alone.
  **Focus-visible** is a 2px accent inset ring on the row for keyboard navigation (J/K or arrow
  keys).
- **Row actions:** a trailing `…` menu, always in the DOM. It is visible on row hover, row focus
  or menu open, and always visible on touch. Primary row actions (Open sheet, Show on drawing)
  are also reachable by clicking the row or pressing Enter.
- **Batch selection:** a checkbox column. When anything is selected, a **contextual action bar**
  replaces the filter bar ("3 selected · Change size · Mark reviewed · Delete · Clear"), as in
  Ramp's batch "Release all".
- **Grouped tables** (Takeoff: Pipe › Sanitary/Waste): group rows are 13px/600 with a count, on
  `subtle`, sticky under the header if feasible, and collapsible with a chevron.
- **Long text:** truncate with an ellipsis plus a `title` or tooltip. Never wrap numeric cells.
- **Empty, filtered and loading states** are part of the table component (see §10).

## 9. Forms

- **Apple:**
  - Show hints in text fields with an example of the format.
  - "Show errors right next to the field", and say how to fix it: "Use only letters for your
    name" is better than "Don't use numbers", and "Invalid name" is not acceptable.
  - Settings labels should be practical. If a label is not enough, describe what the setting
    does **when it is on**, and people will infer the off state.
  - "Always save work when automatically closing a nonmodal popover."
- **Stripe:**
  - The Button `pending` prop shows a spinner, disables the button and prevents double submits.
  - Create and edit flows happen in a drawer or FocusView, with one primary button whose label
    is the result ("Create item").
- **For Estimator:**
  - Labels above inputs at 13px/500. Help text below at 12-13px `ink-muted`. Errors replace the
    help text, in `danger-fg` with an icon.
  - Validate on blur and on submit, not on every keystroke. Errors are instructive: "Enter a
    waste factor from 0 to 50%."
  - Inputs are 36px tall by default and 32px in dense panels (the viewer inspector). Number
    inputs show the unit as a suffix inside the field ("10 %", "12 ft").
  - Settings: each switch has a label plus a one-line description of the on state, the pattern
    Settings already uses ("Include existing work: Pipe and fittings marked (E)…").
  - **Save model.**
    - Inline edits and toggles save immediately with an optimistic update and an undo toast.
    - Multi-field forms get one "Save changes" button that is enabled only when the form is
      dirty, shows a pending state while saving, and warns before leaving with unsaved
      changes.
    - Never use both save models in one section.
  - The submit label names the result: "Create project", "Add user", "Save changes". Not
    "Submit" and not "OK".

## 10. Empty, loading and error states

**Order of precedence** (Stripe): loading, then error, then empty, then content.

**Empty states** (Stripe copy rules):

- **Title** states what is missing, as a short phrase with a period: "No drawings yet." Do not
  promote and do not explain in the title.
- **Description** says when or how data appears, in active voice and under 14 words:
  "Add a drawing set and each sheet appears here, sorted by discipline."
- **The action matches the title:** "No drawings yet." pairs with "Add drawings", never with
  "Get started".
- **Filtered-empty** is different: "No sheets match these filters." plus *Clear filters*. Never
  offer "create" when data exists but is hidden.
- **A section-level empty state** (one panel on a busy page) uses a dashed 1px border, a
  regular-weight title, a caption in secondary ink and centered text. It must not dominate the
  page.
- Apple adds: "Provide clear next steps on any blank screens", and do not put critical
  information in an empty state, because it disappears.

**Loading:**

- Stripe:
  - "Show a loading indicator as soon as a data fetch begins". Match its scope: full-page,
    section or inline.
  - **Delay spinners by 200-300 ms** for ordinary fetches, 0 ms for known-slow operations and
    100 ms for view transitions, so fast responses never flash.
  - **Keep the tab bar visible.** Load inside each tab, never around the `Tabs`.
- Apple:
  - "Show something as soon as possible". Use placeholders.
  - Prefer **determinate** progress: "When possible, switch a progress bar from indeterminate
    to determinate", and "Keep progress indicators moving".
  - Avoid vague words like "loading". Show progress in a consistent location, and let people
    cancel when that is safe.
- **For Estimator:**
  - Skeletons for known shapes: the project list, sheet cards, takeoff table rows, KPI tiles.
  - Spinners only for unknown shapes, delayed by 250 ms.
  - Analysis progress is determinate and specific: "Analyzing sheets: 3 of 7", "Reading text
    on P1.1 (OCR)". It is shown in the same place every time (document row and sheet card),
    with Cancel where the backend allows it.

**Errors:**

- Say what happened and what to do, near the problem, without blame: "Couldn't read this PDF.
  It may be password-protected. Upload an unlocked copy."
- Offer **Retry** for network failures. Keep the rest of the page usable; errors are scoped to
  the section that failed.

## 11. Feedback: toasts, banners, dialogs and side panels

| Use | When | Rules (source) |
| --- | --- | --- |
| **Toast** | Temporary confirmation of a user action | 30 characters or fewer, under 4 words ("Changes saved", "Takeoff approved"). Auto-dismisses. Optional action, usually **Undo**. Bottom of the screen. (Stripe) |
| **Banner** | A persistent system-level condition that needs action | Title plus body plus a **required** action. Sits under the page header. Dismissing it takes an explicit action. (Stripe) Our "things to check before exporting" panel is a banner. |
| **Inline status** | The state of an object | Near the object, passive. Apple: "Consider integrating status feedback into your interface." |
| **Alert or confirm dialog** | Rare, destructive and **not undoable** | Apple: "Avoid displaying alerts for common, undoable actions, even when they're destructive." A one-line title that describes the situation. Buttons are verbs ("Delete project", not "OK"); the default is on the trailing side and Cancel on the leading side. |
| **Side panel / drawer** | Editing or creating in context | Stripe's default is ContextView, alongside the page, "so users can look at them side-by-side". |
| **Modal / FocusView** | A focused start-to-finish task, or one that needs a wider canvas | Stripe: choose it "when it's important for the user to complete a focused task". Examples: New project, Add user, column mapping in Compare. One at a time (Apple: "Display only one sheet at a time"). |
| **Popover** | A small amount of related functionality | Apple: one popover at a time, never a cascade, "Avoid using a popover to show a warning". Auto-save on outside click. |

**For Estimator**

- Deleting an item, a document or a sheet override is undoable (the backend has items/restore).
  So **no confirm dialog; use a toast: "Pipe deleted · Undo".** Keep confirms for unrecoverable
  actions: deleting a project, deleting a user, re-analyzing a sheet (which discards edits).
- **Do not toast expected outcomes** that are already visible on screen. Apple: "people
  typically expect their action or task to succeed, they only need to know when it doesn't".
  Toast actions whose effect is off-screen: exports, approvals, background jobs finishing.
- Failure toasts stay until dismissed. Success toasts last about 4 s, and the timer pauses on
  hover or focus. Stack at most 3.

## 12. Command palette and keyboard shortcuts

- **Stripe:**
  - `?` opens the list of keyboard shortcuts.
  - `⌘I` / `Ctrl+I` copies the current object's ID.
  - `~` toggles Workbench.
  - The docs search field shows a `/` key hint.
  - Dashboard search jumps straight to objects, supports `field:value` filters, and results go
    into the URL so they can be bookmarked.
- **Apple:** never override standard shortcuts. `Esc` cancels the current action. Tab and
  Shift-Tab move focus. Provide keyboard ways to show and hide panes.
- **For Estimator:**
  - `⌘K` (or `Ctrl+K`) opens a **command palette**. cmdk (MIT) is allowed. It offers:
    - Jump to project or sheet by name or number ("P1.1").
    - Actions on the current context: "Export to Excel", "Mark sheet reviewed", "Next item
      needing review", "Calibrate scale", "Go to Settings".
    - Recent items.
  - `/` focuses the page's search or filter field.
  - `?` opens the shortcut sheet (we have `?` today; keep it).
  - Viewer: single-letter tools (V select, H pan, P draw pipe, F fixture, M measure, K
    calibrate). `N` and `Shift+N` (or J/K) step through the review queue. `Enter` accepts,
    `Del` deletes, `⌘Z` / `⇧⌘Z` undo and redo, `Esc` cancels the draft and then clears the
    selection.
  - **Show the shortcut in every tooltip** with `Kbd`: "Draw pipe P". Discoverability is what
    makes shortcuts feel premium.

## 13. Motion

**Measured transitions** (most frequent first):

| Site | Duration | Easing | Animates |
| --- | --- | --- | --- |
| stripe.com | **300 ms** | `cubic-bezier(0.25, 1, 0.5, 1)` (ease-out-quart) | color, fill, opacity, transform |
| stripe.com | 250 ms | `cubic-bezier(0.6, 0, 0.2, 0.5)` | transform |
| docs.stripe.com (app-like) | **100-200 ms** | `ease`, `ease-out`, `cubic-bezier(0, 0, 0.4, 1)`, `cubic-bezier(0, .09, .4, 1)` | opacity, color, background, box-shadow |
| ramp.com | **150-200 ms** | `cubic-bezier(0.4, 0, 0.2, 1)` (standard) | color, background, border, transform, grid rows (accordion) |
| Apple HIG site | 150-320 ms | `cubic-bezier(0.4, 0, 0.6, 1)`, `ease` | color 320 ms, opacity and transform 180-240 ms |

**Principles** (Apple Motion and Accessibility):

- Purposeful only.
- **Avoid motion on frequent interactions.**
- Let people cancel motion; never block input waiting for an animation.
- **Reduce Motion:** replace x, y and z movement with fades and remove automatic or repeating
  animation.
- Avoid sustained oscillation.

**Motion tokens for Estimator** (owned by Foundation; this is the proposal):

| Token | Value | Use |
| --- | --- | --- |
| `duration-instant` | 0 ms | Viewer pan and zoom, tool switching, row selection, stepping the review queue, typing. **Never animate these.** |
| `duration-fast` | **120 ms** | Hover and press colors, focus ring, checkbox and switch thumb, tab underline |
| `duration-base` | **180 ms** | Menus, popovers, tooltips (fade + 4px slide + scale 0.97 → 1), accordion and collapse, toast enter |
| `duration-slow` | **240 ms** | Dialogs, drawers and side panels entering, pane collapse |
| (cap) | 320 ms | Nothing in the product UI is longer, except progress loops |
| `ease-out` (enter) | `cubic-bezier(0.2, 0, 0, 1)` | Everything that appears or expands (already used for `dialog-in` and `toast-in`) |
| `ease-in` (exit) | `cubic-bezier(0.4, 0, 1, 1)` at about 70% of the enter duration | Things leaving: popover out about 120 ms, dialog out about 160 ms |
| `ease-standard` | `cubic-bezier(0.4, 0, 0.2, 1)` | State changes in place: color, background, width |

**What animates in this app**

- Popover, menu, select and tooltip: fade plus a 4px slide from the trigger side, 180 ms.
  Tooltips open after a **400-500 ms** delay (ours is 400 ms today; keep it), and later tooltips open instantly while one is
  already open (Radix `skipDelayDuration`).
- Dialog: overlay fades in 180 ms; content fades and scales 0.98 → 1 in 240 ms.
- Drawer or side panel: slides 16-24px plus fades in 240 ms. It does not slide the full panel
  width.
- Toast: rises 8px plus fades in 180 ms, and fades out in 120 ms.
- Collapsible groups: grid-rows `0fr` → `1fr` in 180 ms. This is the Ramp technique and it
  avoids measuring height.
- Tab underline: slides between tabs in 180 ms.
- Skeleton shimmer: a slow 1.5 s linear sweep at low contrast. It is removed under reduced
  motion and replaced by a static `muted` block.
- **Number changes** (KPI after an edit): no count-up animation. Show a brief 600 ms
  background highlight on the changed figure instead, so the eye finds it.
- Under `prefers-reduced-motion`, keep **opacity** transitions (Apple: use fades) and drop
  transforms. Our current global rule sets every animation to 0.01 ms. That is acceptable, but
  a fade-only variant is closer to Apple's guidance.

## 14. Iconography

- Apple:
  - "Prefer simple, recognizable symbols". Use standard Back and Close symbols.
  - Icons should match the weight of adjacent text.
  - Sidebar and toolbar icons are monochrome unless color has a purpose.
- Stripe: icons inherit the surrounding text color. Use `fill` only "for an icon that contrasts
  with the other children of its container".
- **For Estimator** (lucide):
  - **16px** in buttons, menus and tables; **14px** inline with 12-13px text; **20px** in the
    viewer toolbar; **24px** maximum in empty states. No large illustrations.
  - Stroke width **1.75** at 16px and 1.5 at 20px and larger, set globally, so icons sit closer
    to Inter's stem weight than lucide's default of 2.
  - Icons take `currentColor`. Use semantic color only for status icons.
  - Every icon-only button has a tooltip and an `aria-label`. Pair an icon with a label for any
    action whose meaning is not universal. Universal icons are close, back, more, search,
    undo, redo, zoom, delete and download.
  - **One icon per concept, app-wide.** For example, `TriangleAlert` always means "needs
    review", and `ScanLine` or `Ruler` always means scale.

## 15. Microcopy voice

From Apple Writing and Alerts, and Stripe's empty-state and toast rules:

- **Sentence case** for every UI string: titles, buttons, tabs, menu items, column headers.
  Apple: pick one style per element type and apply it consistently. Stripe's product and docs
  UI is sentence case.
- **Buttons are verbs, specific to the result:** "Add drawings", "Export to Excel",
  "Mark sheet reviewed", "Delete project". Avoid "OK", "Submit", "Yes", "Click here", and
  cute labels ("Let's do it!").
- **No "we", "oops" or "please".** Apple: "Avoid using we altogether"; "Unable to load
  content" is clearer than "We're having trouble…". Prefer "Couldn't …" or "Can't …" plus the
  fix.
- **Avoid possessives:** "Projects", not "Your projects".
- **Numbers:**
  - Always digits, with thousands separators ("1,456 LF").
  - A space before units, with units consistent app-wide: LF, ft-in as `12'-8"`, EA.
  - "0 of 4 reviewed", not "0/4".
  - Plurals are handled ("1 sheet", "2 sheets").
  - Relative times in lists ("2 min ago") with the absolute time in a tooltip.
- **Flows use consistent step verbs.** Apple: begin with a start verb, continue with "Continue"
  or "Next" (pick one), and finish with "Done".
- **Glossary (one term per concept):** drawing set (the uploaded PDF), sheet (a page), takeoff,
  item (a pipe, fitting or fixture), review or reviewed, approve or approved, existing (E),
  scale, calibrate. "AI assist" is fine; avoid "magic" and "smart".
- **Write for estimators, not engineers.** No "OCR", "vector" or "raster" in primary UI unless
  paired with plain words ("Scanned page: text read by OCR").

## 16. Onboarding

- **Stripe:** onboarding is its own pattern (sign in, then demo content, then additional
  context on a separate screen). The first view orients and offers one next step.
- **Apple:** "Show something as soon as possible". Use empty states to "make people feel welcome
  and educate them". Avoid alerts at app start.
- **For Estimator:**
  - The Projects empty state *is* the onboarding. Show a three-step strip: **Create a
    project**, **Add drawings**, **Review and export**, with the first step's button primary.
  - Inside a project, the existing "Next: review each sheet" callout is the right idea. Make
    it a compact banner that names the single next step for the project's current state:
    Add drawings, then Wait for analysis, then Review sheets (n left), then Approve, then
    Export. Hide it once the user is past the step.
  - First-run setup (choosing an admin password) is a centered 400px card: logo, title,
    fields, one primary button, no extra chrome.

## 17. Accessibility guardrails (all three require them)

- Contrast: 4.5:1 for text up to 17px and 3:1 for 18px and up or bold (Apple's table). See §5
  for our token fixes.
- Focus: a visible **2px accent ring with a 2px offset** on every interactive element
  (`focus-visible` only). Never remove outlines without replacing them.
- Targets: at least **24x24 px** (WCAG 2.2 AA) for every control. Viewer toolbar buttons are
  36px or more.
- State is never conveyed by color alone (status = icon or dot plus text; selected = inset
  plus background).
- Every modal traps focus and restores it on close (Radix does this). Every icon-only control
  has an `aria-label`.
- Reduced motion is honored (§13). No autoplaying or looping motion except progress
  indicators.

---

## 18. The 15 patterns most worth adopting in Estimator (ranked)

The ranking weighs how much each pattern changes the *perceived quality* of the three surfaces
estimators live in: the drawing viewer, the data tables (Sheets, Takeoff, viewer items,
Activity, Compare) and the forms (Settings, new project, users). Effort is weighed against
that.

1. **Quiet chrome so the drawing and data are the loudest thing on screen.** Keep the UI
   monochrome (ink, grey and one accent) and let the pipe-system colors be the only saturated
   hues, especially in the viewer.
   - *Why:* this is the single biggest difference between "enterprise calm" and "busy". It is
     Apple's core layout and color guidance (differentiate controls from content; use color
     sparingly) and Stripe's reason for limiting colors.
   - *Here:* toolbar, inspector, table and badges in neutrals. The accent is only for
     selection and primary actions. Review state is an amber ring or badge, never a fill.
2. **One status vocabulary, always an icon or dot plus a label.** Build a single `StatusBadge`
   or `StatusDot` with a fixed map:

   | State | Color |
   | --- | --- |
   | Detected | neutral |
   | Needs review | amber |
   | Reviewed / Approved | green |
   | Analyzing | blue with progress |
   | Failed | red |
   | Unverified | neutral, outlined |

   - *Why:* Stripe's DataTable status map and Apple's "never color alone". Status is the main
     thing estimators scan for.
3. **Tabular, right-aligned, unit-consistent numbers everywhere.** Use `.num` on every numeric
   cell and KPI, right-align numbers, put units in headers when they are uniform, and use one
   formatter (`lib/format.ts`).
   - *Why:* this is a quantity takeoff, and the numbers are the product. Stripe's `tnum` and
     header units, and Ramp's label-over-value stacks, are what make dense numbers read as
     trustworthy.
4. **A motion system with three durations and two easings, and no motion on frequent actions.**
   The tokens are in §13: 120, 180 and 240 ms; ease-out to enter and ease-in to exit. Nothing
   moves on pan, zoom, tool switching or review stepping. Reduced motion means fades only.
   - *Why:* the user asked for "all the animations", and the enterprise way to deliver that is
     consistent, short, purposeful motion. The measured Stripe, Ramp and Apple values all sit
     at 100-320 ms.
5. **Polished table primitives.** Rows at 40px, or 32px dense. Hairline dividers and no zebra.
   A quiet sticky 12px/500 header. A sort icon on the same baseline that appears on hover. A
   distinct hover, selected and focus row. A trailing `…` row menu on hover or focus. A batch
   selection action bar.
   - *Why:* tables are on five screens. Stripe's table style is the most recognizable "Stripe
     feel" and is cheap to apply centrally in `Table.tsx`.
6. **Loading without flashing.** Spinners appear only after 250 ms. Known shapes get skeletons.
   Tabs and headers stay visible while their content loads. Buttons have a pending state.
   Analysis progress is **determinate** ("Analyzing sheets: 3 of 7") in a consistent place.
   - *Why:* analysis takes real time. Apple's determinate-progress guidance and Stripe's
     delay values are what make waiting feel controlled instead of broken.
7. **Empty, filtered-empty and error states with call-and-response copy.**
   - "No drawings yet." with Add drawings.
   - "No items match these filters." with Clear filters.
   - "Couldn't load sheets." with Retry.
   - *Why:* these states appear on every first run and on every filtered view. Stripe's exact
     copy rules make them feel designed rather than default.
8. **The inspector panel instead of modals for editing on the drawing.** The right panel always
   reflects the current selection: one item, several items, or the sheet. Edits apply inline,
   with undo.
   - *Why:* Stripe's "default to ContextView" and Apple's inspector guidance. Estimators must
     see the drawing while they correct it; a modal hides the evidence.
9. **Undo toasts instead of confirm dialogs for reversible actions.** Show "Pipe deleted ·
   Undo" for 4 s and pause the timer on hover. Keep confirm dialogs for irreversible actions
   only, with verb buttons ("Delete project").
   - *Why:* Apple: "Avoid displaying alerts for common, undoable actions". We already have
     restore endpoints. It is faster and calmer.
10. **The page header anatomy.** Title, meta line, one primary action on the right that depends
    on the tab, secondary actions as outline buttons or in a `…` menu, and tabs that are
    routes. Breadcrumbs for depth.
    - *Why:* Stripe's full-page pattern keeps the main action visible at all times. Today the
      project page has the KPI strip and actions split across the header and the tab body.
11. **A command palette (`⌘K`) and visible shortcuts.** Jump to a project or sheet ("P1.1"),
    run context actions, see recent items. `/` focuses search, `?` opens the shortcut sheet,
    and every tooltip shows its `Kbd`.
    - *Why:* power users (estimators doing 40 sheets) feel the speed. Stripe's `?`, `/` and
      `⌘I` conventions are the standard. The `Kbd` and `useHotkeys` foundations already exist.
12. **Filter chips with Clear filters, and filters kept in the URL.** Use `+ Status` → `Status:
    Needs review ×`, with chip labels matching the column headers. Use them for Sheets
    (discipline, needs review), the viewer items table (type, status, system) and Activity.
    - *Why:* Stripe's filter pattern. URL state makes "send me the link to the sheets that
      still need review" work, which matters to a team.
13. **The elevation and radius system.** Use borders for structure and shadows only for
    floating layers (popover, dialog, toast). Radii are 6px for controls, 8px for cards and
    12px for dialogs, kept concentric.
    - *Why:* the measured Apple and Stripe docs pages use 1px borders with almost no shadows.
      Moving controls from 4px to 6px and removing stray card shadows modernizes every screen
      at once.
14. **A microcopy pass against one glossary.**
    - Sentence case everywhere and verb buttons.
    - No "we", "oops" or "please".
    - Errors say what happened and how to fix it, next to the field.
    - Digits, separators and consistent units.
    - One term per concept (drawing set, sheet, item, reviewed, approved).
    - *Why:* the user called out "all the text". Apple's Writing guidance and Stripe's empty
      state and toast rules are precise enough to apply mechanically.
15. **Forms that guide.**
    - Labels above inputs, help text below, unit suffixes inside number inputs.
    - Validate on blur with instructive errors.
    - Each setting describes its "on" state.
    - One save model per section (instant plus undo, or "Save changes" when dirty, with pending
      state and a leave guard).
    - *Why:* Settings (waste, coupling rules, floor heights, template) is where estimators
      configure what drives every number. Apple's field and settings guidance prevents silent
      mis-entry.

**Also fix now (small, found during the study):**

- `ink-subtle` on `canvas` is 4.48:1. Darken the token slightly (§5).
- Right-aligned sortable headers in the Projects table sit 1-2px off the text baseline of the left-aligned ones.
- Lucide's default stroke of 2 looks heavy next to Inter at 13-14px; use 1.75.
- The 30px page title reads like marketing in a dense app; use 24px.

---

## Appendix: measured styles (headless Chrome, 1440x900)

**Text colors (most frequent)**

- Stripe marketing: `#50617A` (secondary, ×278) and `#061B31` (primary); accent `#533AFD`.
- Stripe docs: `#414552`, `#1A2C44`, `#3C4257` (body), `#5469D4` (links), `#1A1F36` (headings).
- Apple: `#1D1D1F` (primary), `#333336`, `#6E6E73` (secondary), `#515154`; links `#0066CC`.
- Ramp: one near-black ink, with secondary text set at 60% opacity of that ink.

**Borders**

| Site | Border colors |
| --- | --- |
| Stripe marketing | `#E5EDF5` (×72), `#D4DEE9` |
| Stripe docs | `#D4DEE9` (×18), `#ECF1F6`, `#E3E8EE` |
| Apple | `#D2D2D7` (×29) |
| Ramp | `rgba(33,33,33,0.1)` and a light warm grey |

**Radii, by frequency**

| Site | Radii |
| --- | --- |
| Stripe marketing | 6px (×99), 2px, 4px, 3px |
| Stripe docs | 4px (×65), 6px, 8px |
| Ramp | 12px (×43), 8px, 6px, 16px, plus full pills |
| Apple HIG site | 6px (×24), 18px, 10px, 12px |
| apple.com | 28px cards, 980px pills |

**Shadows**

- Stripe docs: almost none. Structure comes from ring shadows (`0 0 0 1px <border>`) and inset
  hairlines (`inset 0 -1px 0 #E3E8EE`). The button lift is `0 1px 1px rgba(16,17,26,.16)`.
- Stripe marketing: navy-tinted layered shadows on floating cards (values in §6).
- Ramp: no shadows.
- Apple: zero box-shadows on the HIG page.

**Font features**

- Stripe marketing: `"ss01"` throughout, and `"tnum"` with `tabular-nums` on figures.
- Ramp: `"ss01"`.
- Stripe docs: `pnum` on prose numbers.

**Weights, by text element count**

| Site | Weights |
| --- | --- |
| Stripe docs | 400 (204), 500 (74), 600 (74), 700 (27) |
| Ramp | 400 only (243) |
| Apple HIG site | 400 (271), 600 (135), 700 (7) |
| Stripe marketing | 300 (406), 400 (199) |

**Transitions:** see the table in §13.

### Sources

- Apple HIG: https://developer.apple.com/design/human-interface-guidelines/ (pages: layout,
  typography, color, dark-mode, accessibility, motion, feedback, loading, progress-indicators,
  writing, alerts, sheets, popovers, panels, split-views, sidebars, toolbars, keyboards)
- Stripe Apps design: https://docs.stripe.com/stripe-apps/design, /style, /patterns,
  /patterns/full-page-apps, /patterns/empty-state, /patterns/loading,
  /patterns/communicating-state, /patterns/action-buttons, /patterns/filter-controls,
  /components/datatable
- Stripe Dashboard: https://docs.stripe.com/dashboard/basics, https://docs.stripe.com/dashboard/search
- Stripe writing: https://stripe.com/blog/accessible-color-systems,
  https://stripe.com/blog/dashboard-updates-oct-2020
- Ramp: https://ramp.com, https://ramp.com/accounts-payable, https://ramp.com/expense-management,
  https://builders.ramp.com/post/engineering-principles
