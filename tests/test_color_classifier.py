"""花色 7 分类器单测（没装 onnxruntime 或没有 color_best.onnx 时整组 skip）。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "models" / "color_best.onnx"

pytest.importorskip("onnxruntime", reason="花色分类需要 onnxruntime")
pytestmark = pytest.mark.skipif(
    not MODEL.exists(), reason="没有 models/color_best.onnx（从 cater/models 拷过来）"
)


@pytest.fixture(scope="module")
def clf():
    from modules.catface.color_classifier import ColorClassifier

    return ColorClassifier(MODEL)


def test_preprocess_shape_and_range():
    from modules.catface.color_classifier import ColorClassifier

    img = Image.new("RGB", (640, 480), (120, 80, 40))
    x = ColorClassifier.preprocess(img)
    assert x.shape == (1, 3, 224, 224)
    assert x.dtype == np.float32
    # 无 ImageNet 归一化：纯色像素应保持 0~1 的原始 /255 值
    assert x.min() >= 0.0 and x.max() <= 1.0


def test_predict_returns_valid_class(clf):
    from modules.catface.color_classifier import CLASSES

    img = Image.new("RGB", (320, 240), (90, 90, 90))
    label, conf, probs = clf.predict(img)
    assert label in CLASSES
    assert probs.shape == (len(CLASSES),)
    assert probs.sum() == pytest.approx(1.0, abs=1e-4)
    assert 0.0 <= conf <= 1.0
