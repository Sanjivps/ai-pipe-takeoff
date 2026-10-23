# Estimator — rules for anyone (or any coding agent) working in this repository

Start with `docs/HANDOFF.md`: current status, what is in flight, what to do next, questions for the
client. Then `README.md`, `docs/ARCHITECTURE.md`, `docs/REMAINING_WORK.md`.

## Never

- Commit the client's drawings (`samples/`, gitignored) or any render, crop or tile of them.
  Numbers and text about them are fine. Never upload them anywhere.
- Print or commit `backend/.env` (it holds the Anthropic API key).
- Add AGPL/GPL dependencies (PyMuPDF was removed for this). Permissive licences only; run
  `python3 scripts/generate_licenses.py` after changing dependencies.
- Add CI that runs on push or costs GitHub Actions minutes: the repository must stay on GitHub's
  free plan. CI runs on pull requests, nightly when `main` changed, and by hand.
- Touch the uncommitted files under `demo/` (another work stream).
- Tune the engine to the client's sheet names, coordinates or label strings.

## Always

- Run `make ci` (scripts/ci_local.sh) before pushing to `main`. Quick loops: backend
  `cd backend && LLM_DISABLED=1 .venv/bin/pytest -o addopts="" -q -m "not slow"`; frontend
  `cd frontend && npm run typecheck && npm run lint && npm run test && npm run build`.
- For engine changes, show before/after numbers on: `backend/scripts/check_accuracy.py` (synthetic
  sets vs `accuracy_baseline.json`), `backend/tests/fixtures/holdout/eval_holdout.py`, the client-set
  references in `backend/tests/fixtures/realset/` (the main target: `samples/vector_set.pdf`) and
  the client-scan table in `docs/SCANNED.md`. Nothing may regress. Reproduce new drafting
  conventions in the synthetic generator (`backend/tests/fixtures/synth`) and test on variants you
  did not tune on.
- Keep `docs/REMAINING_WORK.md` and `docs/HANDOFF.md` current when you finish a piece of work.
- Commit in small steps with explicit paths; write commit subjects that say what changed for the user.
- Collect questions for the client and ask them together at the end of a piece of work.

## Layout

- `backend/app/pipeline` — reading drawings (pdf_extract, ocr_text, stroke_text, raster_extract,
  pipe_network, fittings, fixtures, risers, components, scale_views, specs, legend, schedules)
- `backend/app/takeoff` — quantities (pipe, fittings, couplings, hangers, vertical pipe)
- `backend/app/api`, `backend/app/services`, `backend/app/exports`, `backend/app/benchmark`
- `backend/tests/fixtures/synth` — synthetic drawing generator with exact truth
- `backend/scripts` — evaluation (`evaluate.py`, `check_accuracy.py`, `eval_*`) and the client-set
  check tools in `backend/scripts/realset/`
- `frontend/src` — React app (`components/ui` primitives, `features/*` screens);
  design system in `docs/design/DESIGN_SYSTEM.md`
- `deploy/`, `docker-compose.prod.yml` — production kit (`docs/DEPLOYMENT.md`, `docs/OPERATIONS.md`)
