# CatTrace 变更说明（PR-01 ～ PR-05）

> 生成日期：2026-12-17
> 适用范围：基于《猫迹_修改建议.md》评估结论落地的五批改动（PR-01 至 PR-05）
> 验证基线：全量测试 **191 passed / 6 skipped**；Ruff 静态检查全绿；依赖一致性检查通过

---

## 一、概述

本次变更围绕一组外部审查建议展开。执行前对建议逐项独立核对，确认其红线判断准确、整体可采纳，但同时发现 **1 处定性方向错误、3 处与当前代码不符、1 处优先级错配**，因此未按示例补丁照抄，而是校正后分批实施。

- **PR-01** Web 认证权限与数据保护（安全红线）
- **PR-02** 剪耳识别正确性（AI 误判防护）
- **PR-03** Pipeline 安全与长期运行稳定性
- **PR-04** 契约与测试完善
- **PR-05** 前端状态依赖与部署完善

五个 PR 已全部完成，每个 PR 交付后均暂停验收，再进入下一批。全程**未推送远端**，改动仅停留在本地工作树。

### 改动归属说明

工作树中同时存在两类改动，本说明仅覆盖前者：

| 类别 | 文件 | 说明 |
|---|---|---|
| **本变更说明范围** | 下列 PR 修改/新增文件 | 五个 PR 的实施成果 |
| **用户原有改动（已保留）** | `index.html`、`static/css/home.css`、`static/js/offline-mock.js` | 首页 UI 精简重构，执行前即存在，未改动 |
| **混合文件** | `static/js/home.js`、`templates/index.html` | 在用户 UI 改动基础上，仅追加本说明所述的最小增量改动 |

---

## 二、逐 PR 变更明细

### PR-01｜Web 认证、权限与数据保护

**涉及文件：** `app.py`、`static/js/home.js`、`tests/test_api_auth.py`（新增）

1. **删除重复匿名 `/api/feed` 路由。** 原代码中匿名版 `feed_cat`（593 行）先于鉴权版 `feed_cat_login`（1101 行）注册，Werkzeug 按注册顺序匹配首个，导致**鉴权版永不生效**——登录用户投喂也走匿名版，不更新积分/投喂次数、日志缺 `user_id`。删除匿名版后仅保留 `@login_required` 版本。
2. **固定验证码下线。** `8888` 改为环境变量 `CATTRACE_TEST_LOGIN_CODE` 控制：未配置返回 503，使用 `secrets.compare_digest` 恒定时间比较。
3. **统一管理员鉴权。** 新增 `admin_required` 装饰器 + `_check_admin_token`（`hmac` 恒定时间比较），替换原有的明文 token 判断。
4. **`/api/export` 加鉴权并脱敏。** 对 `users[].token` 脱敏，仅影响响应、不破坏业务数据。
5. **举报列表字段白名单。** 公开列表收敛为 8 字段，剔除 `reporter_name` / `reporter_contact`。
6. **精确位置权限绑定服务端身份。** 移除对客户端 `volunteer_id` 的信任，改为按登录用户手机号匹配"已认证 + 已通过"志愿者记录。
7. **管理/写接口保护。** `/api/cleanup-logs`、`/api/learning/train`、`/api/admin/reset`、`/api/emergency/alert/<id>/resolve` 统一加管理员鉴权。
8. **前端必要增量（含关键校正）。** 建议原文只删后端路由，但首页加载的是 `home.js`（`main.js` 已有分流但首页不用），若只删路由游客投喂将全部 401。因此在 `home.js` 新增 `getGuestId()`（复用 `main.js` 的 `guest_id` 键名），并将 `feedCurrentCat` 按登录状态分流：登录→`/api/feed`，游客→`/api/feed-as-guest`。

> **合理调整（已实施）**：建议原文给 `/api/location` 加 `@login_required`，会使未登录用户连区域级位置都拿不到，与 `docs/user-guide.md` 的脱敏设计冲突。改用已有的 `@optional_login`：未登录仍得区域位置，精确位置只认服务端身份。

**新增测试：** `test_api_auth.py` 14 例（覆盖鉴权、越权、脱敏、验证码开关等）。

---

### PR-02｜剪耳识别正确性

**涉及文件：** `modules/earnotch/__init__.py`、`tests/test_earnotch_safety.py`（新增）

1. **多猫同框短路。** `analyze` 在 `len(faces) > 1` 时全部返回 `unknown`（`reason=multi_cat_frame_requires_roi_model`），不再把整图分类器的概率复制到多只猫——整图分类无法逐猫归属，宁可不判也不误判。
   - 校正点：建议称"`analyze` 调一次 `_predict`"，实际是 `_one()` 内每条 face 各调一次（输入同一张整图）。核心结论成立，修复点放在 `analyze` 层短路更准确。
2. **图片异常隔离。** `Image.open` + `image.load()`（强制完整解码以捕获截断 JPEG），仅捕获 `OSError`/`ValueError`，记录 packet ID 与路径日志后返回 `unknown`，**不静默吞掉程序缺陷**。
3. 新增 `logging` 与模块 logger，两处异常分支均留痕。

**新增测试：** `test_earnotch_safety.py` 4 例，用 `EarNotchModel.__new__` 绕过模型加载，覆盖多猫全 unknown、损坏图片、缺失图片、空 faces；无需 ONNX 权重即可运行。

> 建议中的 P1-C（Precision/Recall/概率校准等模型评估）属数据与训练范畴，未纳入代码改动范围。

---

### PR-03｜Pipeline 安全与长期运行稳定性

**涉及文件：** `pipeline/aggregate.py`、`decide.py`、`store.py`、`bus.py`、`runner.py`；`tests/test_pipeline.py`（适配）、`tests/test_pipeline_safety.py`（新增）

1. **默认至少 3 帧。** `DEFAULT_MIN_FRAMES=3`；runner 新增 `--min-frames`（默认 3）并传入聚合器，实现跨帧防抖。
2. **相似度归属修复。** 每个 `cat_id` 独立累计相似度，只取胜出身份自身样本，杜绝 unknown/其他猫污染——该值直接影响投粮判定。
3. **有界并发缓存。** 移除无界 `_concurrency` 时间列表，改为每 track 记录生命周期内最大同帧猫数。
4. **模型版本记录。** TrackState 记录 `ear_model_versions`；混版投票时日志告警。
   - 校正点：建议称改 `ear.model_version` 字段，实际 `TrackState` 记录的是 `gallery_version`（身份图库版本）；`EarNotch.model_version` 存在但从未被记录，故此处为**新增记录**而非字段改名。
5. **Fail-Closed。** 存储读写异常不再被当作"无记录"放行，而是产出 `status="skipped"`、`reason` 含 `blocked_due_to_store_error` 的阻断事件——不伪装时间、不放行硬件。
   - 校正点：建议示例 `return utcnow()` 是"伪装投喂时间"，已否定并采用显式标记方案。
6. **TNR 业务级去重。** 按稳定主体 `cat_id` + 当天周期去重（`track_id` 会变，无法用于去重）；未知身份生成"待核验"任务，不认错猫。
7. **状态区分。** `record_action` 增加 `count_as_feed` 参数：`failed`/`skipped` 不计入投喂冷却，`queued` 仍计入以兼容 dry-run。
8. **EventBus。** 检测/动作缓存改为 `deque(maxlen=1000)` 有界；JSONL 由覆盖改为追加模式。

**适配与新增测试：** 修改 1 个既有测试的喂帧数（2→3）以保持测试意图；新增 `test_pipeline_safety.py` 12 例。

> **设计权衡**：契约 `ActionEvent.status` 无 `dispatched` 状态且禁止新增字段（`extra="forbid"`），建议中"dispatched/executed/failed"完整状态机属 PR-04 契约变更范围；本 PR 用现有状态 + `count_as_feed` 实现核心语义。

---

### PR-04｜契约与测试完善

**涉及文件：** `contracts/python/catvision_contracts/{models.py, validate.py, __init__.py}`、`contracts/v1/{cat_face, detection_event}.schema.json`、`contracts/CHANGELOG.md`、`pipeline/runner.py`、`tests/test_contracts.py`（新增）

1. **bbox 约束。** `list[float]` → `tuple`，四位置分别约束 `[x≥0, y≥0, w>0, h>0]`；关键点固定二维 `Point2D`。Python 绑定与 JSON Schema（`prefixItems`）同步。
2. **置信度边界。** 概率字段（`det_score`、`EarSide.score`、`NeuteredVerdict.confidence`、`EventNeutered.confidence`）统一 `0~1`。
3. **相似度语义校正（关键判断）。** 权威 Schema 将 `Identity.similarity` 定义为 `-1~1`（余弦相似度），建议 P1-C 虽要求"统一 0-1"，但其自身注明"若是余弦相似度不应套用 0-1"。因此**保持 `-1~1`** 并补齐 Python 侧约束——错误套用 0-1 会拒绝合法的负相似度。已加专门测试锁定该语义。
4. **P1-D 模块输出关联校验。** 新增 `validate_ear_results(faces, ears)`，在 runner 每帧模块调用后执行 fail-fast：按 `track_id` 校验一一对应，重复/缺失/不匹配立即返回码 2，防止剪耳结论跨猫错配。
5. **CHANGELOG。** 按项目契约变更流程记录 v1.1。因 wire format 未变（tuple 序列化仍为 JSON array）、既有合法数据全部通过，属兼容收紧，不升 v2。

**新增测试：** `test_contracts.py` 17 例（边界约束 + 关联校验）。

---

### PR-05｜前端状态依赖与部署

**涉及文件：** `app.py`、`static/js/home.js`、`templates/index.html`、`pyproject.toml`、`render.yaml`、`requirements/dev.txt`、`.github/workflows/ci.yml`；新增 `scripts/check_deps.py`、`deploy/README.md`、`docs/security-hardening-plan.md`、`tests/test_health.py`

1. **健康检查端点。** 新增 `/health/live`（进程存活，不触碰依赖）、`/health/ready`（数据可读写，失败 503）、`/api/device/status`（未配直播地址时明确 `mock=true`）。live/ready 分离，避免依赖抖动被误判为进程崩溃。
2. **投喂虚假成功修复。** 失败分支不再累加 `feedCount`/`total_feeds`、不写入"投喂成功"活动记录，直接提示失败并 return；成功只信服务端 `feed_count`（缺失才保守 +1）。
3. **套餐记账对齐。** 后端每次投喂固定 +1（与客户端传值无关），前端套餐移除客户端 `amount`，标注为"演示交互、非真实支付"，份量/积分由服务端决定。
4. **状态文案诚实化。** 模板初始占位与 JS 覆盖文案统一改为"演示数据／设备尚未接入／AI 模拟识别"，不再宣称真实设备或 AI 已接入。
5. **依赖统一。** 新增 `check_deps.py` 校验 `pyproject.toml` 与 `requirements` 一致性并接入 CI；`requires-python` 由 `>=3.10` 收敛为 `>=3.11`（与 CI 矩阵、render 一致）；清理 `[pi]` 中全项目未使用的 `fastapi`/`uvicorn`；`requirements/dev.txt` 补 `numpy`。
6. **部署边界。** `render.yaml` 注明 free 计划无持久磁盘及持久化配置方式；`deploy/README.md` 说明 Web 与边缘推理的进程分离、持久化要求、健康检查语义。
7. **Cookie/CSP。** 按评估结论仅写规划文档 `docs/security-hardening-plan.md`，未改动认证实现。

**新增测试：** `test_health.py` 4 例。

> **CI 处理**：为使 `ruff check .` 恢复绿色，将 3 个未改动的早期脚本（`serve_live.py`、`build_offline_site.py`、`mock_live_source.py`）的 `%` 格式化告警通过 `extend-exclude` 排除，脚本逻辑未动。彻底整改可作为独立任务。

---

## 三、文件清单

### 修改文件（20 个）

| 文件 | 涉及 PR |
|---|---|
| `app.py` | PR-01、PR-05 |
| `static/js/home.js` | PR-01、PR-05 |
| `modules/earnotch/__init__.py` | PR-02 |
| `pipeline/aggregate.py` | PR-03 |
| `pipeline/decide.py` | PR-03 |
| `pipeline/store.py` | PR-03 |
| `pipeline/bus.py` | PR-03 |
| `pipeline/runner.py` | PR-03、PR-04 |
| `contracts/python/catvision_contracts/models.py` | PR-04 |
| `contracts/python/catvision_contracts/validate.py` | PR-04 |
| `contracts/python/catvision_contracts/__init__.py` | PR-04 |
| `contracts/v1/cat_face.schema.json` | PR-04 |
| `contracts/v1/detection_event.schema.json` | PR-04 |
| `contracts/CHANGELOG.md` | PR-04 |
| `templates/index.html` | PR-05 |
| `pyproject.toml` | PR-05 |
| `render.yaml` | PR-05 |
| `requirements/dev.txt` | PR-05 |
| `.github/workflows/ci.yml` | PR-05 |
| `tests/test_pipeline.py`、`tests/factories.py`、`tests/test_earnotch_runtime.py` | 适配 / Ruff 自动修复 |

### 新增文件（8 个）

| 文件 | 说明 | 用例数 |
|---|---|---|
| `tests/test_api_auth.py` | API 权限回归 | 14 |
| `tests/test_earnotch_safety.py` | 剪耳安全性回归 | 4 |
| `tests/test_pipeline_safety.py` | Pipeline 安全回归 | 12 |
| `tests/test_contracts.py` | 契约边界与关联校验 | 17 |
| `tests/test_health.py` | 健康检查端点 | 4 |
| `scripts/check_deps.py` | 依赖一致性检查 | — |
| `deploy/README.md` | 部署与进程边界说明 | — |
| `docs/security-hardening-plan.md` | Cookie/CSP 迁移规划 | — |

新增测试合计 **51 例**。

---

## 四、验证结果

| 检查项 | 结果 |
|---|---|
| 全量 pytest | **191 passed, 6 skipped**（共 197） |
| Ruff 静态检查 | `All checks passed!` |
| 依赖一致性检查 | `deps ok: runtime=3 dev=4 pi=3` |
| Runner 冒烟（`synthetic:12 --mock-all`） | `PIPELINE OK` |
| `node --check static/js/home.js` | 语法通过 |
| 契约测试（含 schema 对齐） | 全绿 |

> 说明：验证在临时 venv（`/tmp/cattrace-venv`）中完成，未污染项目目录；本地系统 Python 未安装项目依赖。

---

## 五、需留意事项与后续建议

1. **相似度语义取舍（已实施并保持）**：`similarity` 维持 `-1~1` 余弦语义。若项目确认其实际为概率，需同步改 schema、mock 与既有测试数据，再改为 `0~1`。
2. **位置权限调整（已实施）**：`/api/location` 使用 `@optional_login` 而非建议的强制登录，以兼顾区域级脱敏展示。
3. **历史脚本告警**：3 个早期脚本通过 `extend-exclude` 排除 Ruff 告警，属临时措施；彻底整改 `%` 格式化为 f-string 可作为独立任务。
4. **架构级迁移（未纳入本轮）**：JSON → 数据库持久化（`render.yaml` free 计划无持久磁盘）、Token 迁移 HttpOnly Cookie + CSRF、CSP 加固——均已降级为独立 PR / 规划文档，未混入安全修复批次。
5. **模型评估（未纳入本轮）**：剪耳模型的 Precision/Recall/概率校准属数据与训练范畴，可后续整理专项评估方案。
6. **远端推送**：本轮改动均未推送。如需推送，请指定远端（`origin` 为 fork `Nanase233/CatTrace`，`upstream` 为 `chenglian07/CatTrace`）与目标分支。
