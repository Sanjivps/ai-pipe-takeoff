# Symbol detector for scanned drawings

A scanned sheet has no linework and no text layer, so the vector tools (fixture tags, legend
symbols, count-by-example on the PDF geometry) cannot see its symbols. The symbol detector
finds them in the **image**: water closets, lavatories, urinals, sinks, floor drains,
cleanouts, roof drains, water heaters and the other fixture types, plus inline components
(gate / ball / check / balancing valves, unions, P/T ports, Y-strainers). It returns boxes
in display-space points with a type and a score, like every other detector in the pipeline.

The model is trained **offline** and shipped as one ONNX file. It starts from a baseline
trained on synthetic drawings and improves as estimators review real projects: every symbol
an estimator verifies, edits or adds becomes a training example (see
[How reviewed projects become training data](#how-reviewed-projects-become-training-data)).

| Piece | Where | Needs |
|---|---|---|
| Inference (production) | `backend/app/pipeline/symbol_detector.py` | onnxruntime, numpy, OpenCV (already in `requirements.txt`) |
| Model file | `$DATA_DIR/models/symbol_detector.onnx` or `backend/models/` (`DETECTOR_MODEL`), **not in git** | — |
| Training data export | `backend/detector/export.py`, `backend/scripts/export_training_data.py` | the app database (no PyTorch) |
| Synthetic data | `backend/detector/symbols.py`, `backend/detector/synth.py` | the synthetic drawing generator in `backend/tests/fixtures/synth` (imported, not modified) |
| Training, ONNX export | `backend/detector/model.py`, `train.py`, `configs/baseline.json`, `backend/scripts/train_detector.py` | `requirements-train.txt` (PyTorch) |
| Tests | `backend/tests/test_symbol_detector.py` | the PyTorch test is skipped when PyTorch is not installed |

## Licensing

The code is handed over closed-source, so only permissively licensed components are used:

* **PyTorch** (BSD-3-Clause), training only; **ONNX** (Apache-2.0) and **onnxscript** (MIT) for the
  export, training only; **onnxruntime** (MIT) for inference, already a runtime dependency for the OCR.
* The network is **our own implementation** of an anchor-free, CenterNet-style detector
  ("Objects as Points", Zhou et al., 2019 — the method, not their code) in plain PyTorch. No
  `ultralytics` (AGPL-3.0), no GPL YOLO forks, no third-party detection code.
* **No pretrained weights**: the network is trained from scratch, so no third-party weight or
  dataset licence (ImageNet, COCO) applies. Drawings are one-channel line art; photo-trained
  backbones would bring little.
* The trained model file is derived from the synthetic library and, after retraining, from
  the client's reviewed drawings: it belongs with the client's data. Keep it, and any
  exported dataset, out of public places.

## The model

| | |
|---|---|
| Architecture | CenterNet-style, anchor free: depthwise-separable residual backbone to 1/32, top-down feature pyramid back to 1/4, three heads (per-class centre heatmap, log box size, sub-cell offset). ≈ 0.35 M parameters, 1.4 MB ONNX |
| Input | gray sheet image at **150 dpi** (the stored sheet renders), ink = `1 − gray/255` |
| Tiles | 640 × 640 px with 160 px overlap (larger than the largest symbol, ~150 px); each tile keeps only detections centred in its *core*, then per-class NMS (IoU 0.5) and a class-agnostic pass (IoU 0.8) |
| Output | `[{"bbox_pt": [x0, y0, x1, y1], "type": "water_closet", "score": 0.93}, …]`, best first |
| Speed | an 11×17 sheet (2550 × 1650 px at 150 dpi, 20 tiles): 2.5–5 s measured on a heavily loaded laptop CPU (4 threads), less on an idle one |
| Metadata | `symbol_detector.json` next to the model (also embedded in the ONNX file): version, classes, working resolution, tile size, default threshold, data sources and example counts, measured mAP, training history |

Classes are the fixture types of `app.systems.FIXTURE_TYPES` (`other` excluded) and the
in-line component types of `app.systems.COMPONENT_TYPES` (the generic `valve` excluded), so
detections use the same codes as `app.pipeline.components`. Butterfly valves have no symbol in
the synthetic library: they are learned from reviewed projects only. A model only knows the classes it saw
examples of; its own list is in its metadata.

### Using it

```python
from app.pipeline import symbol_detector as sd

sd.available()                        # False until a model is installed: nothing breaks
dets = sd.detect_symbols(sheet_png, page)          # page = PageData or (width_pt, height_pt)
dets = sd.detect_symbols(sheet_png, page, threshold=0.5, classes=["floor_drain"], region=view.bbox)
fixtures = sd.to_detected_fixtures(dets, views)    # DetectedFixture(source="symbol"); components and
                                                   # symbols in riser/detail views left out
sd.model_info()                                    # version, classes, measured accuracy
```

With no model installed `detect_symbols` returns `[]`; a corrupt model file is logged and
treated as absent. The session is created once per model file (reloaded when the file
changes) and is safe to call from several worker threads.

**Install a model:** copy `symbol_detector.onnx` and `symbol_detector.json` to
`$DATA_DIR/models/` (Docker: the `/data` volume, so `/data/models/`), or point
`DETECTOR_MODEL` at the `.onnx` file. `backend/models/` is the development location
(`train_detector.py --install`). Restart is not needed. To roll back, put the previous file
back (keep old models with their `.json`).

**An installed model is used automatically**: the scanned-sheet front end
(`raster_extract.add_detected_symbols`) adds every detection scoring ≥ 0.5 to the sheet as a
fixture or an in-line component. The synthetic baseline is therefore **parked, not installed**:
it is kept at `backend/models/baseline-v2/symbol_detector.onnx` (git-ignored; rebuild it with
the command under [Retraining](#retraining)), where the default lookup does not find it. Try
it with `DETECTOR_MODEL=models/baseline-v2/symbol_detector.onnx`; install a model only after it
has been retrained on reviewed client sheets and its held-out reviewed-tile mAP is acceptable
(see [Measured accuracy](#measured-accuracy-baseline-model)).

> Wiring into the pipeline: the scanned-sheet front end (`raster_extract.py`, the
> `SCAN_DETECTION` setting) is the intended caller — run `detect_symbols` on the sheet render
> of each analyzable scanned sheet, add `to_detected_fixtures(...)` to the sheet's fixtures and
> hand the component detections to the inline-component step (they take the system and size
> of the pipe they sit on). Detections on legend, schedule and cover sheets should be dropped
> (legends *draw* every symbol).

## How reviewed projects become training data

`backend/scripts/export_training_data.py` reads the app database (read-only) and writes a
tile dataset:

* **Trusted sheets** — the estimator marked the sheet *reviewed*, or the project's takeoff is
  *approved* (and the sheet is included): every fixture and inline component still on the
  sheet is a label. Detections the estimator deleted are gone, so what is left was accepted.
* **Partly reviewed sheets** — only items an estimator *verified*, *edited* or *drew by hand*
  are labels; the other automatic detections become **ignore regions** (training neither
  rewards nor punishes anything there), and only tiles that hold a label are exported.
* Sheets with nothing reviewed are skipped. Items of type `other` or an unknown type become
  ignore regions.
* Fixtures carry their box. Inline components are fittings at a point on a pipe: they use the
  symbol box `app.pipeline.components` records in `meta.bbox`, and components an estimator
  added by hand get a 10 pt box around the point (`--component-box-pt`).
* The sheet image (`pages/page_NNN.png`, the 150 dpi render or scan) is cut into the same
  640 px tiles with 160 px overlap that inference uses. A box cut by a tile edge stays a label
  when ≥ 60 % of it is inside, otherwise it becomes an ignore region. Trusted sheets also give
  up to 6 tiles **without** symbols, the inkiest first (title blocks, stamps, logos,
  equipment: the false positives the model must unlearn).

Output (`backend/datasets/reviewed/` by default, git-ignored): `annotations.json` in COCO
form (`iscrowd: 1` marks an ignore box; every image records its project, sheet and tile
origin) and 8-bit PNG tiles. **The tiles are client drawings**: keep them on the server or an
encrypted disk, never in git, and delete them with the project data when asked.

```bash
backend/.venv/bin/python backend/scripts/export_training_data.py --out backend/datasets/reviewed
# {"projects": 3, "sheets": 21, "sheets_trusted": 18, "sheets_partial": 3, "tiles": 260,
#  "symbols": {"water_closet": 118, "floor_drain": 64, ...}, "labels": {...}, ...}
```

`symbols` counts distinct labeled symbols; `labels` counts them per tile (a symbol in a tile
overlap is in two tiles).

## Retraining

```bash
backend/.venv/bin/pip install -r backend/requirements-train.txt      # once: PyTorch, ONNX (~600 MB)
OMP_NUM_THREADS=4 backend/.venv/bin/python backend/scripts/train_detector.py \
    --dataset backend/datasets/reviewed --out backend/runs/reviewed-$(date +%Y%m%d) [--install]
```

* Data: the synthetic stream (weight 1.0) plus the reviewed tiles (weight 0.5) and the
  synthetic raster set's training sheet (0.15), mixed per batch. Reviewed tiles are randomly
  cropped to 384 px, rescaled ±15–20 %, rotated by 90° steps, mirrored and half of them get
  extra scan noise. `--no-synthetic` trains on the reviewed data only (not recommended until
  there are thousands of examples).
* Hold-out: 15 % of the reviewed **sheets** (by sheet id, stable between runs) never train and
  are the validation set; as soon as there are ≥ 50 such tiles the model is selected on them
  instead of on synthetic tiles. The synthetic raster set's held-out sheets (P1.0A, P1.1, M1.0,
  MP1.0, G0.0) are evaluated through the production inference code at the end.
* Optimizer AdamW (lr 2e-3, warm-up 300 iterations, cosine decay over 11 epochs of 400
  iterations), batch 32, validation every epoch, early stopping after 5 epochs without
  improvement, a 40 min wall-clock budget
  (`--minutes`), best weights kept. Seeds are fixed (data streams are reproducible per worker;
  GPU kernels can still differ in the last bits between runs).
* Outputs in `--out`: `symbol_detector.onnx`, `symbol_detector.json` (metrics, history, data
  sources, per-class example counts) and `best.pt` (PyTorch weights, to resume or fine-tune).
  The export is checked: onnxruntime must reproduce PyTorch's heatmap (max difference ~1e-6).
* Compare the new `metrics` with the installed model's (`sd.model_info()["metrics"]`) before
  installing it: the held-out reviewed-tile mAP@0.5 is the number that matters for real scans.

To rebuild the baseline model (same recipe and seed; parked, not installed, see above):

```bash
OMP_NUM_THREADS=4 backend/.venv/bin/python backend/scripts/train_detector.py --out backend/models/baseline-v2
```

## How many examples per class

Rules of thumb for this small model fine-tuned on top of the synthetic baseline (to be
confirmed by the held-out numbers as data accumulates):

| Verified examples of a class (across ≥ 3 sheets) | What to expect on scans of that drafting style |
|---|---|
| < 15 | Not learnable yet: keep using count-by-example and tags for it |
| 30–50 | Usable as a *suggestion* (estimator confirms); AP typically 0.6–0.8 |
| 100–200 | Reliable for the common fixtures (AP ≥ 0.9 on clean scans) |
| 300+ per class, several offices / CAD standards | Robust to new drafting styles |

* Variety matters more than volume: 50 water closets from five projects beat 200 from one sheet.
* Small inline components (unions, P/T ports: 10–20 px at 150 dpi on a half-size print) need
  roughly twice as many examples as fixtures, and their boxes come from points (10 pt squares).
* A typical restroom-heavy sheet gives 20–40 fixtures; 10–20 reviewed plan sheets cover the
  common fixture classes, 30–50 cover valves and the rarer fixtures.
* Retrain when a few new projects have been reviewed (each run is under an hour); there is no
  need to retrain per project.

## Costs

* **Training on the office machine**: the baseline trains in ≤ 40 min on an Apple M-series laptop
  (MPS GPU); a few thousand reviewed tiles add little. A CPU-only machine is several times slower
  (plan for a few hours, or reduce `--minutes` and accept a weaker model).
* **Rented GPU (optional)**: any single NVIDIA GPU instance (T4 / L4 / A10 class, roughly
  $0.5–1.5 per hour on demand at the time of writing) finishes a run in 15–30 min, i.e. a few
  dollars per retraining including setup. Install the CUDA build of PyTorch from pytorch.org,
  copy `backend/` and the dataset, run the same command, copy the two model files back. Delete
  the dataset from the rented machine afterwards.
* **Inference**: free (local CPU, a few seconds per sheet), no AI calls.
* **Disk**: PyTorch ~600 MB in the training virtualenv only; the model ~1.4 MB; a dataset ~0.2 MB
  per tile (a 50-sheet export ≈ 100–200 MB).

## Measured accuracy (baseline model)

Baseline `baseline-20261021-2000` (v2): synthetic data only, 4,400 iterations × 32 tiles, 35 min
on an Apple M3 Pro GPU (MPS) on a heavily shared machine, best epoch 10 of 11, onnxruntime
reproduces PyTorch to 3e-7. 25 classes (every class the symbol library draws). Numbers at the
default threshold 0.35; IoU 0.5.

| Evaluation set | mAP@0.5 | Precision | Recall | TP / FP / FN |
|---|---:|---:|---:|---|
| Held-out synthetic tiles (400 tiles, unseen seed) | 0.865 | 0.857 | 0.836 | 1244 / 207 / 245 |
| `set_raster` held-out sheets P1.0A, P1.1, M1.0, G0.0 (half-size 170 dpi scan, never trained on; whole sheets through `detect_symbols`) | **0.823** | 0.686 | 0.727 | 24 / 11 / 9 |
| &nbsp;&nbsp;P1.0A (19 fixtures) | 0.763 | 0.688 | 0.579 | 11 / 5 / 8 |
| &nbsp;&nbsp;P1.1 (14 plan fixtures; riser-view tags ignored) | 0.857 | 0.867 | 0.929 | 13 / 2 / 1 |
| &nbsp;&nbsp;M1.0 / G0.0 (no plumbing symbols) | – | – | – | 0 / 4 + 0 / 0 |
| **Client scan** (`scan_set.pdf`, hand-checked, see below) | not measurable | ≈ 0 | unknown | P1.0A: 0 of 24 detections are plumbing symbols |

Per class on the held-out `set_raster` sheets: lavatory 8/8, drinking fountain 2/2, water heater
2/2, sink, mop sink and expansion tank 1/1, floor drain 4/5, urinal 1/2, **water closet 4/9**
(found, but the box covers the bowl without the tank, which merges with the wall line: IoU
< 0.5), cleanout 0/2 (tiny: 12 px).

The first run (v1, same recipe without wall-mounted fixtures, mechanical-equipment clutter or
hexagon tags) scored 0.754 mAP on the same sheets (precision 0.60, recall 0.79; 9 false symbols
on M1.0, mostly condenser fans read as expansion tanks). v2's added clutter was chosen after
looking at v1's errors on these held-out sheets, so v2's 0.82 is slightly optimistic.

**On the client's real scan the synthetic baseline is not useful yet.** On the 18-sheet
`scan_set.pdf` it reports 279 symbols; hand-checking every detection on P1.0A found no
plumbing symbol among them — they are the engineer's stamp, the tenant's logo, RTU and
condensing-unit boxes, fan symbols, revision clouds, tags and door frames — and the text-only
sheets (specifications, schedules) still get 5–18 detections each. Of the 316 detections on
the full-quality print of the same set, 200 are found again on the scan at the same place
and type (63 %), so the scan quality itself is not the main obstacle; the drafting style is.
The client's symbols and its title-block furniture are simply not in the synthetic library.
This is the expected outcome for a synthetic-only baseline and the reason the export from
reviewed projects exists: **retrain once 10–20 reviewed client sheets exist** (see the table
above), and keep detector output as *suggestions* (review status) until the held-out
reviewed-tile mAP says otherwise. The model metadata records this
(`validated_on_reviewed_data: false`, `real_scan_check`).

Until then, callers should use the detector only on analyzable plan sheets (never legend,
schedule, specification or cover sheets) and inside plan views.

**How detections are stored.** On a traced scan, `raster_extract.add_detected_symbols` adds the
detector's fixtures and in-line components as *suggestions*: source `detector`, confidence
capped below the review bar, `meta.suggestion = "detector"` and `meta.score`. They are always in
the sheet's review queue and are **not counted in the takeoff** until an estimator accepts one
(marks it verified or edits it); deleting one dismisses it. The takeoff warns while
suggestions are waiting. Set `DETECTOR_AUTO_COUNT=true` (backend setting, default off) to count
them right away as ordinary low-confidence detections, only once a model has been validated on
held-out reviewed projects.

## Tests

`backend/tests/test_symbol_detector.py`: tile coverage and core ownership, NMS, heatmap
decoding, inference with a mocked onnxruntime session (tiling, scaling to points,
de-duplication across tile overlaps, filters), the no-model and broken-model paths, the
default model location, conversion to `DetectedFixture`, box transforms and COCO round trip,
the export from a test database (trusted, partly reviewed and skipped sheets, approvals,
ignore regions, component boxes), the symbol library and the synthetic generator
(deterministic, every label visible), `set_raster` truth images, the mAP metric, and — when
PyTorch is installed — a tiny model trained in the test, exported to ONNX and run through
`detect_symbols`.
