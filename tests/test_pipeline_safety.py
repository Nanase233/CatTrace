"""PR-03：Pipeline 安全与长期运行稳定性回归测试。

覆盖：
- 默认 min_frames=3：单帧/双帧不产出事件。
- 相似度只归属胜出身份，不被 unknown/其他猫污染。
- 并发统计有界（每 track 记录最大同帧猫数）。
- 存储读取异常时 fail closed：产出 skipped 阻断事件，不放行真实动作。
- TNR 按 cat_id 业务级去重；未知身份生成待核验任务。
- EventBus 有界缓存；JSONL 追加模式。
- Store：failed 不计入投喂冷却；last_action_at_for_cat 按猫查询。
"""

from __future__ import annotations

from catvision_contracts import EventCat, EventNeutered

from pipeline.aggregate import DEFAULT_MIN_FRAMES, TrackAggregator
from pipeline.bus import EventBus
from pipeline.decide import STORE_ERROR_REASON, DecisionConfig, DecisionEngine
from pipeline.store import Store
from tests.factories import (
    TS,
    sample_cat_face,
    sample_detection_event,
    sample_ear_notch,
    sample_frame_packet,
)


def _det(**over):
    kwargs = dict(
        cat=EventCat(cat_id="cat-001", name="大橘", similarity=0.88, decision="matched"),
        neutered=EventNeutered(value=True, confidence=0.91),
    )
    kwargs.update(over)
    return sample_detection_event(**kwargs)


# --- 聚合 -------------------------------------------------------------------

def test_default_min_frames_is_three() -> None:
    assert DEFAULT_MIN_FRAMES == 3
    agg = TrackAggregator()  # 默认参数
    for i in range(2):
        agg.update(sample_frame_packet(seq=i), [sample_cat_face()], [sample_ear_notch()])
    assert agg.flush_all() == [], "不足 3 帧不应产出事件"


def test_similarity_not_polluted_by_unknown() -> None:
    """胜出猫的相似度只取它自己的样本，不被 unknown 帧拉低。"""
    from catvision_contracts import Identity

    agg = TrackAggregator()
    good = Identity(cat_id="cat-001", name="大橘", similarity=0.95,
                    decision="matched", gallery_version="g1")
    bad = Identity(cat_id=None, name=None, similarity=0.10,
                   decision="unknown", gallery_version="g1")
    for i in range(4):
        identity = good if i < 3 else bad
        agg.update(sample_frame_packet(seq=i), [sample_cat_face(identity=identity)], [])

    ev = agg.flush_all()[0]
    assert ev.cat.decision == "matched"
    assert ev.cat.cat_id == "cat-001"
    # (0.95*3)/3 = 0.95，不应被 0.10 的 unknown 帧污染成 0.74
    assert ev.cat.similarity == 0.95


def test_concurrent_tracks_bounded_per_track() -> None:
    """并发数记录为每 track 生命周期内最大同帧猫数，无全局历史列表。"""
    agg = TrackAggregator()
    for i in range(3):
        a = sample_cat_face(track_id="t-0001")
        b = sample_cat_face(track_id="t-0002")
        agg.update(sample_frame_packet(seq=i), [a, b], [])
    ev = agg.flush_track("cam0", "t-0001")
    assert ev.evidence.concurrent_tracks == 2
    assert not hasattr(agg, "_concurrency"), "不应保留无界并发历史列表"


# --- fail closed -------------------------------------------------------------

class _BrokenStore:
    """模拟状态存储读取失败。"""

    def last_feed_at(self, cat_id):
        raise OSError("db read failed")

    def last_action_at(self, track_id, action_type):
        raise OSError("db read failed")

    def last_action_at_for_cat(self, cat_id, action_type):
        raise OSError("db read failed")


def test_store_error_blocks_feed() -> None:
    engine = DecisionEngine(DecisionConfig(dry_run=False), store=_BrokenStore())
    acts = engine.decide(_det())
    feed = [a for a in acts if a.type == "FEED_DISPENSE"]
    assert feed, "存储异常应产出一条阻断事件供审计"
    assert feed[0].status == "skipped"
    assert STORE_ERROR_REASON in feed[0].reason
    assert feed[0].payload.get("blocked") is True


def test_store_error_blocks_tnr() -> None:
    engine = DecisionEngine(DecisionConfig(), store=_BrokenStore())
    ev = _det(neutered=EventNeutered(value=False, confidence=0.9))
    acts = engine.decide(ev)
    tnr = [a for a in acts if a.type == "TNR_TASK_CREATED"]
    assert tnr
    assert tnr[0].status == "skipped"
    assert STORE_ERROR_REASON in tnr[0].reason


# --- TNR 业务去重 ------------------------------------------------------------

def test_tnr_dedup_by_cat_id_same_day() -> None:
    store = Store(":memory:")
    engine1 = DecisionEngine(DecisionConfig(), store=store)
    ev = _det(neutered=EventNeutered(value=False, confidence=0.9))
    first = [a for a in engine1.decide(ev) if a.type == "TNR_TASK_CREATED"]
    assert len(first) == 1
    store.record_action(first[0])

    # 换 track、清掉内存防抖，模拟同一只猫下次进画面
    engine2 = DecisionEngine(DecisionConfig(debounce_seconds=0), store=store)
    second = [a for a in engine2.decide(_det(track_id="t-9999",
               neutered=EventNeutered(value=False, confidence=0.9)))
              if a.type == "TNR_TASK_CREATED"]
    assert second == [], "同一只猫当天不应重复建 TNR 任务"


def test_tnr_unknown_identity_is_verification_task() -> None:
    engine = DecisionEngine()
    ev = _det(
        cat=EventCat(cat_id=None, name=None, similarity=None, decision="unknown"),
        neutered=EventNeutered(value=False, confidence=0.9),
    )
    acts = [a for a in engine.decide(ev) if a.type == "TNR_TASK_CREATED"]
    assert len(acts) == 1
    assert acts[0].cat_id is None
    assert acts[0].payload.get("needs_verification") is True
    assert "核验" in acts[0].reason


# --- 总线 --------------------------------------------------------------------

def test_bus_cache_is_bounded() -> None:
    bus = EventBus(cache_size=5)
    for i in range(10):
        bus.publish(sample_detection_event(**{"event_id": f"det-{i}"}))
    assert len(bus.detections) == 5


def test_jsonl_appends_across_instances(tmp_path) -> None:
    jl = tmp_path / "events.jsonl"
    bus1 = EventBus(cache_size=10)
    bus1.to_jsonl(jl)
    bus1.publish(sample_detection_event(**{"event_id": "det-1"}))
    bus1.close()

    bus2 = EventBus(cache_size=10)
    bus2.to_jsonl(jl)
    bus2.publish(sample_detection_event(**{"event_id": "det-2"}))
    bus2.close()

    lines = jl.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2, "重启后应追加而非覆盖"


# --- 存储 --------------------------------------------------------------------

def test_failed_feed_not_counted_in_cooldown() -> None:
    from tests.factories import sample_action_event

    store = Store(":memory:")
    failed = sample_action_event(status="failed", **{"type": "FEED_DISPENSE", "cat_id": "cat-001"})
    store.record_action(failed)
    assert store.last_feed_at("cat-001") is None, "失败的动作不应进入投喂冷却"


def test_skipped_feed_not_counted_in_cooldown() -> None:
    from tests.factories import sample_action_event

    store = Store(":memory:")
    skipped = sample_action_event(status="skipped", **{"type": "FEED_DISPENSE", "cat_id": "cat-001"})
    store.record_action(skipped)
    assert store.last_feed_at("cat-001") is None


def test_last_action_at_for_cat() -> None:
    from tests.factories import sample_action_event

    store = Store(":memory:")
    ev = sample_action_event(status="queued", **{"type": "TNR_TASK_CREATED", "cat_id": "cat-001"})
    store.record_action(ev)
    assert store.last_action_at_for_cat("cat-001", "TNR_TASK_CREATED") == TS
    assert store.last_action_at_for_cat("cat-999", "TNR_TASK_CREATED") is None
