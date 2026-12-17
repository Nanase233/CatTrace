"""SQLite 状态存储。

只存决策需要跨进程记住的东西：
- 上次投粮时间（6 小时去重靠它）
- 发过的事件（前端查历史、避免重复推送）

用标准库 sqlite3，不引依赖；表结构改动不频繁，不用 ORM。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS action_events (
    event_id    TEXT PRIMARY KEY,
    emitted_at  TEXT NOT NULL,
    type        TEXT NOT NULL,
    track_id    TEXT,
    cat_id      TEXT,
    reason      TEXT NOT NULL,
    payload     TEXT NOT NULL,
    status      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_action_cat_type ON action_events(cat_id, type, emitted_at);
CREATE INDEX IF NOT EXISTS idx_action_track    ON action_events(track_id, emitted_at);

CREATE TABLE IF NOT EXISTS detection_events (
    event_id     TEXT PRIMARY KEY,
    emitted_at   TEXT NOT NULL,
    camera_id    TEXT NOT NULL,
    track_id     TEXT NOT NULL,
    cat_id       TEXT,
    decision     TEXT NOT NULL,
    neutered     INTEGER,
    payload      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS feed_log (
    cat_id     TEXT PRIMARY KEY,
    last_feed  TEXT NOT NULL
);
"""


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


class Store:
    """默认落 SQLite；:memory: 可用于测试。"""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # -- 写入 -------------------------------------------------------------
    def record_action(self, event, *, count_as_feed: bool | None = None) -> None:
        """记录动作事件。

        count_as_feed 控制本次动作是否计入该猫的「实际投喂」冷却记录：
        - None（默认）：queued/executed 计入，failed/skipped 不计入。
          queued 计入是为兼容 dry-run（设备不执行、状态恒为 queued）；
          真实投喂成功后执行端应把状态推进到 executed。
        - False：明确不计入（执行失败后的重试排队等）。
        - True：强制计入。

        这样设备执行失败（failed）或被阻断（skipped）不会误触发 6 小时冷却。
        注意契约 ActionEvent.status 尚无 dispatched，状态机细化属 PR-04 范围。
        """
        self.conn.execute(
            "INSERT OR REPLACE INTO action_events VALUES (?,?,?,?,?,?,?,?)",
            (
                event.event_id,
                event.emitted_at.isoformat(),
                event.type,
                event.track_id,
                event.cat_id,
                event.reason,
                json.dumps(event.payload, ensure_ascii=False),
                event.status,
            ),
        )
        if count_as_feed is None:
            count_as_feed = event.status in ("queued", "executed")
        if event.type == "FEED_DISPENSE" and count_as_feed and event.cat_id:
            self.conn.execute(
                "INSERT OR REPLACE INTO feed_log VALUES (?,?)",
                (event.cat_id, event.emitted_at.isoformat()),
            )
        self.conn.commit()

    def record_detection(self, event) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO detection_events VALUES (?,?,?,?,?,?,?,?)",
            (
                event.event_id,
                event.emitted_at.isoformat(),
                event.camera_id,
                event.track_id,
                event.cat.cat_id,
                event.cat.decision,
                None if event.neutered.value is None else int(event.neutered.value),
                json.dumps(event.to_dict(), ensure_ascii=False),
            ),
        )
        self.conn.commit()

    # -- 查询 -------------------------------------------------------------
    def last_feed_at(self, cat_id: str) -> datetime | None:
        row = self.conn.execute("SELECT last_feed FROM feed_log WHERE cat_id = ?", (cat_id,)).fetchone()
        if not row:
            return None
        return datetime.fromisoformat(row["last_feed"])

    def last_action_at(self, track_id: str, action_type: str) -> datetime | None:
        row = self.conn.execute(
            "SELECT emitted_at FROM action_events WHERE track_id = ? AND type = ? "
            "ORDER BY emitted_at DESC LIMIT 1",
            (track_id, action_type),
        ).fetchone()
        return datetime.fromisoformat(row["emitted_at"]) if row else None

    def last_action_at_for_cat(self, cat_id: str, action_type: str) -> datetime | None:
        """按业务主体 cat_id 查最近一次动作，供 TNR 等业务级去重使用。

        与 last_action_at 的区别：track_id 每次进画面都会变，无法阻止同一只猫
        在不同 track / 不同时间重复生成任务；cat_id 才是稳定的业务主体。
        """
        row = self.conn.execute(
            "SELECT emitted_at FROM action_events WHERE cat_id = ? AND type = ? "
            "ORDER BY emitted_at DESC LIMIT 1",
            (cat_id, action_type),
        ).fetchone()
        return datetime.fromisoformat(row["emitted_at"]) if row else None

    def counts(self) -> dict:
        return {
            "action_events": self.conn.execute("SELECT COUNT(*) c FROM action_events").fetchone()["c"],
            "detection_events": self.conn.execute("SELECT COUNT(*) c FROM detection_events").fetchone()["c"],
            "feed_log": self.conn.execute("SELECT COUNT(*) c FROM feed_log").fetchone()["c"],
        }

    def close(self) -> None:
        self.conn.close()
