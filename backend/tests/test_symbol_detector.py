"""Symbol detector: tiling / NMS / decoding, inference through onnxruntime (mocked session
and, when PyTorch is installed, a tiny model trained and exported in the test), the
no-model path, training-data export from reviewed projects, the synthetic generator and
the mAP metric."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import cv2
import numpy as np
import pytest

from app import db
from app.config import reset_settings
from app.pipeline import symbol_detector as sd


@pytest.fixture(autouse=True)
def _fresh_model_cache(monkeypatch, tmp_path):
    # never pick up a model installed on the developer machine
    monkeypatch.setenv("DETECTOR_MODEL", str(tmp_path / "no-model.onnx"))
    reset_settings()
    sd._CACHE.clear()
    yield
    sd._CACHE.clear()
    reset_settings()


# ============================================================================ tiling / NMS / decode
@pytest.mark.parametrize("length,tile,overlap", [(100, 640, 160), (640, 640, 160), (641, 640, 160), (2550, 640, 160),
                                                 (1650, 640, 160), (1000, 384, 96)])
def test_tiles_cover_the_axis_and_cores_partition_it(length, tile, overlap):
    starts = sd.tile_starts(length, tile, overlap)
    cores = sd.tile_cores(starts, tile, length)
    assert starts[0] == 0
    assert starts[-1] + tile >= length
    assert all(b - a <= tile - overlap for a, b in zip(starts, starts[1:]))
    assert cores[0][0] == 0 and cores[-1][1] >= length
    for (a0, a1), (b0, b1) in zip(cores, cores[1:]):
        assert a1 == b0  # no gap, no double ownership
    # an object up to `overlap` px wide centred in a core is entirely inside that tile
    for s, (c0, c1) in zip(starts, cores):
        assert c0 - overlap / 2 >= s - 1e-9 or s == 0
        assert c1 + overlap / 2 <= s + tile + 1e-9 or s + tile >= length


def test_tile_grid_small_image_is_one_padded_tile():
    grid = sd.tile_grid(300, 200, 640, 160)
    assert len(grid) == 1 and (grid[0].x0, grid[0].y0) == (0, 0)
    ink = np.ones((200, 300), np.float32)
    t = sd.crop_tile(ink, grid[0], 640)
    assert t.shape == (640, 640) and t[:200, :300].min() == 1 and t[200:].max() == 0 and t[:, 300:].max() == 0


def test_nms_keeps_best_of_overlapping_boxes():
    boxes = np.array([[0, 0, 10, 10], [1, 1, 11, 11], [50, 50, 60, 60], [0, 0, 10, 10.5]])
    scores = np.array([0.6, 0.9, 0.5, 0.7])
    assert sd.nms(boxes, scores, 0.5) == [1, 2]
    assert sorted(sd.nms(boxes, scores, 0.99)) == [0, 1, 2, 3]
    assert sd.nms(np.zeros((0, 4)), np.zeros(0)) == []


def test_postprocess_per_class_then_agnostic():
    boxes = np.array([[0, 0, 10, 10], [0, 0, 10, 10], [0.2, 0, 10, 10], [30, 30, 40, 40]], dtype=float)
    scores = np.array([0.9, 0.8, 0.3, 0.7])
    classes = np.array([0, 1, 0, 0])
    keep = sd.postprocess(boxes, scores, classes)
    # same symbol read as class 0 and class 1: the agnostic pass keeps the surer class
    assert sorted(keep) == [0, 3]


def test_decode_peak_to_box():
    C, h, w, stride = 3, 20, 20, 4
    hm = np.zeros((C, h, w), np.float32)
    size = np.zeros((2, h, w), np.float32)
    off = np.zeros((2, h, w), np.float32)
    hm[2, 5, 7] = 0.9
    hm[2, 5, 8] = 0.5  # neighbour of the peak: not a local maximum
    hm[0, 15, 15] = 0.2  # below threshold
    size[:, 5, 7] = (np.log(24.0), np.log(12.0))
    off[:, 5, 7] = (0.5, 0.25)
    boxes, scores, cls = sd.decode(hm, size, off, stride=stride, threshold=0.3)
    assert list(cls) == [2] and scores[0] == pytest.approx(0.9)
    cx, cy = (7 + 0.5) * 4, (5 + 0.25) * 4
    assert boxes[0] == pytest.approx([cx - 12, cy - 6, cx + 12, cy + 6])


# ============================================================================ inference (mocked session)
class _Arg:
    def __init__(self, name):
        self.name = name


class FakeSession:
    """Stands in for onnxruntime: finds filled squares (ink > 0.5) in each tile and reports
    each as a 'floor_drain' centred on the square, like a perfect detector would."""

    stride = 4

    def __init__(self):
        self.calls = 0

    def get_inputs(self):
        return [_Arg("image")]

    def get_outputs(self):
        return [_Arg("heatmap"), _Arg("size"), _Arg("offset")]

    def run(self, names, feeds):
        x = feeds["image"]
        n, _, H, W = x.shape
        self.calls += n
        g = H // self.stride
        hm = np.zeros((n, 2, g, g), np.float32)
        size = np.zeros((n, 2, g, g), np.float32)
        off = np.zeros((n, 2, g, g), np.float32)
        for i in range(n):
            m = (x[i, 0] > 0.5).astype(np.uint8)
            k, lab, stats, cent = cv2.connectedComponentsWithStats(m)
            for j in range(1, k):
                x0, y0, w, h, _ = stats[j]
                cx, cy = x0 + w / 2.0, y0 + h / 2.0
                gx, gy = int(cx // self.stride), int(cy // self.stride)
                hm[i, 1, gy, gx] = 0.95
                size[i, :, gy, gx] = (np.log(w), np.log(h))
                off[i, :, gy, gx] = (cx / self.stride - gx, cy / self.stride - gy)
        return [hm, size, off]


def _install_fake(tmp_path, monkeypatch, tile=128, overlap=48):
    model = tmp_path / "fake.onnx"
    model.write_bytes(b"not a real model")
    model.with_suffix(".json").write_text(json.dumps({
        "format": sd.MODEL_FORMAT, "classes": ["water_closet", "floor_drain"], "px_per_pt": 2.0, "stride": 4,
        "tile": tile, "overlap": overlap, "threshold": 0.4, "version": "test"}))
    fake = FakeSession()
    monkeypatch.setattr(sd, "_new_session", lambda path: fake)
    monkeypatch.setenv("DETECTOR_MODEL", str(model))
    reset_settings()
    return model, fake


def test_detect_symbols_tiles_scales_and_deduplicates(tmp_path, monkeypatch):
    model, fake = _install_fake(tmp_path, monkeypatch)
    # sheet 200 x 150 pt drawn at 4 px/pt (the model works at 2 px/pt: image is halved)
    img = np.full((600, 800), 255, np.uint8)
    squares_pt = [(20, 20, 30, 30), (95, 40, 105, 52), (40, 100, 52, 110), (150, 120, 160, 128)]
    for x0, y0, x1, y1 in squares_pt:
        img[y0 * 4:y1 * 4, x0 * 4:x1 * 4] = 0
    path = tmp_path / "sheet.png"
    cv2.imwrite(str(path), img)
    assert sd.available()
    dets = sd.detect_symbols(path, (200.0, 150.0))
    assert fake.calls > 1  # really tiled (400 x 300 px at 2 px/pt, 128 px tiles)
    got = sorted(tuple(d["bbox_pt"]) for d in dets)
    assert len(got) == len(squares_pt)  # squares in tile overlaps are reported once
    for g, want in zip(got, sorted(squares_pt)):
        assert g == pytest.approx(want, abs=0.6)
    assert {d["type"] for d in dets} == {"floor_drain"}
    assert all(0.9 < d["score"] <= 1 for d in dets)
    # filters: classes, region, threshold
    assert sd.detect_symbols(path, (200.0, 150.0), classes=["water_closet"]) == []
    assert len(sd.detect_symbols(path, (200.0, 150.0), region=(0, 0, 60, 60))) == 1
    assert sd.detect_symbols(path, (200.0, 150.0), threshold=0.99) == []
    info = sd.model_info()
    assert info["classes"] == ["water_closet", "floor_drain"] and info["version"] == "test"


def test_detect_symbols_accepts_arrays_and_page_objects(tmp_path, monkeypatch):
    _install_fake(tmp_path, monkeypatch)
    img = np.full((300, 400, 3), 255, np.uint8)  # 2 px/pt already, RGB
    img[100:120, 200:220] = 0

    class Page:
        width, height = 200.0, 150.0

    dets = sd.detect_symbols(img, Page())
    assert len(dets) == 1 and dets[0]["bbox_pt"] == pytest.approx([100, 50, 110, 60], abs=0.6)


def test_no_model_installed_returns_nothing(tmp_path, monkeypatch):
    img = tmp_path / "sheet.png"
    cv2.imwrite(str(img), np.full((100, 100), 255, np.uint8))
    assert sd.default_model_path() is None
    assert not sd.available()
    assert sd.model_info() is None
    assert sd.detect_symbols(img, (48.0, 48.0)) == []
    # a broken model file is logged and treated as absent, never raised
    bad = tmp_path / "bad.onnx"
    bad.write_bytes(b"garbage")
    assert sd.detect_symbols(img, (48.0, 48.0), model_path=bad) == []


def test_default_model_location_in_data_dir(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "models").mkdir(parents=True)
    (data / "models" / sd.MODEL_FILENAME).write_bytes(b"x")
    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.setenv("DETECTOR_MODEL", "")
    reset_settings()
    assert sd.default_model_path() == data / "models" / sd.MODEL_FILENAME


def test_to_detected_fixtures_skips_components_and_riser_views():
    from app.pipeline.types import View

    views = [View(id=0, bbox=(0, 0, 100, 100), kind="plan"), View(id=1, bbox=(100, 0, 200, 100), kind="riser")]
    dets = [{"bbox_pt": [10, 10, 20, 20], "type": "floor_drain", "score": 0.8},
            {"bbox_pt": [30, 30, 40, 36], "type": "ball_valve", "score": 0.9},
            {"bbox_pt": [150, 10, 160, 20], "type": "water_closet", "score": 0.9},
            {"bbox_pt": [300, 300, 310, 310], "type": "roof_drain", "score": 0.5}]
    out = sd.to_detected_fixtures(dets, views)
    assert [(f.type, f.view_id, f.source) for f in out] == [("floor_drain", 0, "symbol"), ("roof_drain", None, "symbol")]
    assert out[0].confidence == pytest.approx(0.8) and out[1].system == "STORM"


# ============================================================================ datasets
def _labeled(w=300, h=200):
    from detector.dataset import LabeledImage

    im = np.full((h, w), 255, np.uint8)
    im[20:40, 30:70] = 0  # box A
    im[150:190, 250:290] = 0  # box B (near the corner)
    return LabeledImage(im, np.array([[30, 20, 70, 40], [250, 150, 290, 190]], float), ["sink", "union"],
                        np.array([[100, 100, 120, 120]], float))


@pytest.mark.parametrize("k,flip", [(0, False), (1, False), (2, True), (3, True), (1, True)])
def test_rot_flip_moves_boxes_with_pixels(k, flip):
    from detector.dataset import rot_flip

    out = rot_flip(_labeled(), k, flip)
    for b in out.boxes:
        x0, y0, x1, y1 = (int(round(v)) for v in b)
        assert out.image[y0:y1, x0:x1].max() == 0  # the box covers the ink
        assert (out.image == 0).sum() == 40 * 20 + 40 * 40
    assert out.labels == ["sink", "union"]


def test_crop_and_tiles_turn_cut_boxes_into_ignore():
    from detector.dataset import crop, tiles

    c = crop(_labeled(), 40, 0, 200, 100)  # cuts box A (only 75% visible -> label), drops B
    assert c.labels == ["sink"] and c.boxes[0] == pytest.approx([0, 20, 30, 40])
    c2 = crop(_labeled(), 60, 0, 200, 100)  # 25% of A visible -> ignore
    assert c2.labels == [] and c2.ignore == pytest.approx(np.array([[0, 20, 10, 40]]))  # the old ignore box is outside
    parts = tiles(_labeled(), 128, 32)
    assert sum(len(p.labels) for _, p in parts) >= 2
    assert all(p.image.shape == (128, 128) for _, p in parts)


def test_coco_roundtrip(tmp_path):
    from detector.dataset import CocoDataset, CocoWriter

    with CocoWriter(tmp_path / "ds", ["sink", "union"], {"note": "t"}) as w:
        w.add("a", _labeled(), sheet_id="s1")
        im = _labeled()
        im.labels = ["sink", "mystery"]  # unknown class -> ignore
        w.add("b", im, sheet_id="s2")
    ds = CocoDataset(tmp_path / "ds")
    assert len(ds) == 2 and ds.class_counts() == {"sink": 2, "union": 1}
    a, b = ds.load(0), ds.load(1)
    assert a.labels == ["sink", "union"] and a.boxes == pytest.approx(_labeled().boxes)
    assert len(a.ignore) == 1 and len(b.ignore) == 2 and a.meta["sheet_id"] == "s1"
    assert a.image.shape == (200, 300)


def test_class_vocabulary():
    from detector.classes import ALL_CLASSES, normalize

    assert "water_closet" in ALL_CLASSES and "ball_valve" in ALL_CLASSES and "other" not in ALL_CLASSES
    assert normalize("Ball Valve") == "ball_valve" and normalize("valve_check") == "check_valve"
    assert normalize("other") is None and normalize(None) is None and normalize("elbow_90") is None


# ============================================================================ export from reviewed projects
def _hex() -> str:
    return uuid.uuid4().hex


def test_export_reviewed_projects(data_dir, tmp_path, monkeypatch):
    from app import models, storage
    from app.models_audit import TakeoffApproval
    from detector.dataset import CocoDataset
    from detector.export import export_reviewed

    reset_settings()
    db.reset_engine()
    db.init_db()
    s = db.new_session()
    try:
        def project(name: str) -> tuple[str, str]:
            p = models.Project(id=_hex(), name=name)
            d = models.Document(id=_hex(), project_id=p.id, filename="set.pdf")
            s.add_all([p, d])
            return p.id, d.id

        def sheet(pid: str, did: str, idx: int, *, reviewed: bool = False) -> models.Sheet:
            # 400 x 300 pt sheet rendered at 150 dpi; squares drawn where fixtures are
            k = 150 / 72
            img = np.full((round(300 * k), round(400 * k)), 255, np.uint8)
            for x0, y0 in ((50, 50), (200, 100), (300, 200)):
                img[round(y0 * k):round((y0 + 12) * k), round(x0 * k):round((x0 + 12) * k)] = 0
            ddir = storage.document_dir(pid, did)
            (ddir / "pages").mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(ddir / "pages" / f"page_{idx:03d}.png"), img)
            sh = models.Sheet(id=_hex(), project_id=pid, document_id=did, page_index=idx, width=400.0, height=300.0,
                              image_path=f"pages/page_{idx:03d}.png", thumb_path="pages/thumb.png", image_dpi=150,
                              reviewed=reviewed)
            s.add(sh)
            return sh

        def fixture(sh, x, y, type_, status="auto", source="auto"):
            s.add(models.Fixture(id=_hex(), sheet_id=sh.id, bbox=[x, y, x + 12, y + 12], type=type_, status=status,
                                 source=source))

        p1, d1 = project("reviewed")
        a = sheet(p1, d1, 0, reviewed=True)  # trusted: every remaining item is a label
        fixture(a, 50, 50, "floor_drain")
        fixture(a, 200, 100, "lavatory", status="verified")
        fixture(a, 300, 200, "other")  # unknown type -> ignore
        b = sheet(p1, d1, 1)  # partly reviewed: only verified / manual items
        fixture(b, 50, 50, "floor_drain")  # auto, alone in its tiles -> not exported
        fixture(b, 230, 100, "lavatory")  # auto next to a label -> an ignore box in that tile
        fixture(b, 200, 100, "cleanout", source="manual")
        s.add(models.Fitting(id=_hex(), sheet_id=b.id, x=306.0, y=206.0, type="ball_valve", status="edited"))
        s.add(models.Fitting(id=_hex(), sheet_id=b.id, x=100.0, y=250.0, type="elbow_90", status="verified"))
        s.add(models.Fitting(id=_hex(), sheet_id=b.id, x=210.0, y=150.0, type="check_valve", status="verified",
                             meta={"detector": "geometry", "bbox": [203.0, 146.0, 217.0, 155.0]}))
        c = sheet(p1, d1, 2)  # nothing reviewed -> skipped
        fixture(c, 50, 50, "floor_drain")
        p2, d2 = project("approved")
        e = sheet(p2, d2, 0)  # takeoff approved -> trusted
        fixture(e, 50, 50, "water_closet")
        s.add(TakeoffApproval(project_id=p2, approved_by_name="Est", takeoff_hash="x"))
        p3, d3 = project("not selected")
        fixture(sheet(p3, d3, 0, reviewed=True), 50, 50, "urinal")
        s.commit()
        summary = export_reviewed(tmp_path / "ds", [p1, p2], tile=384, overlap=96, negatives_per_sheet=1)
    finally:
        s.close()
        db.reset_engine()

    assert summary["projects"] == 2
    assert (summary["sheets"], summary["sheets_trusted"], summary["sheets_partial"]) == (3, 2, 1)
    assert summary["sheets_skipped"] == 1
    assert summary["symbols"] == {"floor_drain": 1, "lavatory": 1, "cleanout": 1, "ball_valve": 1, "check_valve": 1,
                                  "water_closet": 1}
    ds = CocoDataset(tmp_path / "ds")
    found: dict[str, set] = {}
    for i in range(len(ds)):
        im = ds.load(i)
        assert im.image.shape == (384, 384)
        sid = im.meta["sheet_id"]
        for bx, lab in zip(im.boxes, im.labels):
            ox, oy = im.meta["tile"]
            found.setdefault(sid, set()).add((lab, round((bx[0] + ox) / (150 / 72)), round((bx[1] + oy) / (150 / 72))))
    assert found[a.id] == {("floor_drain", 50, 50), ("lavatory", 200, 100)}
    assert found[b.id] == {("cleanout", 200, 100), ("ball_valve", 301, 201), ("check_valve", 203, 146)}
    assert found[e.id] == {("water_closet", 50, 50)}
    assert c.id not in found
    assert summary["labels"]["floor_drain"] >= 1 and "urinal" not in summary["labels"]
    # unreviewed detections on the partial sheet are ignore boxes, not labels
    k = 150 / 72
    ign = [(ds.load(i).ignore + np.array(ds.load(i).meta["tile"] * 2)) / k for i in range(len(ds))
           if ds.load(i).meta["sheet_id"] == b.id]
    assert any(np.allclose(x, [230, 100, 242, 112], atol=0.5) for arr in ign for x in arr)


# ============================================================================ synthetic data + metrics
def test_symbol_library_includes_the_generator_blocks():
    from detector import symbols

    names = {s.name for s in symbols.library()}
    assert {"synth:WC", "synth:LV", "synth:FD", "synth:CO", "synth:RD"} <= names
    classes = symbols.classes_with_symbols()
    assert {"water_closet", "floor_drain", "gate_valve", "ball_valve", "union", "pt_port", "strainer"} <= set(classes)
    wc = symbols.find("water_closet", "synth:WC")
    x0, y0, x1, y1 = wc.bbox
    assert x1 - x0 == pytest.approx(1.7, abs=0.01) and y1 - y0 == pytest.approx(2.35, abs=0.01)  # feet


def test_synthetic_tiles_are_deterministic_and_labeled():
    from detector import synth

    cfg = synth.SynthConfig(size=256)
    a = [synth.make_tile(np.random.default_rng(5), cfg) for _ in range(2)]
    assert np.array_equal(a[0].image, a[1].image) and a[0].labels == a[1].labels
    rng = np.random.default_rng(11)
    n = 0
    for _ in range(12):
        t = synth.make_tile(rng, cfg)
        assert t.image.shape == (256, 256) and t.image.dtype == np.uint8
        assert len(t.boxes) == len(t.labels)
        if len(t.boxes):
            assert t.boxes.min() >= 0 and t.boxes.max() <= 256
            assert (t.boxes[:, 2] > t.boxes[:, 0]).all() and (t.boxes[:, 3] > t.boxes[:, 1]).all()
            # every labeled symbol has ink in its box
            for b in t.boxes:
                x0, y0, x1, y1 = (int(v) for v in b)
                assert t.image[y0:y1 + 1, x0:x1 + 1].min() < 200
        n += len(t.boxes)
    assert n > 10


def test_truth_set_images_from_set_raster(generated_dir):
    from detector import synth

    if synth.truth_paths("set_raster", generated_dir) is None:
        pytest.skip("set_raster not generated")
    ims = synth.truth_set_images("set_raster", ["P1.0A", "P1.1"], generated=generated_dir)
    by = {i.meta["sheet"]: i for i in ims}
    assert len(by["P1.0A"].boxes) == 19 and by["P1.0A"].image.shape == (1650, 2550)
    assert len(by["P1.1"].boxes) == 14 and len(by["P1.1"].ignore) == 13  # riser-view fixtures are tags only
    b = by["P1.0A"].boxes[by["P1.0A"].labels.index("water_closet")].astype(int)
    assert by["P1.0A"].image[b[1]:b[3], b[0]:b[2]].min() < 128  # the symbol is under its box


def test_map_metric():
    from detector.metrics import ImageResult, evaluate

    gt = np.array([[0, 0, 10, 10], [20, 20, 30, 30]], float)
    perfect = ImageResult(gt, ["a", "b"], gt.copy(), ["a", "b"], np.array([0.9, 0.8]))
    assert evaluate([perfect])["map50"] == 1.0
    det = np.array([[0, 0, 10, 10], [50, 50, 60, 60], [80, 80, 90, 90], [21, 21, 31, 31]], float)
    r = ImageResult(gt, ["a", "b"], det, ["a", "a", "a", "b"], np.array([0.9, 0.95, 0.2, 0.7]),
                    ignore=np.array([[78, 78, 92, 92]], float))
    ev = evaluate([r], threshold=0.5)
    # class a: FP (0.95) ranked above the TP (0.9) -> AP 0.5; the 0.2 detection is in an ignore region
    assert ev["per_class"]["a"]["ap"] == pytest.approx(0.5)
    assert ev["per_class"]["b"]["ap"] == 1.0
    assert (ev["tp"], ev["fp"], ev["fn"]) == (2, 1, 0)
    assert ev["map50"] == pytest.approx(0.75)


# ============================================================================ tiny real model (PyTorch)
def test_tiny_model_trains_exports_and_runs_in_onnxruntime(tmp_path, monkeypatch):
    torch = pytest.importorskip("torch")
    pytest.importorskip("onnx")
    from detector.dataset import LabeledImage
    from detector.model import SymbolNet, build_targets, detection_loss
    from detector.train import check_onnx, embed_metadata, export_onnx

    torch.manual_seed(0)
    torch.set_num_threads(1)  # tiny tensors: threads only add overhead
    rng = np.random.default_rng(0)

    def sample(size=64):
        im = np.full((size, size), 255, np.uint8)
        boxes = []
        for _ in range(int(rng.integers(1, 3))):
            w = int(rng.integers(8, 16))
            x, y = rng.integers(2, size - w - 2, 2)
            im[y:y + w, x:x + w] = 0
            boxes.append([x, y, x + w, y + w])
        return LabeledImage(im, np.asarray(boxes, float), ["floor_drain"] * len(boxes))

    net = SymbolNet(1)
    opt = torch.optim.AdamW(net.parameters(), lr=3e-3)
    losses = []
    for _ in range(12):
        batch = [sample() for _ in range(4)]
        tg = [build_targets(64, b.boxes, [0] * len(b.labels), np.zeros((0, 4)), 1) for b in batch]
        x = torch.from_numpy(np.stack([1 - b.image.astype(np.float32) / 255 for b in batch])[:, None])
        t = {k: torch.from_numpy(np.stack([d[k] for d in tg])) for k in tg[0]}
        loss, _ = detection_loss(net(x), t)
        opt.zero_grad()
        loss.backward()
        opt.step()
        losses.append(float(loss.detach()))
    assert np.mean(losses[-3:]) < np.mean(losses[:3])

    path = tmp_path / "tiny.onnx"
    export_onnx(net, path, 64)
    meta = {"format": sd.MODEL_FORMAT, "classes": ["floor_drain"], "px_per_pt": 2.0, "stride": 4, "tile": 128,
            "overlap": 32, "threshold": 0.01, "version": "tiny"}
    embed_metadata(path, meta)  # no sidecar: metadata comes from inside the ONNX file
    assert check_onnx(net, path, sample()) < 1e-3
    loaded = sd.load_model(path)
    assert loaded is not None and loaded[1].classes == ["floor_drain"] and loaded[1].tile == 128
    img = sample(200).image
    dets = sd.detect_symbols(img, (100.0, 100.0), threshold=0.0, model_path=path)
    assert dets and all(d["type"] == "floor_drain" for d in dets)
    assert all(0 <= d["bbox_pt"][0] < d["bbox_pt"][2] <= 100 for d in dets)
