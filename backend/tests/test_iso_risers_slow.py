"""set_single printed to fit 11x17 with every glyph a filled outline (read with OCR): the
not-to-scale riser diagrams still give the truth's vertical pipe once the job's heights are entered
(Track H; the vector variants are in tests/test_iso_risers.py)."""
from __future__ import annotations

import pytest
from test_iso_risers import by_system_size, job_heights, truth_of

from tests.fixtures.synth import iso_nts, render_variant

pytestmark = pytest.mark.slow


def test_outlined_single_storey_risers(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import jobs
    from app.main import create_app
    from e2e_helpers import run_document

    for k, v in {"DATA_DIR": str(tmp_path), "DATABASE_URL": f"sqlite:///{tmp_path}/app.db", "LLM_DISABLED": "1",
                 "ANTHROPIC_API_KEY": "", "FRONTEND_DIST": str(tmp_path / "no-dist")}.items():
        monkeypatch.setenv(k, v)
    pdf, truth = render_variant(iso_nts.variants()["set_single_outlined"])
    path = tmp_path / "set_single_outlined.pdf"
    path.write_bytes(pdf)
    with TestClient(create_app()) as client:
        run = run_document(client, path, "set_single_outlined", timeout=1800.0)
        st = client.get(f"/api/projects/{run.project_id}/settings").json()
        st["vertical_heights"] = job_heights()
        assert client.put(f"/api/projects/{run.project_id}/settings", json=st).status_code == 200
        job = client.get(f"/api/projects/{run.project_id}/takeoff").json()
    jobs.wait_all(30)
    jobs.shutdown(wait=True)
    want = {k: round(v, 2) for k, v in truth_of(truth)["vertical_lf_by_system_size"].items()}
    assert by_system_size(job) == want
