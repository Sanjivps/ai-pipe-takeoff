# Estimator user guide

For estimators who take off plumbing and mechanical piping with Estimator. It follows one job
from start to finish: add the drawings, work through the review queue, correct what the
analysis got wrong, check the scale, count symbols by example, approve the takeoff and export
it. Each step lists what to click and what to check.

The screenshots show the synthetic demo set that ships with the app (`set_basic.pdf`, the
plumbing and mechanical set of a made-up music store, *Meridian Music, Store 214*). Your
drawings will look different; the screens are the same.

**What Estimator does and doesn't do.** It measures pipe by system, size and material,
counts fittings, valves, specialties and fixtures, works out vertical pipe, couplings and
hangers, and gives you a takeoff to check, not a finished one. You stay responsible for the
quantities: every sheet still needs a look, and anything the drawings don't say (a height, a
size) is marked so you can see it. Sprinklers, electrical, HVAC ductwork quantities and
pricing are not part of the takeoff.

Contents: [Signing in](#signing-in) · [Getting around](#getting-around) · [1. Create a project and add the drawings](#1-create-a-project-and-add-the-drawings) ·
[2. Check the sheet list](#2-check-the-sheet-list) · [3. Work through the review queue](#3-work-through-the-review-queue) ·
[4. Correct what's wrong](#4-correct-whats-wrong) · [5. Check the scale](#5-check-the-scale) ·
[6. Count symbols by example](#6-count-symbols-by-example) · [7. Review and approve the takeoff](#7-review-and-approve-the-takeoff) ·
[8. Export](#8-export) · [9. Project settings](#9-project-settings) ·
[Vertical pipe](#vertical-pipe) ·
[10. Compare with a manual takeoff](#10-compare-with-a-manual-takeoff) · [11. See who changed what](#11-see-who-changed-what) ·
[Keyboard shortcuts](#keyboard-shortcuts) · [When something looks wrong](#when-something-looks-wrong)

---

## Signing in

Open the address your administrator gave you and sign in with your email and password.

![Sign-in page](screenshots/guide/sign-in.png)

- **First sign-in.** Your administrator gives you a temporary password. After signing in with
  it you are asked to choose your own. Until you do, nothing else in the app opens.
- **Password rules.** At least 12 characters (your administrator may ask for more). A short
  phrase of a few words works well (`copper pipe and a wrench`). Common passwords, with or
  without numbers added (`Sunshine2024!`), keyboard runs (`qwertyuiop`), your own name or email
  and the company's name are turned down. If your password was set under older, looser rules,
  the app asks you to choose a new one the next time you sign in.

  ![Choose a new password](screenshots/guide/choose-password.png)

- **Forgot your password, or locked out?** After 5 wrong passwords the account locks for 15
  minutes. Ask an administrator to reset your password; you get a new temporary one.
- **Change your password** any time from your name in the top-right corner > **Change
  password…**.
- **Sign out** from the same menu. Sessions end on their own after 14 days without use, and
  you sign in again at least every 30 days even if you use the app daily. When a session ends
  you stay on the same page and sign in there; a change you made at that moment was not saved,
  and the sign-in page and a message after signing in name it so you can make it again.

**Roles.** What you can do depends on your role, shown on the Users page:

| Role | Can |
|---|---|
| Admin | Everything, plus managing users and deleting projects. |
| Estimator | Add drawings, review and edit takeoffs, approve, export, stop an analysis. Not delete a project: its menu shows *Delete project (admins only)*. |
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
- **DWG**, AutoCAD's own file (R14 to 2018 and later releases, which still save the 2018
  format): it is converted to DXF on the server and read the same way, layouts and exact scales
  included. A DWG older than R14 (AutoCAD R13 and before) is refused when you upload it, and a
  damaged one fails with a message; save it as a newer DWG, DXF or PDF from AutoCAD or Revit and
  upload that.
- Up to 200 MB and 500 pages per file by default (your administrator can change the limits).

While the analysis runs, a progress bar under the project's tabs names the file and the step it
is on. Sheets appear as they are ready; a 7-sheet vector set takes a few seconds. You can keep
working in other tabs and projects. **Stop** at the end of the progress line stops an analysis
that takes too long or was started on the wrong file (*Stop this analysis?*, then **Stop
analysis**): the work done so far is discarded, and the file (and the project, if it has no
sheets yet) shows a grey *Analysis stopped* with *<your name> stopped the analysis.* and
**Analyze again**. A sheet the server cannot read or trace (it
crashes the reader, takes too long or needs too much memory) is shown blank with *Analysis
failed* and a warning that says why (*This scanned sheet couldn’t be traced (it took longer than
30 minutes) …*), the other sheets are still analyzed, the analysis message counts it, and the
project's header and its row on the Projects list say how many sheets couldn't be read. Try
**Re-analyze sheet…** on the sheet's card (a scan is traced again), or take it off by hand.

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

**Sheets that start out of the takeoff.** Some plumbing and mechanical sheets show work that is
not yours to price. The app leaves these out of the takeoff (**In takeoff** off) and says why
on the card's *to check* list, quoting what it read:

- a sheet **stamped** in large lettering *FOR REFERENCE ONLY*, *FOR COORDINATION ONLY*, *BY
  OTHERS*, *BY LANDLORD*, *NOT IN CONTRACT* or *N.I.C.*;
- a sheet whose **general note** puts all of its work on someone else (for example *ALL
  PLUMBING WORK SHOWN ON THIS SHEET SHALL BE PROVIDED BY THE LANDLORD*). A note about one area
  or one system (*restroom piping is shown for reference only*) does not take the sheet out;
- a sheet whose **labels are drawn as existing on another sheet of the same area** (same grid
  lines, or a matchline naming it) and nowhere as new work: typically a landlord or
  existing-conditions plan with no stamp. When the evidence is weaker, the sheet stays in and
  only the repeated runs go to the review queue (*Drawn as existing on P1.0A: check that this
  run is new work in your scope*).

The sheet is still analyzed and shown, so you can look at it. If its work *is* in your scope,
turn **In takeoff** on: your choice is kept, also when the sheet is re-analyzed. Issue stamps
(*NOT FOR CONSTRUCTION*, *PRELIMINARY*, *FOR BID*, *PERMIT SET*) never take a sheet out, and a
stamp that appears on most sheets of the set is read as the set's status: every sheet stays in,
with a note saying so.

![A landlord sheet stamped FOR REFERENCE ONLY, left out of the takeoff with the reason](screenshots/guide/sheets-reference.png)

## 3. Work through the review queue

Click a sheet to open it in the viewer. Every detected pipe, fitting and fixture is drawn over
the sheet in its system's color.

![Sheet viewer](screenshots/viewer.png)

- **Left**: the tools (Select, Pan, Draw pipe, Count fixture, Add fitting, Count by example,
  Calibrate scale, Measure; hover one for its name and key; Undo and Redo below).
- **Middle**: the drawing (zoom and fit controls at its bottom right; zoomed in close, the
  visible part is redrawn sharp from the drawing a moment after you stop), and below it the **items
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
   labeled*, *System not identified*, *No size* or *Size differs from the fixture schedule
   (WCO): 4" scheduled, 3" drawn*). On a one-storey job the queue also holds the riser-diagram
   items the takeoff counts: the drops behind the vertical pipe (a drop with no size or system,
   or one read from a *DOWN WALL* keyed note) and the fittings shown only on the diagram. The
   heights assumed for vertical pipe are not in the queue: enter them once under **Settings ›
   Vertical pipe**. Items drawn in an enlarged-plan area that is counted on another sheet
   say so (*Reference only, counted on P1.1*), are dimmed in the items table and never read
   *Needs review*. The same goes for the strip of a plan beyond a **matchline** when the sheet
   that continues the plan is in the takeoff (a view titled *Beyond the matchline (see
   P1.0B)*, whose items say *Reference only, counted on P1.0B*): it is
   counted once, on that sheet. If you take that sheet out of the takeoff, the strip counts here
   again.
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
- **Existing**: turn it on for existing work. The analysis marks pipe existing when its label
  says so (`(E)`), and also when an unlabelled run is drawn in the line weight the sheet uses
  for existing work; a new tie-in drawn in the new-work weight stays new, and a run that changes
  weight is cut where it connects. Check the cut points on renovation sheets. Existing pipe and
  fittings are listed on separate lines and left out of the totals unless you include them.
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

**Walls, text or ductwork picked up as pipe, or pipe missed altogether?** The analysis
already sets aside most linework that shares a pen with the piping: grid lines, north arrows,
view-title underlines, equipment outlines (rooftop units, fans, pumps, heaters), electrical
panels and electrical one-line diagrams, closed shapes that carry no pipe label. If something
still shows as pipe, delete it, or with nothing selected open **Line styles** in the inspector.
Each kind of line on the drawing is listed with what it was read as. Change a line style to the
right system, or to *Not a pipe*; the sheet is re-checked and your own edits are kept. A style
you changed stays in the short list, marked *Edited*, and **Undo** (Cmd/Ctrl+Z) puts the old
reading back (the sheet is re-checked again).

**More actions** (`…`) at the top of the viewer runs the detection again: **Re-analyze sheet…**
keeps verified, edited and drawn items; **Start over from detection…** replaces everything on
the sheet, including your edits (both ask first).

### Fittings

Elbows, tees, wyes, crosses and reducers are found where pipes meet and turn, and take the
material of the pipe they join. Drainage fittings (sanitary, waste, vent, storm) are named as
you buy them: *1/4 bend*, *1/8 bend*, *1/16 bend*, *combination wye & 1/8 bend*, *sanitary tee*
(at a stack or on vent). An elbow whose angle can't be measured, or that turns at no standard angle, says so in
the takeoff (*Needs data: angle not known*). Joint ticks, valve handles, two pipes of different systems crossing, small symbol
curves and curved tubing are not fittings; a small "C" or circle drawn on a pipe where it turns
down is read as one elbow (or a tee when the pipe carries on).

### Valves and specialties

Valves, unions, strainers and P/T ports drawn on a pipe are found on the drawing and take the
pipe's system and size (a ball valve on a 1-1/4" cold water line is a 1-1/4" CW ball valve). They
show on the drawing with their own markers; select one to change its type or tag (`BV-1`). A
valve already counted through its tag or the legend counts once; the check valves inside a
backflow assembly (`DCV`, `RPZ`) are left to that fixture. Pipe fittings drawn inside a valve
symbol are not counted as well. In-line cleanouts take the size and system of the drain they
sit on.

In the takeoff, valves and in-line components, and specialties such as floor drains, roof
drains, cleanouts, hose bibbs, backflow preventers, water hammer arresters (by their PDI size)
and trap primers, are listed together under **Valves & specialties**, with their own tab in the
Excel export. They still count in the project's *Fittings* and *Fixtures* figures.

![The Valves & specialties and Fixtures groups of the takeoff](screenshots/guide/takeoff-valves.png)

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

**Watch for reduced prints.** An 11x17 set printed from larger drawings still says
`1/4" = 1'-0"` in the title block, but measures smaller. The app looks for this and tells you
in the sheet's *to check* list and the **Scale** section what it did:

- **When the sheet's paper outline is drawn** (the border of the original sheet, scaled down
  to fit the page), the original paper size is recognized from its proportions and the scale
  is reduced by the true factor, for example *This 11 × 17 sheet is a 30 × 42 (ARCH E1)
  drawing printed to fit the page (reduced to 0.367)*. It also says whether the lettering
  height and the door swings agree.
- **When the print size can't be told** (no outline and no dimensions to measure on a
  half-size format with small lettering, many scans among them; door swings that contradict
  the outline; or an outline just inside the page edge that nothing confirms), the app does
  not decide for you. The sheet shows a banner, **Print size not known. Lengths on this sheet
  are provisional until the scale is confirmed**, the scale chip says *Provisional*, and every
  length measured there shows with **≈** (`≈ 12'-3"`) in the items table, the inspector and the
  hover card. Meanwhile the lengths use a provisional scale, so the numbers stay usable: half
  the printed scale when there is no outline, or the outline's reduction when the door swings or
  the page edge leave it unconfirmed.
  Confirm it either way:
  - **Calibrate** from a known dimension (the banner's **Calibrate**, or **K**), or
  - **Pick print size** (the banner, or the **Scale** section): *Full size*, *Half size
    (22 × 34)* or a larger sheet printed to fit the page (*24 × 36 (ARCH D)*, *30 × 42 (ARCH
    E1)* …), each with the scale it gives. One click sets every view on the sheet (each from
    its own printed scale) and is undoable; you can pick another size later.

  Until then the takeoff's **Before you export** list keeps the sheet under *Sheets need their
  scale*, and the Excel and PDF exports print the scale as *… (provisional)*.

The scale is a reasoned guess until you confirm it. Always check one dimension per sheet (a
door, a dimension string, a grid spacing) before you trust the lengths, and calibrate when it
is off.

**Not-to-scale views** (isometric risers, details) are recognized and never measured from the
drawing: their pipe shows *Not to scale* and the takeoff's checklist names them. On a
one-storey job the vertical pipe drawn in a riser diagram is counted from heights instead (see
[Vertical pipe](#vertical-pipe)).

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
  the measured pipe it is built from), and when there are any, **Vertical pipe**, **Couplings**,
  **Valves & specialties**, **Needs data** and the priced total (when pricing is on).
  **Needs data** is the pipe whose quantity is not confirmed yet (no system, no size, or a
  height that was assumed), against the confirmed pipe, and how many lines still need
  something. **Measured pipe by system** compares the systems; click one to filter the table.
- **Before you export** lists what is still open: items that need review, sheets not
  reviewed, pipe without a length (not-to-scale views), and what is not counted in this
  takeoff. Each line opens to the details and has a link to act on it (**Start review**,
  **Show sheets**, **Open P1.1**).
- **Include existing work** adds the existing lines; the sheet filter (*All included
  sheets*) limits the takeoff to some sheets (for an addendum or a phase).
- The table lists, in groups: **Pipe** by system, size and material (with waste and full
  sticks; vertical pipe on lines of its own), **Fittings** with their material, **Couplings**,
  **Valves & specialties**, **Fixtures** (named from the fixture schedule, such as *Water hammer
  arrester (WHA), size A*; equipment and connections by others carry an **Equipment** or **By
  others** badge) and **Hangers**. A line that is not confirmed carries an amber **Needs data**
  badge saying what is missing (*no system*, *no size*, *height assumed*, *angle not known*,
  *type not known*):
  complete it on the drawing or in Settings before you price it. Each group ends with its
  total: **Measured pipe**, **Total fittings** and **Total couplings** match the project header
  and the Couplings figure. A
  line on several sheets lists the first two and a count (*P1.0, P1.1 +2*); click it for the
  full list with the quantity on each sheet and, for couplings, hangers and vertical pipe, how
  the number was worked out. **Show on drawing** (the eye) on a line shows its items on the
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
| **Export to Excel** (**Export standard Excel workbook** when there is a template) | A workbook: Summary (with the approval stamp, and the confirmed and needs-data pipe when some pipe still needs data), Pipe, Fittings, **Valves & Specialties**, Fixtures, Hangers, By Sheet, Sheets, and **Items** (every counted pipe, fitting and fixture with its sheet and location). Lines that need data say so. Column order: the columns of the exports before 1.0 come first, in their order, and new columns are added at the end of a tab, so a spreadsheet that reads them by position keeps working (this release moved Material, Needs Data and Sub-category, which 1.0.0 had put among the earlier columns, back behind them). **Basis** and **Needs Data** appear only when a line of the tab needs them and are always last; without pricing the cost columns are left out, which shifts the columns after them. |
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
  hanger per so many feet, for pipe that no hanger rule covers, or for all pipe when hangers are
  not spaced per material; 0 leaves those hangers out) and **Include existing work in totals**.
- **AI assist** (*Use AI assist when analyzing drawings*): the switch says *While drawings are
  analyzed: reads the title block of scanned or unclear sheets, legends and fixture schedules
  the app can’t read on its own, and specification sections whose pipe material it can’t turn
  into rules. Pipe, fittings and labels are read without it. Applies the next time drawings are
  analyzed.* It lets the app send a few images and text to Claude (Anthropic's AI) for just
  those; clean CAD sets usually need none of it. If it is off on the server, the section says
  so; everything else works without it.
- **Materials**: the material, stick length (and price, if pricing is on) by system and size
  range. Rules are checked top to bottom, so put specific rules above general ones. **Reset to
  defaults** brings back the standard list.
- **Materials from specifications**: the pipe materials read from the project's specification
  sheets, one rule per system, above or below grade and size range, each with the sheet, CSI
  section and paragraph it came from (hover the source to read the paragraph). Change a
  rule's material or stick length, switch it off, or reset it to what the specification says;
  these changes save at once. The takeoff gives each pipe the first of: a material you set on
  the pipe, a material written in its label (`4"S PVC`), these rules, then the Materials list.
  Pipe counts as **below grade** (under the slab, where specifications often change material,
  for example cast iron hub-and-spigot below and no-hub above) when it is drawn in the legend's
  below-floor line type, sits on a plan titled underground or below grade, or is sanitary or
  storm piping on the lowest named floor's plan.
- **Vertical pipe**: the floor elevations read from the drawings, the ones you enter, the
  typical floor-to-floor height and the **Single-storey heights** with the rough-in table. See
  [Vertical pipe](#vertical-pipe) below.
- **Couplings**: worked out per material (no-hub cast iron: one band per 10 ft stick plus one per
  fitting end; copper, steel and plastic: one per stick, no waste; hub-and-spigot cast iron:
  none, its joints are gaskets). Each coupling line shows how it was counted. Turn them off, or
  change a rule's words, stick length or fitting-end setting.
- **Hangers**: with **Space hangers per material** on, each material and size gets the code's
  maximum spacing (International Plumbing Code, Table 308.5: for example copper 6 ft up to
  1-1/4" and 10 ft above, PVC 4 ft, steel 12 ft), which you can change or switch off rule by
  rule; a material no rule matches uses the Takeoff defaults spacing. Off: one spacing for all
  pipe (Takeoff defaults). **Hang pipe below the slab** is off by default: below-grade pipe is
  bedded and gets no hangers. Each hanger line in the takeoff says how it was counted
  (*72.5 LF at 1 per 4 ft (PVC and ABS), rounded up*). Projects that existed before per-material
  spacing was added keep their one spacing (and their hangers below the slab), so their
  quantities and approvals don't change; switch **Space hangers per material** on when you want
  it.

  ![Hanger settings](screenshots/guide/settings-hangers.png)

- **Excel template**: upload your company's takeoff form for the project, or on the next job
  pick **Use a template from another project** to reuse it with its column matching (each
  project keeps its own copy). Its columns are matched to the
  takeoff automatically; check them, change any that are wrong, and see the first rows as they
  will be written. Choose which lines to write and whether to add the Items tab; **Download
  filled copy** gives you the filled-in form straight away. Changes here save at once.

  ![Excel template](screenshots/guide/settings-template.png)

- **Pricing**: optional and off by default (pricing is outside the takeoff scope).

### Vertical pipe

Vertical pipe is never measured from the length of a line on the drawing: riser diagrams are not
to scale. It is worked out from heights, in one of two ways, and each vertical line in the
takeoff shows how (hover it, or click its sheets).

**Buildings with several floors.** Risers are counted floor to floor. The plans show where a
pipe turns up or down (a riser circle with a tag and a note such as `WS-1` / `4"S UP`,
`3"V UP TO ROOF (VTR)`); the floor elevations come from the drawings (a riser diagram's
`LEVEL 2 FF EL 14'-0"`), are listed under **Settings › Vertical pipe**, and any you enter there
win. A **typical floor-to-floor height** fills levels neither gives. Each riser adds a
*vertical* pipe line with its basis (`WS-1: LEVEL 1 0'-0" to LEVEL 2 14'-0" = 14 LF`); risers that
can't be measured yet are listed with the reason. On the drawing a riser marker shows its tag,
direction and length; select it to set its level, its lowest / highest level, or type its
length.

**One-storey buildings.** When the set names one level or none, the isometric riser diagrams
are read piece by piece: the drops to each fixture, the stacks down to the floor and below the
slab, the vent up through the roof (VTR), and the fittings that only appear on the diagram
(stack-base bends, tees at the drops, the VTR itself), which are listed as fitting lines of their
own (*On the vertical pipe of the riser diagram … shown on no plan*). Keyed notes such as
*ROUTE CONDENSATE DOWN IN WALL* add a drop too. Each piece runs between two heights, taken in
this order:

1. what you enter under **Settings › Vertical pipe › Single-storey heights**: overhead piping
   (mains and vent header), roof deck, depth below the slab, vent above the roof, a drop that
   ends at nothing readable, and the **rough-in table** (water connection and drain height per
   fixture type, and the **Receptor rim** of a sink, mop sink, floor sink or floor drain, where a
   condensate or indirect drain dropped down a wall ends);
2. a height written on the drawing (`(3'-0" AFF)` next to a fixture or in the diagram);
3. the built-in rough-in table and defaults (overhead piping 10'-0", roof 16'-0", 2'-0" below
   the slab, 1'-0" above the roof; receptor rims: sink 2'-9", mop sink 1'-0", floor sink and
   floor drain at the floor).

Anything from step 3 is an assumption: the line says *Needs data: height assumed* and the
Takeoff tab's **Before you export** list names the heights it assumed. Enter the job's real
heights in Settings (empty fields show the default as a grey placeholder) and the lines update.
If a riser diagram draws vertical pipe but none of it could be read, the same list says so:
add the drops and stacks by hand (a riser mark with its length).

![Single-storey heights and the rough-in table](screenshots/guide/settings-heights.png)

Select a riser-diagram piece on the drawing to see what it runs between (**From** *Overhead
piping*, **To** *WC water connection*; the heights used are in the takeoff line's basis) and,
if you know better, type its **Vertical length**; leave it
empty to use the heights again. A length you type is never an assumption. A drop that ends at a
receptor (a condensate drop to a mop sink, for example) takes the receptor's rim from the
**Receptor rim** column of the rough-in table; until you enter it there (or type the piece's
length) it stays *height assumed*.

![A riser-diagram piece selected: what it runs between, and its vertical length](screenshots/guide/riser-piece.png)

A set that names two or more levels uses the floor-to-floor method instead, so the same pipe is
never counted twice.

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

Quantities the takeoff works out rather than counts are compared only when the manual takeoff
has them too: **couplings** only when it lists couplings, and the **vertical pipe read from
one-storey riser diagrams** (with the fittings that appear only there and the VTR) only when it
names vertical pipe (a row with *vertical*, *riser*, *stack*, *drop* or *VTR*). **Hangers** are
never compared. Drainage fittings are matched by type, so a *1/4 bend* in the takeoff meets a
*90° elbow* in the manual takeoff.

The **Acceptance checklist** below the lines measures the comparison against the proposed
acceptance thresholds; **Edit thresholds** changes them for this project.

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
| Lengths look about twice too long or too short, or off by a third | The scale is off, often a reduced print the app could not size from a paper outline. Measure a dimension, then calibrate (section 5). |
| A sheet is under *Other sheets* but is a plan | On its card, **More actions** > **List under Plumbing** (or Mechanical); it is analyzed then. |
| A whole system is missed, or walls/ductwork show as pipe | Fix the **Line styles** in the inspector (section 4). |
| Pipe in a riser diagram has no length | Riser and detail views are not to scale on purpose, so their linework is never measured. Vertical pipe is counted separately from heights ([Vertical pipe](#vertical-pipe)). |
| *Needs data: height assumed* on vertical lines | The one-storey heights are defaults. Enter the job's heights, rough-ins and receptor rims in **Settings › Vertical pipe**. |
| A plumbing sheet starts with **In takeoff** off | It is stamped or noted as reference, landlord or by-others work, or its labels are drawn as existing on another sheet; its *to check* list quotes why. Turn **In takeoff** on if the work is yours (section 2). |
| Hanger count changed after an update, or differs between two projects | Newer projects space hangers per material; older ones keep one spacing until **Space hangers per material** is turned on (section 9). |
| The same sheet appears twice, or a card says *Counted twice* | The set was uploaded twice, or a revision sits next to the original. Turn **In takeoff** off on one. |
| *Scanned* or *Image-only* on a sheet | Check every traced item; set the scale by calibrating; draw and count what is missing. |
| *Changed since approval* | Check what changed on the Activity tab, then **Re-approve takeoff**. |
| A button you expect is missing | Your account may be view only (your role is under your name in the top-right menu). Ask an administrator. |
| *The server restarted before the analysis finished* | Click **Analyze again** on the file. |
| An analysis runs far longer than usual | **Stop** on its progress line, then **Analyze again** on the file. |
| A sheet is blank with *This sheet couldn’t be read (…)* | The server gave up on that sheet (a time or memory limit, or a damaged page). Take it off by hand, or ask for a clean PDF of it; tell your administrator if it happens often. |
| *Only an admin can delete a project* | Deleting a project is for administrators. Ask one to delete it. |

## About the screenshots

They are taken from a test install holding only synthetic drawings, with
`frontend/scripts/screenshots.js` (`--guide` for the ones in `screenshots/guide/`; see the
comment at the top of the script), at 1440×900 and twice the pixel density, and reduced to a
256-color palette to keep the repository small. The install runs with the AI off
(`LLM_DISABLED=1`) and has four projects, all from `backend/tests/fixtures/`: *Meridian Music,
Store 214* (client *Bayside Mechanical*) with `set_basic.pdf` uploaded as
`Meridian_Music_MEP_Set.pdf`, the Excel template `acme_material_takeoff.xlsx` and the manual
takeoff `estimator_a_single_sheet.xlsx`; *Harbor Point Medical Office* (client *Northwind
Plumbing*, `set_extended.pdf`, every sheet reviewed and every item verified, then approved);
*Bayview Plaza tenant fit-out* (client *Northwind Plumbing*, `set_landlord.pdf`, whose landlord
sheet is stamped for reference only; passed to the script with `--landlord=<project id>`) and
*Lakeview Library addition* (client *Summit Construction*, `plan_samestyle.pdf`, its sheet marked
reviewed). The riser-diagram shot uses P1.1 of the first project (`--riser-sheet=<sheet id>`).
The README set is taken first, before accounts are turned on; the guide set then runs on the
same install. Never take screenshots of client drawings for the documentation.
