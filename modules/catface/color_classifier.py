"""猫咪花色 7 分类器（ONNX Runtime，纯 CPU）。

模型来自 ``cater`` 项目 ``runs/color_train/weights/best.pt`` 导出的
``color_best.onnx``（yolov8n-cls，7 类）。预处理对齐 ultralytics 分类默认流程：

    RGB → 短边缩到 224（双线性）→ 中心裁 224×224 → /255 → NCHW float32
    （mean=0 / std=1，**不做** ImageNet 归一化）

输出是已带 softmax 的 7 维概率（行和≈1）；若实际拿到的是 logits 会自动兜底
再 softmax，所以不会因为导出方式不同给错置信度。

类别顺序固定为 ``CLASSES``，与 ``cater/models/labels.json`` 的
``color_best.onnx.classes`` 一致。

用法：
    from modules.catface.color_classifier import ColorClassifier

    clf = ColorClassifier("models/color_best.onnx")
    label, prob, probs = clf.predict(roi)     # 输入 PIL / RGB ndarray / 文件路径
    label, prob, probs = clf.predict_file("x.jpg")

命令行自测：
    python -m modules.catface.color_classifier --image cat.jpg --model models/color_best.onnx
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

CLASSES = ("Bicolor", "Calico", "Colorpoint", "Mix", "Orange", "Solid", "Tabby")
INPUT_SIZE = 224

DEFAULT_MODEL = Path("models/color_best.onnx")


def _to_rgb_pil(img) -> Image.Image:
    """PIL / ndarray（RGB 或 BGR 风格 ndarray 请调用方先转）/ 路径 → RGB PIL。"""
    if isinstance(img, Image.Image):
        return ImageOps.exif_transpose(img.convert("RGB"))
    if isinstance(img, (str, Path)):
        with Image.open(img) as im:
            return ImageOps.exif_transpose(im.convert("RGB"))
    arr = np.asarray(img)
    if arr.ndim == 2:
        arr = np.stack([arr] * 3, axis=-1)
    elif arr.ndim == 3 and arr.shape[2] == 4:
        arr = arr[:, :, :3]
    elif arr.ndim == 3 and arr.shape[2] == 1:
        arr = np.repeat(arr, 3, axis=2)
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB")


class ColorClassifier:
    """猫咪花色分类器，接口风格对齐 ``modules.catface.cat_classifier.CatClassifier``。"""

    def __init__(self, model_path: str | Path = DEFAULT_MODEL, intra_op_threads: int = 2):
        model_path = Path(model_path)
        if not model_path.exists():
            raise FileNotFoundError(
                f"找不到花色模型：{model_path}（从 cater/models/color_best.onnx 拷到 models/）"
            )
        try:
            import onnxruntime as ort
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("花色分类需要 onnxruntime：pip install onnxruntime") from exc

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, int(intra_op_threads))
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.session = ort.InferenceSession(
            str(model_path), sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self.model_path = model_path
        self.input_name = self.session.get_inputs()[0].name
        self.output_name = self.session.get_outputs()[0].name
        out_shape = self.session.get_outputs()[0].shape
        if out_shape and isinstance(out_shape[-1], int) and out_shape[-1] != len(CLASSES):
            raise ValueError(
                f"花色模型输出维度 {out_shape[-1]} 与内置 {len(CLASSES)} 类不符：{model_path}"
            )

    @staticmethod
    def preprocess(img) -> np.ndarray:
        """任意图片 → (1, 3, 224, 224) float32；短边缩 224 后中心裁 224，/255 不变换均值方差。"""
        size = INPUT_SIZE
        pil = _to_rgb_pil(img)
        w, h = pil.size
        scale = size / max(min(w, h), 1)
        pil = pil.resize(
            (max(size, int(round(w * scale))), max(size, int(round(h * scale)))),
            Image.BILINEAR,
        )
        left = max(0, (pil.width - size) // 2)
        top = max(0, (pil.height - size) // 2)
        pil = pil.crop((left, top, left + size, top + size))
        x = np.asarray(pil, dtype=np.float32) / 255.0
        x = np.transpose(x, (2, 0, 1))[None, ...]
        return np.ascontiguousarray(x, dtype=np.float32)

    def predict_proba(self, img) -> np.ndarray:
        """返回长度 7 的概率数组，顺序见 ``CLASSES``。"""
        x = self.preprocess(img)
        raw = np.asarray(
            self.session.run([self.output_name], {self.input_name: x})[0], dtype=np.float64
        )[0].ravel()
        if (
            raw.size == len(CLASSES)
            and np.all(raw >= -1e-6)
            and np.all(raw <= 1.0 + 1e-4)
            and abs(float(raw.sum()) - 1.0) < 0.05
        ):
            probs = raw / raw.sum()
        else:
            z = raw - raw.max()
            e = np.exp(z)
            probs = e / e.sum()
        return probs.astype(np.float32)

    def predict(self, img) -> tuple[str, float, np.ndarray]:
        """返回 (花色名, 置信度, 全部 7 类概率)。"""
        probs = self.predict_proba(img)
        idx = int(np.argmax(probs))
        return CLASSES[idx], float(probs[idx]), probs

    def predict_file(self, path: str | Path) -> tuple[str, float, np.ndarray]:
        return self.predict(path)


def _cli() -> int:
    ap = argparse.ArgumentParser(description="猫咪花色 7 分类器自测")
    ap.add_argument("--image", required=True, help="图片路径")
    ap.add_argument("--model", default=str(DEFAULT_MODEL))
    ap.add_argument("--repeat", type=int, default=5, help="重复推理次数（测延迟）")
    args = ap.parse_args()

    clf = ColorClassifier(args.model)
    img = Image.open(args.image)
    label, conf, probs = clf.predict(img)
    print(f"图片: {args.image}")
    print(f"结果: {label} (p={conf:.4f})")
    print("  " + "  ".join(f"{c}={p:.3f}" for c, p in zip(CLASSES, probs, strict=True)))

    clf.predict_proba(img)  # 预热
    t0 = time.perf_counter()
    for _ in range(args.repeat):
        clf.predict_proba(img)
    dt = (time.perf_counter() - t0) / args.repeat
    print(f"单次推理: {dt * 1000:.1f} ms")
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
