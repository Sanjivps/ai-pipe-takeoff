"""Training side of the symbol detector (docs/DETECTOR.md).

Training-only code: it needs PyTorch (``requirements-train.txt``), which the server never
loads. Production inference is ``app/pipeline/symbol_detector.py`` on onnxruntime.

* :mod:`detector.classes`  — the class vocabulary (fixture types + inline components);
* :mod:`detector.symbols`  — symbol library: the synthetic generator's plan fixtures plus
  inline components and legend-style variants, as vector primitives;
* :mod:`detector.synth`    — synthetic training tiles (symbols on drawing-like clutter with
  scan noise) and tiles cut from the synthetic raster sets with ground truth;
* :mod:`detector.dataset`  — COCO-style tile datasets on disk (write, read, sample);
* :mod:`detector.export`   — reviewed projects in the app database -> a tile dataset;
* :mod:`detector.metrics`  — mAP@0.5 (numpy);
* :mod:`detector.model`    — the network, its targets and loss (PyTorch);
* :mod:`detector.train`    — training loop, early stopping, ONNX export with metadata.
"""
