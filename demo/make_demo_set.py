"""Build the synthetic demo drawing set used by record.mjs (monochrome CAD-style plot).

    backend/.venv/bin/python demo/make_demo_set.py demo/out/Meridian_Music_MEP_Set.pdf
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from tests.fixtures.synth import build  # noqa: E402

out = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "out" / "Meridian_Music_MEP_Set.pdf")
out.parent.mkdir(parents=True, exist_ok=True)
variant = build.Variant("demo_set", "Full set, monochrome CAD plot", build.ALL_SHEETS, build.RenderOptions(pen_mode="mono"))
pdf, _truth = build.render_variant(variant)
out.write_bytes(pdf)
print(out)
