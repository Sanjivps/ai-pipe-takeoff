# Estimator training session

A 60–90 minute hands-on session for estimators (and a 10-minute add-on for administrators).
Everyone works on the **synthetic demo set** that ships with the app, so no client drawings
are needed and every trainee sees the same results. By the end each trainee has taken a set
from upload to an approved, exported takeoff, and signs off the
[competency checklist](#competency-checklist).

Material: the [User guide](USER_GUIDE.md) (hand it out, or keep it open on a second screen),
the [Administrator guide](ADMIN_GUIDE.md) for the admin add-on, and optionally the demo video
(`estimator-demo.mp4`, about 80 seconds). Videos are not kept in the repository: use the copy
delivered with the handover, or record it on a training install with `demo/record.mjs` (see
`demo/README.md`; it writes `demo/out/estimator-demo.mp4`).

## Before the session (facilitator, 30 minutes)

1. **An install to train on.** Either a separate training install (recommended: trainees can't
   disturb real projects; `make dev` on a laptop works for a small group) or the production
   install with one project per trainee. Turn the AI off for the session (`LLM_DISABLED=1`):
   the demo set doesn't need it and nothing is billed.
2. **Accounts.** One estimator account per trainee, created from **Manage users**. Write each
   temporary password on a card; trainees choose their own at first sign-in (that is part of
   exercise 1). Create one *View only* account for the role demonstration.
3. **Files** for each trainee (copy them to a shared folder):

   | File in the repository | Give it to trainees as |
   |---|---|
   | `backend/tests/fixtures/generated/set_basic.pdf` | `Riverside MOB - Plumbing and Mechanical.pdf` (7 sheets) |
   | `backend/tests/fixtures/manual_takeoffs/estimator_a_single_sheet.xlsx` | `Estimator A - manual takeoff.xlsx` |
   | `backend/tests/fixtures/templates/acme_material_takeoff.xlsx` | `Company takeoff form.xlsx` |

4. **Dry run.** Do exercises 1–6 yourself once on the training install (about 25 minutes) so you
   know what trainees will see. Then delete your practice project (signed in as an admin:
   estimators can't delete projects).
5. **Room.** One computer per trainee with a current Chrome, Edge, Firefox or Safari and a mouse
   (a trackpad works but is slower for drawing). A projector for the facilitator.

## Agenda

| Time | Part | Format |
|---|---|---|
| 0:00 | Welcome, goals, what the app does and doesn't do | Talk, 5 min |
| 0:05 | Tour: projects, sheets, viewer, takeoff (optionally the demo video) | Demo, 10 min |
| 0:15 | Exercise 1: sign in, create a project, add the drawing set | Hands-on, 10 min |
| 0:25 | Exercise 2: the review queue and corrections | Hands-on, 15 min |
| 0:40 | Exercise 3: check the scale, calibrate | Hands-on, 10 min |
| 0:50 | Exercise 4: count by example | Hands-on, 5 min |
| 0:55 | Exercise 5: approve and export (with 5b: vertical pipe and heights) | Hands-on, 15 min |
| 1:10 | Exercise 6: compare with a manual takeoff (optional) | Hands-on, 10 min |
| 1:20 | Roles, history, questions; competency checklist | Discussion, 10 min |
| — | Administrator add-on (admins only) | Hands-on, 10 min |

A 60-minute session drops exercise 6 and shortens the tour to 5 minutes.

### Welcome (5 min)

Points to make:

- Estimator measures pipe by system, size and material and counts fittings, valves,
  specialties and fixtures from the drawing; it works out vertical pipe, couplings and hangers
  from rules you can see. The estimator checks and corrects, then approves. It is a takeoff to
  review, not a finished one.
- What the drawings don't say is shown, not hidden: items to review, lines marked *Needs data*
  (a missing size, an assumed height), sheets left out of the takeoff with the reason.
- In scope: plumbing and mechanical piping. Out of scope: sprinklers, electrical, HVAC ductwork
  quantities, pricing.
- Everything you change is recorded (who, what, when) and can be undone.

### Tour (10 min)

Show, on a project the facilitator prepared: the projects list (status, review progress), the
Sheets tab (groups, *In takeoff*, **Mark reviewed**, **Review next sheet**), the viewer (colors
per system, the items table, the inspector, **Needs review**), the Takeoff tab (**Before you
export**, the *Needs data* tile and badges, the **Valves & specialties** group, approval,
exports), Compare, Activity, Settings (heights for vertical pipe, hangers per material). Mention **Search or jump to…**
(**Ctrl+K** / **Cmd+K**) and the shortcuts sheet (**?** on any page).

## Exercises

Each exercise says what to do and what you should see. If what you see differs, ask: that is
exactly what the training is for.

### Exercise 1: sign in, create a project, add the drawings (10 min)

1. Sign in with the email and temporary password on your card. Choose your own password.
2. **New project**: name `Riverside MOB – <your initials>`, client `Hartwell Builders`.
3. Add `Riverside MOB - Plumbing and Mechanical.pdf`: drop it on the Sheets tab's box (*Drop the
   drawing set here, or choose a file*).

**You should see:** 7 sheets, sorted into Plumbing (P1.0A, P1.0B, P1.1), Mechanical (M1.0) and
Other sheets (cover, legend, schedules). The analysis takes a few seconds. P1.0A shows about
53 pipes and 19 fixtures. P1.0B's *to check* list says its restroom area is drawn enlarged on
P1.1 and counted there.

Point out: a sheet stamped *FOR REFERENCE ONLY* or noted as landlord or by-others work would
start with **In takeoff** off and say why on its card (the demo set has none).

4. Add the same file again with **Add drawings**. **You should see** a warning that it is
   already in the project; cancel it.

Point out: while a set is analysed, the progress line under the project's tabs has a **Stop**
button for an analysis that runs far too long or was started on the wrong file (the demo set
finishes before there is time to press it).

### Exercise 2: the review queue and corrections (15 min)

Open **P1.0A**.

1. Click **Needs review** (or press **N**). Read why the first item needs review.
2. Verify five items that need review with **Enter**, checking each against the drawing first. Watch the
   counter go down.
3. Find a pipe that needs review whose size you would label differently, change its size in the
   inspector, then press **Enter**.
4. Select any fixture and delete it (**Delete**). Then undo with **Ctrl+Z** (**Cmd+Z** on a Mac).
   It comes back.
5. Choose **Draw pipe** (**P**), set the system to *Domestic Cold Water* and the size to 3/4" in
   the bar at the top, and draw a short run with two clicks and a double-click. Select it, check
   its length in the inspector, then delete it.
6. With nothing selected, open **Line styles** in the inspector and find the line style read as
   *Sanitary / Waste*. (Don't change it; just see where you would.)
7. Open **Activity** for the project in another tab: your changes are listed with your name.

**You should see:** each verified item's status turns from *Needs review* to *Verified* in the
items table;
the size change, the deletion and its undo, and the drawn pipe appear in the sheet's
**History**.

### Exercise 3: check the scale, calibrate (10 min)

Still on **P1.0A** (scale `1/4" = 1'-0"`, read from the drawing).

1. Choose **Measure** (**M**) and measure the `30'-0"` dimension between grid lines 1 and 2 at
   the top of the plan: click one end, double-click the other. It reads about 30 feet.
2. Now simulate a half-size print: in the inspector's **Scale** section, click the `1/8"`
   preset. Look at the Systems list in the inspector: every length has doubled.
3. Fix it the way you would on a real reduced set: **Calibrate** (**K**), click both ends of
   the same `30'-0"` dimension, type `30'`, **Set scale**.

**You should see:** the scale back at about `1/4" = 1'-0"` (now *Set by you*; your two
clicks are never perfectly exact) and the lengths as before. Takeaway: on every sheet, check one dimension before trusting the lengths, and
calibrate when the print is reduced.

### Exercise 4: count by example (5 min)

Open **P1.0B** (titled *Plumbing Plan – Area B*). It has 7 roof drains.

1. Select one roof drain and delete it, as if the analysis had missed it.
2. Choose **Count by example** (**E**), drag a box tightly around another roof drain, choose
   *Roof Drain*, **This sheet**, **Find matches**.

**You should see:** the message *Found 7 matches — 6 were already counted*: only the deleted
one is added back. The Fixtures tab of the items table lists 7 roof drains again; nothing is
counted twice. (Try it once more: *All 7 matches were already counted*.)

### Exercise 5: approve and export (10 min)

1. Mark **P1.0A** and **P1.0B** reviewed (**Mark sheet reviewed** in the viewer, or **Mark
   reviewed** on the sheet card).
2. Open **Takeoff**. Read **Before you export**: which sheets still need review? Turn
   **Include existing work** on and off and watch the existing lines appear and go.
3. On a pipe line, click **Show on drawing** (the eye) to see its items on the drawing, then
   **Back to takeoff**.
4. **Approve takeoff** with the note `Training – bid set`.
5. Go back to P1.0A, change one pipe's size, and return to Takeoff. The approval now says
   *Changed since approval*. **Re-approve takeoff**.
6. **Export to Excel**. Open the workbook: find the approval stamp on the Summary tab and your
   changed pipe on the Items tab.
7. In **Settings** > **Excel template**, upload `Company takeoff form.xlsx`. Check the matched
   columns, then on Takeoff click **Export with Excel template** (the button now reads so; the
   standard workbook moves to the arrow next to it as **Export standard Excel workbook**).

**You should see:** an Excel file in the company's own layout (logo, header block and totals
kept), with one row per takeoff line in the columns you checked.

### Exercise 5b: vertical pipe and heights (5 min)

The demo store is one storey, so its vertical pipe comes from the riser diagrams on P1.1 and a
keyed note on P1.0A, at heights the app had to assume.

1. On **Takeoff**, read the **Needs data** tile and find a vertical line marked *Needs data:
   height assumed*. Hover it to read how it was worked out (*overhead piping 10'-0" to WC
   supply 1'-0"*).
2. Open **Settings** › **Vertical pipe** › **Single-storey heights**. Enter *Overhead piping*
   9, *Roof deck* 12.5 and *Below the slab* 1, then **Save changes**.
3. Back on **Takeoff**: the Vertical pipe figure changes, and the **Before you export** note
   about assumed heights now names fewer of them (the rough-in table and the vent above the
   roof are left).
4. The approval from exercise 5 now reads *Changed since approval*: the heights changed
   quantities. **Re-approve takeoff**.

**You should see:** vertical lengths that follow your heights, never the drawn line length.
Takeaway: on a one-storey job, enter the job's heights (and the rough-ins and receptor rims in
the table below them) before you trust or approve vertical pipe; a condensate drop to a mop sink
ends at the mop sink's **Receptor rim**.

### Exercise 6 (optional): compare with a manual takeoff (10 min)

1. On **Compare**, click **Add manual takeoff** and choose `Estimator A - manual takeoff.xlsx`.
   Open **Check columns…** (the `…` menu next to the file) to see how it was read.
2. Filter **Differences**. Find:
   - the floor drains: takeoff 7, manual 6 (the estimator missed one);
   - the 3/4" cold water valves: manual 4, takeoff 0 (*Only in manual*: they are not on these
     drawings);
   - the vent: manual has 2" where the drawing has 3" (a typing slip in the manual takeoff).
3. Open the floor-drain line on the drawing with **Show on drawing** (the eye), then **Back to
   comparison**.
4. Click **Open comparison report** and look at the acceptance checklist.

Takeaway: the comparison is how the team validates the app on a new kind of drawing set, line
by line, with each difference traceable to the drawing.

### Roles, history and questions (10–15 min)

- Sign in as the view-only account (or watch the facilitator do it): the same projects, no
  editing tools, a **View only** badge. Use it for project managers and reviewers.
- Show the **Activity** tab filtered by person, and an item's history in the inspector.
- Questions, then the competency checklist.

## Administrator add-on (10 min)

For the people who will manage the install ([Administrator guide](ADMIN_GUIDE.md)):

1. **Manage users** > **Add user** (role *View only*). Note the temporary password is shown
   once.
2. Change the new account's role to *Estimator*; in its `…` menu, **Reset password…**;
   **Deactivate…**, then **Reactivate**. Read the **Activity** list at the bottom of the page:
   **Accounts** shows what you just did, **Sign-ins** the trainees' first sign-ins.
3. Delete your practice project from its `…` menu on **Projects** (only admins can; an
   estimator sees *Delete project (admins only)*). **Activity** › **Deleted projects** keeps
   the record of it.
4. Show the backups: `deploy/ctl.sh status` and `deploy/ctl.sh backups` on the production
   install (nightly, verified, copied off-site), where the off-site copies go, and when the
   last test restore was done.
5. Show where the AI and its daily cap are set (`deploy/.env`), what *AI assist off* means,
   what the AI sends to Anthropic when it is on ([LLM.md › What leaves the server](LLM.md#what-leaves-the-server))
   and that `LLM_DISABLED=1` turns it off for everyone.
6. Show **Settings › Hangers** on an older project: it keeps one spacing until **Space hangers
   per material** is turned on.

## Competency checklist

Tick each item when the trainee has done it unaided. Keep the signed sheet with the training
record.

Trainee: ______________________  Date: ____________  Facilitator: ______________________

**Estimator**

- [ ] Signs in, chooses their own password, changes it from the account menu.
- [ ] Creates a project and adds a drawing set; knows which formats work (PDF, DXF, DWG R14
      to 2018 and later) and what happens when the same file is added twice.
- [ ] Explains the sheet groups and uses *In takeoff*.
- [ ] Works through **Needs review** with **N** and **Enter**, checking each item against the
      drawing.
- [ ] Corrects a system and a size, marks an item existing, deletes an item, undoes a change.
- [ ] Draws a missing pipe with the right system and size; counts a fixture; adds a fitting.
- [ ] Checks a sheet's scale with **Measure** against a dimension and calibrates a reduced
      print.
- [ ] Counts a symbol by example and confirms nothing was counted twice.
- [ ] Knows that riser and detail views are not to scale and are not measured; enters the
      job's heights for one-storey vertical pipe and explains *height assumed*.
- [ ] Explains why a sheet started out of the takeoff (reference, landlord or by-others work)
      and turns it back on when the work is in scope.
- [ ] Reads a reduced-print scale warning and confirms the scale against a dimension; on a
      sheet whose print size is not known (*Provisional*, lengths shown with ≈) calibrates or
      picks the print size.
- [ ] Finds the *Needs data* lines and the **Valves & specialties** group in the takeoff.
- [ ] Marks sheets reviewed; reads the takeoff's **Before you export** list and acts on it.
- [ ] Approves the takeoff with a note; recognizes *Changed since approval* and re-approves.
- [ ] Exports Excel, CSV (lines and items) and the marked-up PDF; finds a quantity's items on
      the drawing.
- [ ] Finds who changed an item and when (Activity tab, item history).
- [ ] (Optional) Adds a manual takeoff on Compare and explains an *Only in manual* line.

**Administrator** (admins only)

- [ ] Adds a user with the right role and hands over the temporary password safely.
- [ ] Resets a password, unlocks, deactivates and reactivates an account; reads the
      **Activity** (account changes, sign-ins, deleted projects); deletes a project.
- [ ] Runs a backup (`deploy/ctl.sh backup`), reads `deploy/ctl.sh status`, knows where the
      off-site copies go and how to restore.
- [ ] Knows where the AI key and the daily cap are set, what is sent to Anthropic when it is
      on, how to turn it off, and what to do when *AI assist off* appears.

## After the session

- Leave the training projects for a week so trainees can practise, then an admin deletes them
  (or the training install).
- Collect questions and anything that confused trainees; they become additions to the user
  guide.
- For the pilot on real projects: start each project with one estimator who completed this
  checklist, and use the Compare tab on the first job against their usual manual takeoff.
