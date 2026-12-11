"""猫体检测模块单测。

没装 onnxruntime 或没有权重时整组 skip —— 和 ``test_cat_classifier.py`` 一个套路。
CI 的 ``test-models`` job 会把 onnxruntime 装上，逼这些用例真跑。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from catvision_contracts import CatDetection, validate
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "models" / "yolov8n_320.onnx"
FIXTURES = ROOT / "tests" / "fixtures" / "classifier"
CAT_IMG = FIXTURES / "chelsea_cat.png"
NOTCAT_IMG = FIXTURES / "coffee_notcat.png"

pytest.importorskip("onnxruntime", reason="猫体检测需要 onnxruntime")
pytestmark = pytest.mark.skipif(
    not MODEL.exists(),
    reason="没有 yolov8n_320.onnx（跑 python scripts/fetch_yolo.py 生成）",
)


@pytest.fixture(scope="module")
def detector():
    from modules.detect import CatDetector

    return CatDetector(MODEL)


def test_letterbox_keeps_aspect_ratio():
    from modules.detect import letterbox

    img = Image.new("RGB", (640, 480), (10, 20, 30))
    tensor, scale, pad_x, pad_y = letterbox(img, 320)

    assert tensor.shape == (1, 3, 320, 320)
    assert tensor.dtype == np.float32
    # 640x480 缩到 320x240，上下各留 40 像素灰边
    assert scale == pytest.approx(0.5)
    assert pad_x == 0
    assert pad_y == 40


def test_letterbox_accepts_grayscale():
    """现场 USB 摄像头会吐二维灰度数组，不能在这里崩。"""
    from modules.detect import letterbox

    gray = np.full((480, 640), 128, dtype=np.uint8)
    tensor, _, _, _ = letterbox(gray, 320)
    assert tensor.shape == (1, 3, 320, 320)


def test_detects_cat_in_fixture(detector):
    with Image.open(CAT_IMG) as im:
        boxes = detector.detect(im, packet_id="pkt-test")

    assert boxes, "猫图上应该至少检出一只猫"
    best = max(boxes, key=lambda b: b.det_score)
    assert best.det_score > 0.5
    assert best.class_id == 15
    assert best.packet_id == "pkt-test"
    # 框要落在图内，且不能退化
    w, h = best.image_size
    x, y, bw, bh = best.bbox
    assert bw > 0 and bh > 0
    assert 0 <= x <= w and 0 <= y <= h
    assert x + bw <= w + 1 and y + bh <= h + 1


def test_output_matches_contract(detector):
    with Image.open(CAT_IMG) as im:
        boxes = detector.detect(im, packet_id="pkt-contract")
    for box in boxes:
        validate("cat_detection", box)


def test_no_false_positive_on_notcat(detector):
    with Image.open(NOTCAT_IMG) as im:
        assert detector.detect(im) == []


def test_crop_returns_smaller_image(detector):
    from modules.detect import crop

    with Image.open(CAT_IMG) as im:
        im = im.convert("RGB")
        det = CatDetection(
            packet_id="pkt-crop",
            det_id="pkt-crop-d00",
            bbox=[50.0, 40.0, 120.0, 100.0],
            det_score=0.9,
            model_version="test",
            image_size=list(im.size),
        )
        cropped = crop(im, det)
        assert cropped.width < im.width
        assert cropped.height < im.height


def test_bbox_validation_rejects_degenerate():
    with pytest.raises(ValueError):  # pydantic 的 ValidationError 是 ValueError 子类
        CatDetection(
            packet_id="pkt-bad",
            det_id="pkt-bad-d00",
            bbox=[10.0, 10.0, 0.0, 50.0],  # 宽为 0
            det_score=0.9,
            model_version="test",
            image_size=[640, 480],
        )
