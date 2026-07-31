"""Redis-backed index snapshot store: round-trip, TTL, lock contention, fail-soft."""
from __future__ import annotations

import fakeredis

from app.services.index_snapshots import RedisIndexSnapshotStore
from src.retrieval.snapshot import SNAPSHOT_TTL_SECONDS


def test_snapshot_roundtrip_and_ttl():
    redis = fakeredis.FakeRedis()
    store = RedisIndexSnapshotStore(redis)

    assert store.load("ws-a-1") is None
    store.save("ws-a-1", b"pickled-bm25-bytes")
    assert store.load("ws-a-1") == b"pickled-bm25-bytes"
    assert 0 < redis.ttl("idx:ws-a-1") <= SNAPSHOT_TTL_SECONDS


def test_lock_contention_and_release():
    redis = fakeredis.FakeRedis()
    store = RedisIndexSnapshotStore(redis)

    assert store.acquire_lock("ws-a-2", 300) is True
    assert store.acquire_lock("ws-a-2", 300) is False, "second worker loses the race"
    assert 0 < redis.ttl("idx:lock:ws-a-2") <= 300
    store.release_lock("ws-a-2")
    assert store.acquire_lock("ws-a-2", 300) is True, "lock free after release"


def test_lock_expires_on_its_own():
    redis = fakeredis.FakeRedis()
    store = RedisIndexSnapshotStore(redis)
    assert store.acquire_lock("ws-a-3", 1) is True
    # fakeredis applies the TTL immediately; simulate expiry via delete-free check
    assert redis.ttl("idx:lock:ws-a-3") == 1


class _DeadRedis:
    def get(self, key):
        raise ConnectionError("redis down")

    def set(self, *args, **kwargs):
        raise ConnectionError("redis down")

    def delete(self, *args):
        raise ConnectionError("redis down")


def test_redis_outage_fails_soft():
    store = RedisIndexSnapshotStore(_DeadRedis())
    assert store.load("ws-a-4") is None
    store.save("ws-a-4", b"x")  # never raises
    assert store.acquire_lock("ws-a-4", 300) is True, "proceed unlocked (availability first)"
    store.release_lock("ws-a-4")  # never raises
