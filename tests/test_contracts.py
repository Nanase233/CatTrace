"""PR-04：契约数值边界与模块输出关联校验。

验证「非法输入在模块边界被拒绝」：
- bbox 长度、坐标非负、宽高为正
- 关键点固定为二维坐标
- 概率型置信度 0..1；身份相似度是余弦相似度，合法域 -1..1
- CatFace / EarNotch 的 track_id 一一对应
"""

from __future__ import annotations

import pytest
from catvision_contracts import (
    CatFace,
    EarSide,
    EventNeutered,
    ShapeError,
    check_shape,
    load_schema,
    resolve_ref,
    validate_ear_results,
)
from pydantic import ValidationError

from tests.factories import sample_cat_face, sample_ear_notch, sample_landmarks

# --------------------------------------------------------------------------- #
# bbox
# --------------------------------------------------------------------------- #


def test_bbox_rejects_wrong_length() -> None:
    with pytest.raises(ValidationError):
        sample_cat_face(bbox=[1.0, 2.0, 3.0])  # 缺一维
    with pytest.raises(ValidationError):
        sample_cat_face(bbox=[1.0, 2.0, 3.0, 4.0, 5.0])  # 多一维


def test_bbox_rejects_negative_origin() -> None:
    with pytest.raises(ValidationError):
        sample_cat_face(bbox=[-1.0, 10.0, 20.0, 30.0])
    with pytest.raises(ValidationError):
        sample_cat_face(bbox=[10.0, -1.0, 20.0, 30.0])


def test_bbox_rejects_nonpositive_size() -> None:
    with pytest.raises(ValidationError):
        sample_cat_face(bbox=[1.0, 2.0, 0.0, 30.0])  # w=0
    with pytest.raises(ValidationError):
        sample_cat_face(bbox=[1.0, 2.0, 20.0, -5.0])  # h<0


def test_bbox_accepts_valid_and_exposes_xywh() -> None:
    face = sample_cat_face(bbox=(0.0, 0.0, 20.0, 30.0))
    assert (face.x, face.y, face.w, face.h) == (0.0, 0.0, 20.0, 30.0)


# --------------------------------------------------------------------------- #
# 关键点：必须是二维坐标
# --------------------------------------------------------------------------- #


def test_landmark_rejects_wrong_dimension() -> None:
    with pytest.raises(ValidationError):
        sample_landmarks(left_eye=[1.0, 2.0, 3.0])
    with pytest.raises(ValidationError):
        sample_landmarks(nose=[1.0])


def test_landmark_accepts_2d_and_null_tips() -> None:
    lm = sample_landmarks(left_eye=(1.0, 2.0), left_ear_tip=None, right_ear_tip=None)
    assert lm.left_eye == (1.0, 2.0)
    assert lm.left_ear_tip is None


# --------------------------------------------------------------------------- #
# 置信度 / 相似度范围
# --------------------------------------------------------------------------- #


def test_confidence_rejects_out_of_range() -> None:
    with pytest.raises(ValidationError):
        sample_cat_face(det_score=1.1)
    with pytest.raises(ValidationError):
        sample_cat_face(det_score=-0.01)
    with pytest.raises(ValidationError):
        EarSide(visible=True, notched=True, score=2.0, bbox=None)


@pytest.mark.parametrize("bad", [1.01, -1.01])
def test_similarity_rejects_out_of_cosine_range(bad: float) -> None:
    """相似度是余弦值，合法域 -1..1；超过即契约违规。"""
    face = sample_cat_face().to_dict()
    face["identity"] = dict(face["identity"])
    face["identity"]["similarity"] = bad
    with pytest.raises(ValidationError):
        CatFace.from_dict(face)


def test_similarity_accepts_negative_cosine() -> None:
    """负余弦是合法的「不像」，不是非法输入——不可被误当作 0..1 概率拒绝。"""
    face = sample_cat_face().to_dict()
    face["identity"] = dict(face["identity"])
    face["identity"]["similarity"] = -0.5
    parsed = CatFace.from_dict(face)
    assert parsed.identity.similarity == -0.5


def test_event_neutered_confidence_bounds() -> None:
    with pytest.raises(ValidationError):
        EventNeutered(value=True, confidence=1.5)
    assert EventNeutered(value=True, confidence=0.91).confidence == 0.91


# --------------------------------------------------------------------------- #
# JSON Schema 与 Python 绑定同步
# --------------------------------------------------------------------------- #


def test_cosine_range_encoded_in_schema() -> None:
    schema = load_schema("cat_face")
    ident = resolve_ref(schema, schema["properties"]["identity"])
    assert ident["properties"]["similarity"]["minimum"] == -1
    assert ident["properties"]["similarity"]["maximum"] == 1

    bbox = schema["properties"]["bbox"]
    assert bbox["minItems"] == 4 and bbox["maxItems"] == 4
    assert bbox["prefixItems"][0]["minimum"] == 0
    assert bbox["prefixItems"][2]["exclusiveMinimum"] == 0


def test_check_shape_still_accepts_valid_sample() -> None:
    check_shape("cat_face", sample_cat_face().to_dict())


# --------------------------------------------------------------------------- #
# P1-D：模块输出关联校验
# --------------------------------------------------------------------------- #


def test_validate_ear_results_accepts_one_to_one() -> None:
    faces = [sample_cat_face(track_id="t-1"), sample_cat_face(track_id="t-2")]
    ears = [sample_ear_notch(track_id="t-1"), sample_ear_notch(track_id="t-2")]
    validate_ear_results(faces, ears)  # 不应抛异常


def test_validate_ear_results_rejects_duplicate_track_id() -> None:
    faces = [sample_cat_face(track_id="t-1"), sample_cat_face(track_id="t-2")]
    ears = [sample_ear_notch(track_id="t-1"), sample_ear_notch(track_id="t-1")]
    with pytest.raises(ShapeError, match="重复"):
        validate_ear_results(faces, ears)


def test_validate_ear_results_rejects_mismatch() -> None:
    faces = [sample_cat_face(track_id="t-1")]
    ears = [sample_ear_notch(track_id="t-2")]
    with pytest.raises(ShapeError, match="不匹配"):
        validate_ear_results(faces, ears)


def test_validate_ear_results_accepts_empty() -> None:
    validate_ear_results([], [])
