# 契约变更记录

格式：`日期 · 版本 · 改动 · 原因 · 影响`

破坏性变更必须升版本目录（`v1` → `v2`），并在此说明迁移方式。

---

## v1.1 — 新增 CatDetection

- 新增 `cat_detection.schema.json`（`catvision.cat_detection/1.0`）：猫体检测模块
  （YOLOv8n，COCO `class_id=15`）产出的单只猫整只猫框
- 与 `CatFace` 的分工：`CatDetection` 只回答"猫在哪"，不含关键点、也不是猫脸框；
  下游按它裁出单只猫再判剪耳，避免整帧判断混入背景
- 非破坏性：只新增契约，v1.0 的 5 个契约字段未改动
- 影响：新增 `modules/detect`、`scripts/pi_phone_demo.py`（默认关闭，`--detector yolo` 开启）

## v1.0 — 冻结

- 建立 5 个契约：`FramePacket` / `CatFace` / `EarNotch` / `DetectionEvent` / `ActionEvent`
- 关键约定：
  - 帧只传路径（`image_path`），不传 base64
  - `CatFace.landmarks` 固定 7 点，耳尖可为 `null`
  - `EarNotch`：`visible=false` ⇒ `notched=null`（JSON Schema 强制）
  - 对外只发聚合后的 `DetectionEvent`，不暴露单帧结果
  - `DetectionEvent.evidence.concurrent_tracks` 用于「多猫不投粮」判断
- 影响：全体
