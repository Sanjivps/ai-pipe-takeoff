# Estimator user guide

For estimators who take off plumbing and mechanical piping with Estimator. It follows one job
from start to finish: add the drawings, work through the review queue, correct what the
analysis got wrong, check the scale, count symbols by example, approve the takeoff and export
it. Each step lists what to click and what to check.

The screenshots show the synthetic demo set that ships with the app (`set_basic.pdf`, the
plumbing and mechanical set of a made-up music store, *Meridian Music, Store 214*). Your
drawings will look different; the screens are the same.

**What Estimator does and doesn't do.** It measures pipe by system and size, counts fittings
and fixtures, and gives you a takeoff to check, not a finished one. You stay responsible for
the quantities: every sheet still needs a look. Sprinklers, electrical, HVAC ductwork
quantities and pricing are not part of the takeoff.

Contents: [Signing in](#signing-in) · [Getting around](#getting-around) · [1. Create a project and add the drawings](#1-create-a-project-and-add-the-drawings) ·
[2. Check the sheet list](#2-check-the-sheet-list) · [3. Work through the review queue](#3-work-through-the-review-queue) ·
[4. Correct what's wrong](#4-correct-whats-wrong) · [5. Check the scale](#5-check-the-scale) ·
[6. Count symbols by example](#6-count-symbols-by-example) · [7. Review and approve the takeoff](#7-review-and-approve-the-takeoff) ·
[8. Export](#8-export) · [9. Project settings](#9-project-settings) ·
[10. Compare with a manual takeoff](#10-compare-with-a-manual-takeoff) · [11. See who changed what](#11-see-who-changed-what) ·
[Keyboard shortcuts](#keyboard-shortcuts) · [When something looks wrong](#when-something-looks-wrong)

---

## Signing in

Open the address your administrator gave you and sign in with your email and password.

![Sign-in page](screenshots/guide/sign-in.png)

- **First sign-in.** Your administrator gives you a temporary password. After signing in with
  it you are asked to choose your own (at least 8 characters). Until you do, nothing else in
  the app opens.

  ![Choose a new password](screenshots/guide/choose-password.png)

- **Forgot your password, or locked out?** After 5 wrong passwords the account locks for 15
  minutes. Ask an administrator to reset your password; you get a new temporary one.
- **Change your password** any time from your name in the top-right corner > **Change
  password…**.
- **Sign out** from the same menu. Sessions end on their own after 14 days without use.

**Roles.** What you can do depends on your role, shown on the Users page:

| Role | Can |
|---|---|
| Admin | Everything, plus managing users. |
| Estimator | Add drawings, review and edit takeoffs, approve, export. |
| View only | Read and export only. Editing controls are hidden and the sheet viewer shows a **View only** badge. |

A local install without accounts (one estimator on their own computer) skips sign-in; the
history then shows changes as made by *Someone (before sign-in)*.

## Getting around

- **Search or jump to…** in the top bar (**Ctrl+K**, **Cmd+K** on a Mac) finds any project or
  sheet and runs the common actions from the keyboard: open the review queue, **Add drawings**,
  export, **Approve takeoff…**, the Excel template, go to a tab, start a new project, and in the
  viewer its tools with their keys.
- **?** shows the keyboard shortcuts for the page you are on (also in the menu under your name).
- The breadcrumb at the top (*Projects › Meridian Music, Store 214*) takes you back up.
- The foot of the menu under your name says whether AI assist is on for this install (*AI
  assist on* / *AI assist off*) and the server version.

## 1. Create a project and add the drawings

1. On **Projects**, click **New project**. Name it after the job and add the client (optional).
   Click **Create project**.

   ![New project](screenshots/guide/new-project.png)

2. The project opens on its **Sheets** tab. Drop the drawing set on the box (*Drop the drawing
   set here, or choose a file*), or click it to choose the files. Later sets (an addendum, a
   revision) go in with **Add drawings** above the sheet cards.

   ![Add the drawings](screenshots/guide/upload.png)

What you can add:

- **PDF** drawing sets. Vector PDFs exported from CAD give the best results. Sets printed with
  "Print to PDF" (text drawn as shapes) are read back with OCR, which adds about 15 seconds per
  sheet. **Scanned** sets work too: where the image allows, pipes are traced from it, and you
  check every item; otherwise you take the sheet off by hand with the tools in the viewer.
- **DXF**, the CAD file itself: each layout becomes a sheet with its exact scale.
- **DWG** only when your administrator has installed a converter. Otherwise save the drawing as
  DXF or PDF from AutoCAD or Revit.
- Up to 200 MB and 500 pages per file by default (your administrator can change the limits).

While the analysis runs, a progress bar under the project's tabs names the file and the step it
is on. Sheets appear as they are ready; a 7-sheet vector set takes a few seconds. You can keep
working in other tabs and projects.

**Added the same file twice?** The app notices and holds it back with **Upload anyway**
(uploading it again would count every sheet twice). **Analysis failed or was interrupted?** The
file under **Drawing sets** (the *1 drawing set* link above the sheet cards) shows *Analysis
failed* with the reason and an **Analyze again** button.

## 2. Check the sheet list

![Sheets](screenshots/sheets.png)

Sheets are sorted from their title blocks into **Plumbing**, **Mechanical** and **Other
sheets** (covers, legends, schedules, specifications, other trades). Plumbing and mechanical
plans are analyzed; the others are kept for reference.

The figures under the project name (sheets, sheets reviewed, measured pipe, fittings,
fixtures) follow every change. **Review next sheet** opens the next sheet that is not yet
reviewed.

On each sheet card:

- **In takeoff**: turn it off for sheets that must not count (an older revision, a duplicate, a
  demolition plan you don't price). The takeoff updates at once.
- **Mark reviewed** marks the sheet reviewed (it turns into a green **Reviewed**; click it again
  to undo). Do this when you finish a sheet in the viewer.
- **More actions** (`…`): **Open in new tab**; **Edit sheet details…** (sheet number, title,
  discipline, type) when the title block was misread; **List under Plumbing** / **List under
  Mechanical** for a plan that landed in *Other sheets*; **Re-analyze sheet…** (asks first;
  your corrections and items you marked verified are kept).
- **2 to check** (amber, on the card) lists what to check on that sheet, e.g. branch sizes that
  differ from the fixture schedule; click it to read them and open the sheet.
- *Counted twice* means another included sheet has the same number (the set was uploaded twice,
  or a revision sits next to the original): turn **In takeoff** off on the copy you don't need.

Use **Not reviewed** above the cards to show only the sheets not yet marked reviewed.

## 3. Work through the review queue

Click a sheet to open it in the viewer. Every detected pipe, fitting and fixture is drawn over
the sheet in its system's color.

![Sheet viewer](screenshots/viewer.png)

- **Left**: the tools (Select, Pan, Draw pipe, Count fixture, Add fitting, Count by example,
  Calibrate scale, Measure; hover one for its name and key; Undo and Redo below).
- **Middle**: the drawing (zoom and fit controls at its bottom right), and below it the **items
  table** (Pipes, Fittings, Fixtures; filter *Needs review* or *Unverified*; click a row to go
  to the item). Press **T** to show or hide it.
- **Right**: the **inspector**. With nothing selected it shows the sheet: what to check on it,
  **Scale**, **Systems** (click one to hide or show it), **On the drawing** (item types),
  **Notes**, **Line styles** and the sheet's **History**.
- **Top**: back to **Sheets**, previous and next sheet (click the sheet name for the list),
  **Needs review** with the number left, the scale, **Mark sheet reviewed** and **More
  actions** (`…`: re-analyze, keyboard shortcuts).

The fastest way through a sheet is the review queue:

1. Click **Needs review** (or press **N**). The viewer zooms to the first item that needs
   review and opens it in the inspector, with the reason (for example *Size inferred, not
   labeled*, *System not identified* or *Size differs from the fixture schedule (WCO): 4"
   scheduled, 3" drawn*). Items drawn in an enlarged-plan area that is counted on another sheet
   say so (*Reference only, counted on P1.1*), are dimmed in the items table and never read
   *Needs review*.
2. Compare it with the drawing. If it is right, press **Enter** (or click **Mark verified**):
   it is verified and the viewer moves on to the next item that needs review.
3. If it is wrong, fix it in the inspector first (next section), then press **Enter**.
4. **Shift+N** goes back to the previous one.

On scanned sheets, a symbol detector (when one is installed) may add fixtures and valves it
recognized in the image. They need review (*Suggested from a matching symbol. Not counted
until you accept it*) and stay out of the takeoff until you accept them: **Accept suggestion** (Enter)
counts it (fix the type first if needed), **Dismiss suggestion** (Del) deletes it. The takeoff
says how many suggestions are still waiting.

![The review queue](screenshots/viewer-review.png)

When the counter reaches *Nothing to review*, look over the whole sheet once more for anything
that was missed, then click **Mark sheet reviewed**.

**Notes.** With nothing selected, the inspector's **Notes** section lists the sheet's general
and keyed notes as read from the drawing. Click a keyed note to ring its number(s) on the plan
and zoom to them; the × clears the rings. A keyed note whose number was not found on the
drawing says so. Under **Fixture schedule check** are branches whose size on the drawing
differs from the fixture connection schedule (for example a water closet drawn with a 3/4"
cold water branch where the schedule says 1"). The drawn size is never changed: click the line
to select the pipe, check the drawing and either verify it or change the size. On a
specification sheet the section lists its CSI sections.

## 4. Correct what's wrong

Select an item (click it, or click its row in the items table). Shift-click adds to the
selection; dragging on an empty part of the drawing selects everything in the box.

![Correcting a size](screenshots/guide/correct-size.png)

- **System**: click the right system chip (SAN, VENT, CW, HW …; **No system** when the drawing
  doesn't say). A pipe or fitting with no system, or a pipe with no size, can't be marked
  verified: the app says so and puts you in the field to fill in.
- **Size**: pick it from the list.
- **Existing**: turn it on for existing work (marked (E) on the drawing). Existing pipe and fittings are listed on
  separate lines and left out of the totals unless you include them.
- **Fittings and fixtures**: change the type, or a fixture's tag (as written on the plan,
  e.g. WC-1).
- **Delete** (the bin, or the **Delete** key) for something that isn't pipe or isn't in scope.
- **Several items at once**: select them all; the inspector changes system, size, type or
  *Existing* for the whole selection, and **Verify** and **Delete** act on all of them.

Every change is saved at once and can be undone: **Ctrl+Z** (**Cmd+Z** on a Mac) or the Undo
button at the bottom of the tool rail. A pipe's fittings follow when you change its system or
size.

**Something missing?**

- **Draw pipe (P).** The bar at the top shows the system and size new pipes get; click it to
  change them before you draw. Click along the run, double-click or press Enter to finish.
  Backspace removes the last point; hold Shift for 45° angles.

  ![Drawing a pipe](screenshots/guide/draw-pipe.png)

- **Count fixture (C).** Pick the fixture type, then click each symbol.
- **Add fitting (F).** Pick the fitting type, then click on the pipe; it takes the pipe's
  system and size.
- **Esc** finishes any tool and goes back to Select.

**Walls, text or ductwork picked up as pipe, or pipe missed altogether?** With nothing
selected, open **Line styles** in the inspector. Each kind of line on the drawing is listed
with what it was read as. Change a line style to the right system, or to *Not a pipe*; the
sheet is re-checked and your own edits are kept.

**More actions** (`…`) at the top of the viewer runs the detection again: **Re-analyze sheet…**
keeps verified, edited and drawn items; **Start over from detection…** replaces everything on
the sheet, including your edits (both ask first).

### Valves and in-line components

Valves, unions, strainers and P/T ports drawn on a pipe are found on the drawing and take the
pipe's system and size (a ball valve on a 1-1/4" cold water line is a 1-1/4" CW ball valve). They
show on the drawing with their own markers and in the takeoff as fitting lines of their own type;
select one to change its type or tag (`BV-1`). A valve already counted through its tag or the
legend counts once; the check valves inside a backflow assembly (`DCV`, `RPZ`) are left to that
fixture. In-line cleanouts stay with the fixtures and take the pipe's system.

## 5. Check the scale

Lengths are only as good as the scale. The scale chip at the top of the viewer (for example
`1/4" = 1'-0"`) and the **Scale** section of the inspector say what is used and where it came
from: read from the drawing, measured from dimension strings, set by you, or not set.

- **Check it** against a dimension on the drawing with **Measure (M)**: click both ends of a
  dimensioned line and compare the length shown.
- **Pick a standard scale** from the presets under **Set the sheet scale** in the inspector
  (click the scale chip to go there), or
- **Calibrate (K)**, or **Calibrate from a dimension…** in the Scale section: click both
  ends of a known dimension, type its real length (`30'`, `12'-6"`) and click **Set scale**. On
  a sheet with several views you can apply it to the whole sheet or to one view only.

![Calibrating the scale](screenshots/guide/calibrate.png)

Every pipe on the sheet is re-measured at once, and the history records the change.

**Watch for half-size prints.** An 11x17 set reduced from 22x34 drawings still says
`1/4" = 1'-0"` in the title block, but measures at half that. The app warns when it suspects a
reduced print. Always check one dimension per sheet before you trust the lengths.

**Not-to-scale views** (isometric risers, details) are recognized and never measured: their
pipe shows *Not to scale* and the takeoff's checklist names them.

## 6. Count symbols by example

For a symbol the analysis didn't count (an untagged floor drain, a hose bibb, a cleanout):

1. Choose **Count by example (E)**.
2. Drag a box tightly around **one** of the symbols.
3. In the dialog, choose the **Fixture type**, add a **Tag** if the plan uses one, and choose
   where to search: **This sheet** or **All sheets**.
4. Click **Find matches**.

![Count by example](screenshots/guide/count-by-example.png)

The matches are added as fixtures (marked as added by hand) and a message says how many were
found and how many were already counted. Symbols that were already counted are not counted
twice. **Undo** on the message removes them all. Check the result in the items table's
**Fixtures** tab.

## 7. Review and approve the takeoff

Open the **Takeoff** tab.

![Takeoff](screenshots/takeoff.png)

- The project header above the tabs always shows sheets, sheets reviewed, measured pipe,
  fittings and fixtures. The Takeoff tab adds what only the takeoff has: pipe with waste (with
  the measured pipe it is built from), vertical pipe and couplings when there are any, and the
  priced total when pricing is on. **Measured pipe by system** compares the systems; click one
  to filter the table.
- **Before you export** lists what is still open: items that need review, sheets not
  reviewed, pipe without a length (not-to-scale views), and what is not counted in this
  takeoff. Each line opens to the details and has a link to act on it (**Start review**,
  **Show sheets**, **Open P1.1**).
- **Include existing work** adds the existing lines; the sheet filter (*All included
  sheets*) limits the takeoff to some sheets (for an addendum or a phase).
- The table lists pipe by system, size and material (with waste and full sticks), fittings,
  couplings, fixtures and hangers. Each group ends with its total: **Measured pipe**, **Total
  fittings** and **Total couplings** match the project header and the Couplings figure. A
  line on several sheets lists the first two and a count (*P1.0, P1.1 +2*); click it for the
  full list with the quantity on each sheet and, for couplings and vertical pipe, how the
  number was worked out. **Show on drawing** (the eye) on a line shows its items on the
  drawing (on several sheets it asks which, with the quantity on each); **Back to takeoff**
  in the viewer's highlight bar brings you back.

When the quantities are checked, click **Approve takeoff**, add a note (which set or addendum
this covers) and confirm. You can approve with review work still open; the approval notes it.

![Approving the takeoff](screenshots/guide/approve.png)

The approval records your name, the time and the quantities; the project shows *Approved* next
to its name and on the Takeoff tab (*Approved, review open* while sheets or items are still to
review). If any quantity changes afterwards the panel turns to
*Changed since approval* with a link to what changed, and every export says so; click
**Re-approve takeoff** when you have checked the change. **Withdraw approval** takes it back.
Admins and estimators can approve; view-only accounts see the status only.

## 8. Export

The export button is at the top right of the Takeoff tab: **Export to Excel**, or **Export with
Excel template** once the project has an Excel template (Settings). The arrow next to it
(**More export options**) has the other formats. Every export uses the takeoff's filters (sheets, existing
work).

![Exports](screenshots/guide/takeoff-approved.png)

| Export | What you get |
|---|---|
| **Export to Excel** (**Export standard Excel workbook** when there is a template) | A workbook: Summary (with the approval stamp), Pipe, Fittings, Fixtures, Hangers, By Sheet, Sheets, and **Items** (every counted pipe, fitting and fixture with its sheet and location). |
| **Export takeoff lines to CSV** | One row per takeoff line. |
| **Export every counted item to CSV** | One row per pipe, fitting and fixture with its sheet and location. |
| **Export marked-up PDF** | The original sheets with the takeoff drawn on them in system colors. |
| **Export with Excel template** | Your company's own Excel template, filled in (once a template is set up in Settings). |
| **Print…** | The takeoff page, formatted for paper. |

Every export carries the approval status (*Approved by … on …*, *Changed since approval* or
*Not approved*). The Excel template gets it in its *Status:* field when the template has one,
otherwise below the rows of the *Takeoff Items* tab (or on an *Approval* tab), and its
*Estimator:* field shows who approved. Dates are the site's local day (`DISPLAY_TIMEZONE`,
Central time unless your administrator changed it). Prices are not part of the takeoff and appear only if pricing is turned on in
Settings.

## 9. Project settings

The **Settings** tab holds the project's takeoff rules; the list on the left jumps to a section.
Changes apply to the whole project: click **Save changes** in the bar that appears at the
bottom (or press **Ctrl+S**, **Cmd+S** on a Mac). *Materials from specifications* and *Excel
template* save each change at once and say so.

![Settings](screenshots/guide/settings.png)

- **Takeoff defaults**: **Waste factor** (%) added to measured pipe, **Hanger spacing** (one
  hanger per so many feet; 0 leaves hangers out) and **Include existing work in totals**.
- **AI assist** (*Use AI assist when analyzing drawings*): lets the app use Claude to read
  title blocks, legends and schedules it can't parse from the drawing. If it is off on the
  server, the section says why.
- **Materials**: the material, stick length (and price, if pricing is on) by system and size
  range. Rules are checked top to bottom, so put specific rules above general ones. **Reset to
  defaults** brings back the standard list.
- **Materials from specifications**: the pipe materials read from the project's specification
  sheets, one rule per system, above or below grade and size range, each with the sheet, CSI
  section and paragraph it came from (hover the source to read the paragraph). Change a
  rule's material or stick length, switch it off, or reset it to what the specification says;
  these changes save at once. The takeoff gives each pipe the first of: a material you set on
  the pipe, a material written in its label (`4"S PVC`), these rules, then the Materials list.
  Sanitary and storm piping on the lowest floor plan counts as below grade (under the slab).
- **Vertical pipe**: risers are counted floor to floor. The plans show where a pipe turns up or
  down (a riser circle with a tag and a note such as `WS-1` / `4"S UP`, `3"V UP TO ROOF (VTR)`);
  the floor elevations come from the drawings (a riser diagram's `LEVEL 2 FF EL 14'-0"`), are
  listed here, and any you enter here win. A **typical floor-to-floor height** fills levels
  neither gives. Each riser adds a separate *vertical* pipe line to the takeoff with its basis
  (`WS-1: LEVEL 1 0'-0" to LEVEL 2 14'-0" = 14 LF`); risers that can't be measured yet are listed
  with the reason. On the drawing a riser marker shows its tag, direction and length; select it
  to set its level, its lowest / highest level, or type its length.
- **Couplings**: worked out per material (no-hub cast iron: one band per 10 ft stick plus one per
  fitting end; copper, steel and plastic: one per stick, no waste). Each coupling line shows how
  it was counted. Turn them off, or change a rule's words, stick length or fitting-end setting.
- **Excel template**: upload your company's takeoff form for the project, or on the next job
  pick **Use a template from another project** to reuse it with its column matching (each
  project keeps its own copy). Its columns are matched to the
  takeoff automatically; check them, change any that are wrong, and see the first rows as they
  will be written. Choose which lines to write and whether to add the Items tab; **Download
  filled copy** gives you the filled-in form straight away. Changes here save at once.

  ![Excel template](screenshots/guide/settings-template.png)

- **Pricing**: optional and off by default (pricing is outside the takeoff scope).

## 10. Compare with a manual takeoff

Use the **Compare** tab to check the automatic takeoff against a takeoff an estimator did by
hand, for example while validating the app on a new kind of drawing set.

1. Click **Add manual takeoff** and choose the file (Excel or CSV, any layout). The header row
   and the columns are found automatically; **Check columns…** (in the `…` menu next to the file) shows how the file
   was read and lets you correct it.
2. The summary shows **Lines within tolerance** and, for pipe, fittings, valves and fixtures,
   the takeoff and manual totals side by side. A *line* is one total (pipe by system and size,
   a fitting, valve or fixture type), takeoff against manual; a *spreadsheet row* is a row of
   your file (*75 spreadsheet rows compared*, *row 6*). The lines list pipe by system and size,
   fittings, valves and fixtures, each with *Match*, *Over*, *Under*, *Only in manual* or *Only in
   takeoff*. Filter with **All**, **Differences**, **Only in manual** or **Only in takeoff**, by
   item, or search.
3. **Show on drawing** (the eye) on a line shows the items on the drawing; **Back to comparison**
   in the viewer brings you back to the same manual takeoff.
4. **Tolerances** sets how close counts as a match. **Export** downloads the comparison
   workbook, the comparison report or the uploaded spreadsheet; **Open comparison report**
   previews the report with the acceptance checklist. **Add manual takeoff** adds a second
   one. **How lines are matched** explains the matching.

![Compare with a manual takeoff](screenshots/guide/compare.png)

The comparison always uses the current takeoff: correct the drawing, come back, and the lines
update.

## 11. See who changed what

The **Activity** tab lists every change to the project, newest first and grouped by day: who,
what, when. Short changes show *before → after* on the line; **Details** opens longer ones.
Filter by kind of change (*All changes*), sheet (*All sheets*) or person (*Everyone*). Entries
about items have a **Show on drawing** link. Each item and each sheet also has its own
**History** in the viewer's inspector.

![Activity](screenshots/guide/activity.png)

Uploading or changing the Excel template and uploading, changing or deleting a manual takeoff
are recorded too.

## Keyboard shortcuts

Press **?** on any page for the shortcuts that work there (in the viewer, also **More
actions** > **Keyboard shortcuts**). Everywhere: **Ctrl+K** / **Cmd+K** opens **Search or jump
to…**, **Esc** closes a dialog or menu. On the Projects list **/** jumps to the search; in
Settings **Ctrl+S** / **Cmd+S** saves. In the viewer:

| Key | Does |
|---|---|
| **N** / **Shift+N** | Next / previous item that needs review |
| **Enter** | Mark the selection verified (and go to the next item that needs review) |
| **Delete** | Delete the selection |
| **Ctrl+Z** / **Ctrl+Shift+Z** (Cmd on a Mac) | Undo / redo |
| **Ctrl+A** (Cmd on a Mac) | Select all visible items |
| **Esc** | Cancel, clear the selection, back to Select |
| **V H P C F E K M** | Select, Pan, Draw pipe, Count fixture, Add fitting, Count by example, Calibrate, Measure |
| **Space** (hold) | Pan with any tool |
| **0** / **Z** / **+** / **-** | Fit sheet / zoom to selection / zoom in / zoom out |
| **[** / **]** | Previous / next sheet |
| **T** | Show or hide the items table |
| **Backspace** | Remove the last point while drawing |

## When something looks wrong

| You see | Do this |
|---|---|
| Lengths look about twice too long or too short | The scale is off, often a half-size print. Measure a dimension, then calibrate (section 5). |
| A sheet is under *Other sheets* but is a plan | On its card, **More actions** > **List under Plumbing** (or Mechanical); it is analyzed then. |
| A whole system is missed, or walls/ductwork show as pipe | Fix the **Line styles** in the inspector (section 4). |
| Pipe in a riser diagram has no length | Riser and detail views are not to scale on purpose. Count vertical pipe from the plan or the riser notes. |
| The same sheet appears twice, or a card says *Counted twice* | The set was uploaded twice, or a revision sits next to the original. Turn **In takeoff** off on one. |
| *Scanned* or *Image-only* on a sheet | Check every traced item; set the scale by calibrating; draw and count what is missing. |
| *Changed since approval* | Check what changed on the Activity tab, then **Re-approve takeoff**. |
| A button you expect is missing | Your account may be view only (your role is under your name in the top-right menu). Ask an administrator. |
| *The server restarted before the analysis finished* | Click **Analyze again** on the file. |

## About the screenshots

They are taken from a test install holding only synthetic drawings, with
`frontend/scripts/screenshots.js` (`--guide` for the ones in `screenshots/guide/`; see the
comment at the top of the script), at 1440×900 and twice the pixel density, and reduced to a
256-color palette to keep the repository small. The install has three projects: *Meridian
Music, Store 214* (client *Bayside Mechanical*) with `set_basic.pdf` uploaded as
`Meridian_Music_MEP_Set.pdf`, the Excel template `acme_material_takeoff.xlsx` and the manual
takeoff `estimator_a_single_sheet.xlsx`; *Harbor Point Medical Office* (client *Northwind
Plumbing*, `set_extended.pdf`, every sheet reviewed and every item verified, then approved) and
*Lakeview Library addition* (client *Summit Construction*, `plan_samestyle.pdf`, its sheet
marked reviewed), all from `backend/tests/fixtures/`. The README set is taken first, before accounts are turned on; the
guide set then runs on the same install. Never take screenshots of client drawings for the
documentation.
