# 部署边界说明

## 进程分离

CatTrace 部署拆分为两个独立进程域，职责不交叉：

```text
Render / VPS  —  CatTrace Web
  ├── Flask API（用户、救助、投喂业务）
  ├── JSON / 数据库持久化
  └── 同源 MJPEG 直播代理（可选，未配 CATTRACE_LIVE_URL 时关闭）

Raspberry Pi  —  CatVision（见 catvision-camera.service）
  ├── 摄像头采集
  ├── AI 推理（猫/非猫 + 剪耳）
  ├── SQLite 事件队列
  └── 同步 Worker
```

**约束**：实时推理不得作为 Gunicorn Web worker 的启动副作用。Web 侧只消费
数据，不执行模型推理；模型与摄像头仅在 Pi 侧运行。

## 数据持久化

Web 运行时默认使用本地 `data.json`（见 `app.py` 的 `PROJECTCAT_DATA_FILE`）。

- Render **free 计划无持久化磁盘**：重启或重新部署后业务数据会丢失，仅适合演示。
- 生产需切换付费计划 + 持久化磁盘，将 `PROJECTCAT_DATA_FILE` 指向挂载目录
  （如 `/var/data/data.json`）；长期建议迁移到 PostgreSQL。
- 在持久化到位前，页面数据按**演示数据**呈现，见首页状态文案。

## 健康检查

| 端点 | 含义 | 失败表现 |
|------|------|----------|
| `GET /health/live` | Web 进程存活，不触碰依赖 | 非 200 = 进程异常 |
| `GET /health/ready` | 数据文件可读可写 | 503 = 依赖未就绪（不应判进程崩溃） |
| `GET /api/device/status` | 设备/推理接入状态 | `mock=true` 表示未接入真实设备 |

`live` 与 `ready` 分离，避免数据库短暂故障时平台误判进程崩溃而反复重启。
