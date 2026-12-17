"""PR-02：剪耳识别正确性回归测试。

覆盖：
- 多猫同框不得把整图概率复制到多只猫（全部返回 unknown）。
- 图片读取/解码异常被隔离为 unknown，不影响调用方。
- 空 faces 列表直接返回空结果。

这些测试不依赖 ONNX 权重（用 __new__ 绕过 __init__），
只需要 pydantic / Pillow / numpy 依赖即可运行。
"""

from __future__ import annotations

from datetime import UTC, datetime

from catvision_contracts import (
    CatFace,
    FramePacket,
    HeadPose,
    Identity,
    Landmarks,
    Quality,
    SourceInfo,
    validate,
)
from PIL import Image

from modules.earnotch import EarNotchModel


def _bare_model() -> EarNotchModel:
    """构造一个不加载 ONNX 权重的实例，用于测试不触及推理的分支。"""
    obj = EarNotchModel.__new__(EarNotchModel)
    obj.model_version = "test-model+sidecrop"
    return obj


def _packet(tmp_path, *, image_path=None, image_bytes=None) -> FramePacket:
    p = tmp_path / "frame.jpg"
    if image_bytes is None:
        Image.new("RGB", (320, 240), (100, 120, 140)).save(p)
    else:
        p.write_bytes(image_bytes)
    uri = str(image_path or p)
    return FramePacket.build(
        camera_id="cam-test",
        seq=0,
        width=320,
        height=240,
        image_path=uri,
        source=SourceInfo(kind="file", uri=uri),
        captured_at=datetime.now(UTC),
    )


def _face(packet: FramePacket, track_id: str = "t-0001") -> CatFace:
    return CatFace(
        packet_id=packet.packet_id,
        track_id=track_id,
        bbox=[100.0, 80.0, 100.0, 100.0],
        det_score=0.9,
        landmarks=Landmarks(
            left_eye=[168.0, 122.0],
            right_eye=[132.0, 122.0],
            nose=[150.0, 142.0],
            left_ear_base=[176.0, 90.0],
            right_ear_base=[124.0, 90.0],
            left_ear_tip=[184.0, 72.0],
            right_ear_tip=[116.0, 72.0],
        ),
        head_pose=HeadPose(yaw=0.0, pitch=0.0, roll=0.0),
        identity=Identity(
            cat_id=None, name=None, similarity=None, decision="unknown", gallery_version="none"
        ),
        quality=Quality(blur=80.0, brightness=120.0, is_usable=True),
    )


def test_multi_cat_frame_returns_unknown_for_every_face(tmp_path) -> None:
    """多猫同框：整图模型无法逐猫归属，所有猫都必须返回 unknown。"""
    packet = _packet(tmp_path)
    faces = [_face(packet, "t-1"), _face(packet, "t-2"), _face(packet, "t-3")]

    results = _bare_model().analyze(packet, faces)

    assert len(results) == 3
    for result, face in zip(results, faces, strict=True):
        assert result.track_id == face.track_id
        assert result.left.visible is False
        assert result.right.visible is False
        assert result.neutered.value is None
        assert result.neutered.confidence is None
        validate("ear_notch", result)


def test_corrupt_image_returns_unknown(tmp_path) -> None:
    """损坏图片：解码异常被隔离，返回 unknown 而非抛出异常。"""
    packet = _packet(tmp_path, image_bytes=b"\xff\xd8\xff not a real jpeg")
    face = _face(packet)

    results = _bare_model().analyze(packet, [face])

    assert len(results) == 1
    assert results[0].neutered.value is None
    assert results[0].left.visible is False
    validate("ear_notch", results[0])


def test_missing_image_returns_unknown(tmp_path) -> None:
    """图片路径不存在：同样隔离为 unknown。"""
    packet = _packet(tmp_path, image_path=str(tmp_path / "does_not_exist.jpg"))
    face = _face(packet)

    results = _bare_model().analyze(packet, [face])

    assert len(results) == 1
    assert results[0].neutered.value is None
    validate("ear_notch", results[0])


def test_empty_faces_returns_empty_list(tmp_path) -> None:
    """没有猫脸时直接返回空列表，不打开文件。"""
    packet = _packet(tmp_path)
    assert _bare_model().analyze(packet, []) == []
