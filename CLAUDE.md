# Estimator — rules for anyone (or any coding agent) working in this repository

Start with `README.md`, then `docs/ARCHITECTURE.md` and `CHANGELOG.md`.

## Never

- Commit real drawing sets (`samples/`, gitignored) or any render, crop or tile of them, or
  anything that names whose drawings they are. Never upload them anywhere.
- Print or commit `backend/.env` (it holds the Anthropic API key).
- Add AGPL/GPL dependencies (PyMuPDF was removed for this). Permissive licences only; run
  `python3 scripts/generate_licenses.py` after changing dependencies.
- Add CI that runs on every push: CI runs on pull requests, nightly when `main` changed, and by
  hand.
- Touch the uncommitted files under `demo/` (another work stream).
- Tune the engine to one set's sheet names, coordinates or label strings.

## Always

- Run `make ci` (scripts/ci_local.sh) before pushing to `main`. Quick loops: backend
  `cd backend && LLM_DISABLED=1 .venv/bin/pytest -o addopts="" -q -m "not slow"`; frontend
  `cd frontend && npm run typecheck && npm run lint && npm run test && npm run build`.
- For engine changes, show before/after numbers on `backend/scripts/check_accuracy.py` (synthetic
  sets vs `accuracy_baseline.json`), `backend/tests/fixtures/holdout/eval_holdout.py` and the
  scan table in `docs/SCANNED.md`. Nothing may regress. Reproduce new drafting conventions in the
  synthetic generator (`backend/tests/fixtures/synth`) and test on variants you did not tune on.
- Commit in small steps with explicit paths; write commit subjects that say what changed for the user.

## Layout

- `backend/app/pipeline` — reading drawings (pdf_extract, ocr_text, stroke_text, raster_extract,
  pipe_network, fittings, fixtures, risers, components, scale_views, specs, legend, schedules)
- `backend/app/takeoff` — quantities (pipe, fittings, couplings, hangers, vertical pipe)
- `backend/app/api`, `backend/app/services`, `backend/app/exports`, `backend/app/benchmark`
- `backend/tests/fixtures/synth` — synthetic drawing generator with exact truth
- `backend/scripts` — evaluation (`evaluate.py`, `check_accuracy.py`, `eval_*`)
- `frontend/src` — React app (`components/ui` primitives, `features/*` screens);
  design system in `docs/design/DESIGN_SYSTEM.md`
- `deploy/`, `docker-compose.prod.yml` — production kit (`docs/DEPLOYMENT.md`, `docs/OPERATIONS.md`)
