"""下载 YOLOv8n 并导出成树莓派能跑的 ONNX。

权重不进 Git（`models/*.onnx` 已在 .gitignore 里），换台机器就用这个脚本拉一份。

用法：
    python scripts/fetch_yolo.py                 # 下载 .pt 并导出 models/yolov8n_320.onnx
    python scripts/fetch_yolo.py --pt-only       # 只下 .pt，不导出
    python scripts/fetch_yolo.py --force         # 已存在也重下

为什么带镜像前缀：GitHub releases 在国内经常连不上（本次实测直连 502），
所以按 `直连 → gh-proxy → hf-mirror` 的顺序依次尝试。

导出需要 ultralytics（会带上 torch，约 200MB+）。树莓派上**不要**装它，
把导出的 .onnx scp 过去即可，板子上只留 onnxruntime。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "models"
ONNX_NAME = "yolov8n_320.onnx"
PT_NAME = "yolov8n.pt"
INPUT_SIZE = 320
OPSET = 17

# 上游 release 资源，版本钉住，避免哪天 assets 改名
PT_URL = "https://github.com/ultralytics/assets/releases/download/v8.4.0/yolov8n.pt"
MIRRORS = (
    "",  # 直连
    "https://gh-proxy.com/",
    "https://ghfast.top/",
)


def _download(url: str, dest: Path, timeout: int = 300) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "CatTrace-fetch-yolo/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest, "wb") as fh:
        shutil.copyfileobj(resp, fh)


def fetch_pt(dest: Path, force: bool = False) -> Path:
    if dest.exists() and not force:
        print(f"[skip] 已有 {dest}（{dest.stat().st_size / 1024 / 1024:.1f} MB）")
        return dest

    last_err: Exception | None = None
    for prefix in MIRRORS:
        url = prefix + PT_URL
        label = prefix or "直连"
        print(f"[get ] {label} -> {PT_NAME}")
        try:
            _download(url, dest)
        except Exception as exc:  # 换下一个源
            last_err = exc
            print(f"       失败：{exc}")
            continue
        size_mb = dest.stat().st_size / 1024 / 1024
        if size_mb < 1:
            last_err = RuntimeError(f"下载文件过小（{size_mb:.2f} MB），可能被拦了")
            print(f"       失败：{last_err}")
            continue
        print(f"       ok {size_mb:.1f} MB")
        return dest

    raise SystemExit(f"所有源都失败了，最后一次错误：{last_err}")


def export_onnx(pt_path: Path, out_path: Path) -> Path:
    try:
        from ultralytics import YOLO
    except ImportError:
        raise SystemExit(
            "导出 ONNX 需要 ultralytics：pip install ultralytics\n"
            "（只在开发机需要；树莓派直接拷 .onnx 过去，不要装 torch）"
        ) from None

    print(f"[exp ] yolov8n.pt -> {ONNX_NAME} (imgsz={INPUT_SIZE}, opset={OPSET})")
    model = YOLO(str(pt_path))
    produced = model.export(
        format="onnx",
        imgsz=INPUT_SIZE,
        opset=OPSET,
        simplify=True,
        dynamic=False,
        half=False,
    )
    produced = Path(produced)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(produced), str(out_path))
    return out_path


def md5_of(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_manifest(onnx_path: Path) -> None:
    """和 MANIFEST 里的 md5 对一下，提醒权重是否被换过。"""
    manifest = ROOT / "models" / "MANIFEST.json"
    if not manifest.exists():
        return
    data = json.loads(manifest.read_text(encoding="utf-8"))
    variants = data.get("models", {}).get("catdetect", {}).get("variants", {})
    expect = next((v.get("md5") for v in variants.values() if v.get("file") == onnx_path.name), None)
    if not expect:
        return
    actual = md5_of(onnx_path)
    if actual == expect:
        print(f"[ok  ] md5 与 MANIFEST 一致：{actual}")
    else:
        print(f"[warn] md5 不一致：MANIFEST={expect} 实际={actual}")
        print("       上游权重或导出参数变了，记得同步更新 models/MANIFEST.json")


def main() -> int:
    ap = argparse.ArgumentParser(description="下载 yolov8n 并导出 ONNX")
    ap.add_argument("--pt-only", action="store_true", help="只下载 .pt，不导出")
    ap.add_argument("--force", action="store_true", help="已存在也重新下载")
    ap.add_argument("--out", default=str(MODELS / ONNX_NAME), help="ONNX 输出路径")
    args = ap.parse_args()

    MODELS.mkdir(parents=True, exist_ok=True)
    out_path = Path(args.out)

    if out_path.exists() and not args.force and not args.pt_only:
        print(f"[skip] 已有 {out_path}")
        check_manifest(out_path)
        return 0

    pt_path = Path(tempfile.gettempdir()) / PT_NAME
    fetch_pt(pt_path, force=args.force)
    if args.pt_only:
        print(f"完成：{pt_path}")
        return 0

    export_onnx(pt_path, out_path)
    size_mb = out_path.stat().st_size / 1024 / 1024
    print(f"[done] {out_path}  {size_mb:.1f} MB")
    check_manifest(out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
