# 契约变更记录

格式：`日期 · 版本 · 改动 · 原因 · 影响`

破坏性变更必须升版本目录（`v1` → `v2`），并在此说明迁移方式。

---

## v1.1 — 约束收紧 + 新增 CatDetection（2026-12-17）

本次为**向后兼容的变更**：wire format 未变（Python `tuple` 序列化后仍是
JSON array，schema 的 `minItems`/`maxItems` 未改），所有符合语义的既有数据
照常通过；同时新增一个契约。无需升 v2 目录。

### 约束收紧（PR-04）

- `CatFace.bbox` / `Landmarks` 关键点：`list` → `tuple`，bbox 约束为
  `[x>=0, y>=0, w>0, h>0]`，关键点固定二维。原因：防止访问 `bbox[2..3]`
  越界及负宽高导致的错误裁剪。影响：猫脸模块产出端。
- 置信度边界与 Python 绑定对齐：概率字段 `det_score` / `EarSide.score` /
  `NeuteredVerdict.confidence` / `EventNeutered.confidence` 统一 `0..1`；
  `similarity` 是**余弦相似度**，合法域 `-1..1`（非概率，不得套用 `0..1`），
  `cat_face` / `detection_event` 两个 schema 均显式标注该范围。
  影响：猫脸、耳标、聚合产出端。
- 新增 `validate_ear_results(faces, ears)`：管道在模块输出后按 `track_id`
  校验一一对应，防止剪耳结论跨猫错配。影响：`pipeline/runner.py`。
- 同步更新：`models.py`、`contracts/v1/*.schema.json`、
  `tests/contract/`、`tests/test_contracts.py`。

### 新增 CatDetection（cater 模型接入）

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
