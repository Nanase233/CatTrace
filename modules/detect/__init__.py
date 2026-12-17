"""猫体检测：YOLOv8n ONNX + onnxruntime（零训练，COCO class 15 = cat）。

为什么不用 ``ultralytics`` / ``torch``
--------------------------------------
树莓派 4B 只有 1GB 内存，torch 的 aarch64 依赖要好几百 MB，装得下也跑不动。
所以权重在开发机导出成 ONNX，板子上只留 ``onnxruntime``（约 40MB）。

为什么是"整只猫框"而不是"猫脸框"
--------------------------------
COCO 只标了 cat 整只猫，没有脸部关键点。``CatDetection`` 契约里也写明了这一点：
它只回答"猫在哪"。下游按这个框裁出单只猫，再交给 ``EarNotchModel`` 判断剪耳，
比现在的整帧判断少受背景干扰。

灰度输入
--------
USB 摄像头经 picamera2 可能吐出二维数组（灰度）。这里统一走 ``Image.convert("RGB")``，
不会因为少一个通道就崩——现场确实踩过这个坑。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from catvision_contracts import CatDetection
from PIL import Image

COCO_CAT_ID = 15
INPUT_SIZE = 320
DEFAULT_CONF = 0.25
DEFAULT_IOU = 0.45

ROOT = Path(__file__).resolve().parents[2]
MODEL_CANDIDATES = (
    ROOT / "models" / "yolov8n_320.onnx",
    ROOT / "models" / "yolov8n.onnx",
)


def _to_pil(img) -> Image.Image:
    """PIL / ndarray（RGB，可为二维灰度）统一成 RGB 图。"""
    if isinstance(img, Image.Image):
        return img.convert("RGB")
    arr = np.asarray(img)
    if arr.ndim == 2:
        return Image.fromarray(arr).convert("RGB")
    if arr.ndim == 3 and arr.shape[2] == 4:
        return Image.fromarray(arr[:, :, :3]).convert("RGB")
    if arr.ndim == 3 and arr.shape[2] == 3:
        return Image.fromarray(arr)
    raise ValueError(f"不支持的图像形状：{arr.shape}")


def letterbox(img, size: int = INPUT_SIZE) -> tuple[np.ndarray, float, int, int]:
    """等比缩放 + 居中灰边，返回 (NCHW float32, 缩放比, 左填充, 上填充)。

    不用直接 resize：拉伸会改变猫的宽高比，YOLO 的框会跟着变形。
    接受 PIL 或 ndarray（含二维灰度）。
    """
    pil = _to_pil(img)
    w, h = pil.size
    scale = min(size / w, size / h)
    new_w, new_h = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    resized = pil.resize((new_w, new_h), Image.BILINEAR)

    canvas = Image.new("RGB", (size, size), (114, 114, 114))
    pad_x = (size - new_w) // 2
    pad_y = (size - new_h) // 2
    canvas.paste(resized, (pad_x, pad_y))

    x = np.asarray(canvas, dtype=np.float32) / 255.0
    x = np.transpose(x, (2, 0, 1))[None, ...]
    return np.ascontiguousarray(x), scale, pad_x, pad_y


def _nms(boxes: np.ndarray, scores: np.ndarray, iou_thres: float) -> list[int]:
    """纯 numpy NMS。boxes 为 x1,y1,x2,y2。"""
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(boxes[i, 0], boxes[rest, 0])
        yy1 = np.maximum(boxes[i, 1], boxes[rest, 1])
        xx2 = np.minimum(boxes[i, 2], boxes[rest, 2])
        yy2 = np.minimum(boxes[i, 3], boxes[rest, 3])
        inter = np.clip(xx2 - xx1, 0, None) * np.clip(yy2 - yy1, 0, None)
        area_i = (boxes[i, 2] - boxes[i, 0]) * (boxes[i, 3] - boxes[i, 1])
        area_r = (boxes[rest, 2] - boxes[rest, 0]) * (boxes[rest, 3] - boxes[rest, 1])
        union = area_i + area_r - inter
        iou = np.where(union > 0, inter / union, 0.0)
        order = rest[iou <= iou_thres]
    return keep


@dataclass
class _RawBox:
    x1: float
    y1: float
    x2: float
    y2: float
    score: float


class CatDetector:
    """实现"输入一帧，输出画面里所有猫的整只猫框"。

    参数
    ----
    model_path : ONNX 权重。默认按 ``MODEL_CANDIDATES`` 找。
    input_size : 导出时的输入边长；不传则从 ONNX 输入形状自动推断
        （静态 4D 输入取高宽，动态形状退回 320）。传错会静默出歪框，
        所以一般不用手动给。
    conf_thres : 低于它的框直接丢，默认 0.25。
    iou_thres  : NMS 阈值，默认 0.45。
    """

    def __init__(
        self,
        model_path: str | Path | None = None,
        *,
        input_size: int | None = None,
        conf_thres: float = DEFAULT_CONF,
        iou_thres: float = DEFAULT_IOU,
        intra_op_threads: int = 2,
    ) -> None:
        path = Path(model_path) if model_path else self._find_model()
        if not path.exists():
            raise FileNotFoundError(
                f"找不到检测模型：{path}（先跑 python scripts/fetch_yolo.py 下载，"
                "或用 train/export_yolo_onnx.py 自己导出）"
            )

        try:
            import onnxruntime as ort
        except ImportError as exc:  # 没装推理运行时也要能 import 本模块跑预处理单测
            raise RuntimeError("猫体检测需要 onnxruntime：pip install onnxruntime") from exc

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = intra_op_threads
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.session = ort.InferenceSession(
            str(path), sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self.input_name = self.session.get_inputs()[0].name
        self.output_name = self.session.get_outputs()[0].name
        self.model_path = path
        if input_size is None:
            shape = self.session.get_inputs()[0].shape
            if (
                len(shape) == 4
                and isinstance(shape[2], int)
                and isinstance(shape[3], int)
                and shape[2] == shape[3]
                and shape[2] > 0
            ):
                input_size = int(shape[2])
            else:
                input_size = INPUT_SIZE
        self.input_size = int(input_size)
        self.conf_thres = conf_thres
        self.iou_thres = iou_thres
        self.model_version = f"{path.stem}-{self.input_size}-v0"

    @staticmethod
    def _find_model() -> Path:
        for cand in MODEL_CANDIDATES:
            if cand.exists():
                return cand
        return MODEL_CANDIDATES[0]

    # ---------- 推理 ----------
    def _postprocess(self, out: np.ndarray, scale: float, pad_x: int, pad_y: int, w: int, h: int):
        """把 (1, 4+nc, N) 或 (1, N, 4+nc) 的原始输出拆成原图坐标的框。"""
        pred = np.squeeze(out, axis=0)
        # 统一成 (N, C)：通道数远小于锚点数，按"哪一维更大"判断方向更稳
        if pred.shape[0] < pred.shape[1]:
            pred = pred.T

        n_cols = pred.shape[1]
        if n_cols == 85:  # 老式带 objectness 的导出
            obj = pred[:, 4]
            cls = pred[:, 5:]
            scores = obj * cls.max(axis=1)
            cls_ids = cls.argmax(axis=1)
        else:  # 84 = 4 + 80，YOLOv8 默认
            cls = pred[:, 4:]
            scores = cls.max(axis=1)
            cls_ids = cls.argmax(axis=1)

        mask = (cls_ids == COCO_CAT_ID) & (scores >= self.conf_thres)
        if not mask.any():
            return []

        boxes = pred[mask, :4]
        scores = scores[mask]
        cx, cy, bw, bh = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
        xyxy = np.stack([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], axis=1)

        keep = _nms(xyxy, scores, self.iou_thres)
        xyxy, scores = xyxy[keep], scores[keep]

        # letterbox 逆变换 + 裁到画面内
        xyxy[:, [0, 2]] = (xyxy[:, [0, 2]] - pad_x) / scale
        xyxy[:, [1, 3]] = (xyxy[:, [1, 3]] - pad_y) / scale
        xyxy[:, [0, 2]] = xyxy[:, [0, 2]].clip(0, w)
        xyxy[:, [1, 3]] = xyxy[:, [1, 3]].clip(0, h)

        out_boxes = []
        for (x1, y1, x2, y2), s in zip(xyxy, scores, strict=True):
            if x2 - x1 < 2 or y2 - y1 < 2:  # 退化框直接丢
                continue
            out_boxes.append(_RawBox(float(x1), float(y1), float(x2), float(y2), float(s)))
        return out_boxes

    def detect(self, img, *, packet_id: str = "pkt-local") -> list[CatDetection]:
        """输入一帧（PIL 或 RGB ndarray），输出契约对象列表，坐标已还原到原图。"""
        pil = _to_pil(img)
        w, h = pil.size
        tensor, scale, pad_x, pad_y = letterbox(pil, self.input_size)
        raw = self.session.run([self.output_name], {self.input_name: tensor})[0]
        boxes = self._postprocess(np.asarray(raw), scale, pad_x, pad_y, w, h)

        results = []
        for idx, b in enumerate(boxes):
            results.append(
                CatDetection(
                    packet_id=packet_id,
                    det_id=f"{packet_id}-d{idx:02d}",
                    bbox=[round(b.x1, 1), round(b.y1, 1), round(b.x2 - b.x1, 1), round(b.y2 - b.y1, 1)],
                    det_score=round(b.score, 4),
                    model_version=self.model_version,
                    image_size=[w, h],
                )
            )
        return results

    def detect_boxes(self, img, *, packet_id: str = "pkt-local") -> list[tuple[tuple[int, int, int, int], float]]:
        """给绘图用的轻量结果：((x, y, w, h), score)。"""
        return [
            (
                (int(d.bbox[0]), int(d.bbox[1]), int(d.bbox[2]), int(d.bbox[3])),
                float(d.det_score),
            )
            for d in self.detect(img, packet_id=packet_id)
        ]


def crop(img, det: CatDetection, *, margin: float = 0.08) -> Image.Image:
    """按检测框裁出单只猫，默认外扩 8% 留点耳朵余量。"""
    pil = _to_pil(img)
    w, h = pil.size
    x, y, bw, bh = det.bbox
    mx, my = bw * margin, bh * margin
    x1 = max(0, int(x - mx))
    y1 = max(0, int(y - my))
    x2 = min(w, int(x + bw + mx))
    y2 = min(h, int(y + bh + my))
    if x2 <= x1 or y2 <= y1:
        return pil
    return pil.crop((x1, y1, x2, y2))


def _cli() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="用 YOLOv8n 在单张图上找猫")
    ap.add_argument("image")
    ap.add_argument("--model", default="")
    ap.add_argument("--input-size", type=int, default=0, help="默认 0=从 ONNX 输入形状自动推断")
    ap.add_argument("--conf", type=float, default=DEFAULT_CONF)
    ap.add_argument("--save", default="", help="把框画到图上另存")
    args = ap.parse_args()

    det = CatDetector(
        args.model or None,
        input_size=args.input_size or None,
        conf_thres=args.conf,
    )
    with Image.open(args.image) as im:
        im = im.convert("RGB")
        boxes = det.detect(im, packet_id="cli")
        print(f"{args.image}  {im.size[0]}x{im.size[1]}  model={det.model_version}")
        if not boxes:
            print("  没检测到猫")
        for b in boxes:
            print(f"  cat score={b.det_score:.3f} bbox={b.bbox}")

        if args.save:
            from PIL import ImageDraw

            canvas = im.copy()
            draw = ImageDraw.Draw(canvas)
            for b in boxes:
                x, y, w, h = b.bbox
                draw.rectangle([x, y, x + w, y + h], outline=(216, 141, 163), width=3)
                draw.text((x + 4, max(0, y - 14)), f"cat {b.det_score:.2f}", fill=(200, 112, 139))
            canvas.save(args.save)
            print(f"  已保存标注图：{args.save}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
