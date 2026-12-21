"""Run with python -m unittest discover -s tests -p test_snapshot_scan.py."""
import ctypes
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

# Only the Windows API boundary is simulated. Never open a process.
with patch.object(ctypes, "WinDLL", create=True):
    import snapshot
    import live_collector as live


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.snap = snapshot.Snapshot()
        self.data = struct.pack("<4Q", 11, 12, 13, 11)
        self.base = 0x70000000000
        self.snap.regions = lambda: [dict(base=self.base, size=len(self.data),
                                          state=0x1000, protect=4)]

    def read(self, handle, addr, buf, size, count):
        offset = addr.value - self.base
        ctypes.memmove(buf, self.data[offset:offset + size], size)
        count._obj.value = size
        return True

    def test_retry_only_failed_block(self):
        for fallback in (False, True):
            with self.subTest(fallback=fallback), patch.dict(
                    sys.modules, {"numpy": None} if fallback else {}):
                self.snap._heap_scan_cache.clear()
                offsets = []

                def read(handle, addr, buf, size, count):
                    offsets.append(addr.value - self.base)
                    if len(offsets) == 2:
                        # A successful short read must not commit a partial block.
                        return self.read(handle, addr, buf, 8, count)
                    return self.read(handle, addr, buf, size, count)

                with patch.object(snapshot.k, "ReadProcessMemory", read):
                    hits, stats = self.snap.scan_heap_classes([11, 13], 16, True)
                    self.assertEqual(offsets, [0, 16, 16])
                    self.assertEqual(stats["bytes"], 32)
                    self.assertEqual(stats["errors"], 0)
                    self.assertEqual(hits[13], [self.base + 16])
                    self.assertEqual(self.snap.find_heap_class(11), [self.base, self.base + 24])
                    self.assertEqual(len(offsets), 3)

    def test_partial_hits_survive_without_poisoning_cache(self):
        def first_block_only(handle, addr, buf, size, count):
            if addr.value != self.base:
                return False
            return self.read(handle, addr, buf, size, count)

        with patch.object(snapshot.k, "ReadProcessMemory", self.read):
            self.snap.scan_heap_classes([13], 16)
        with patch.object(snapshot.k, "ReadProcessMemory", first_block_only):
            hits, stats = self.snap.scan_heap_classes([13, 11], 16, True)
            self.assertEqual(stats["errors"], 1)
            self.assertEqual(stats["bytes"], 16)
            self.assertEqual(hits, {13: [self.base + 16], 11: [self.base]})
            self.assertEqual(self.snap._heap_scan_cache, {13: [self.base + 16]})
        with patch.object(snapshot.k, "ReadProcessMemory", self.read):
            self.assertEqual(self.snap.find_heap_class(11), [self.base, self.base + 24])

    def test_failed_scan_is_not_cached(self):
        with patch.object(snapshot.k, "ReadProcessMemory", return_value=False) as read:
            _, stats = self.snap.scan_heap_classes([11], 32, True)
            self.assertEqual(stats["errors"], 1)
            self.assertEqual(read.call_count, 2)
            self.assertNotIn(11, self.snap._heap_scan_cache)
        with patch.object(snapshot.k, "ReadProcessMemory", self.read):
            self.assertEqual(self.snap.find_heap_class(11), [self.base, self.base + 24])


class FrameTests(unittest.TestCase):
    def test_first_frame(self):
        for initial in (None, 2048, 4096):
            with self.subTest(initial=initial), tempfile.TemporaryDirectory() as state, \
                    patch.object(live, "STATE", state):
                col = live.Collector.__new__(live.Collector)
                col.max_frames = col.frame = 1
                col.fast = dict(active={"7": 1}, positions={"7": [1, 2, 3]}, root_map={})
                col.meta = {"7": dict(asset="mine", category="mineral")}
                col.proto = {"7": initial} if initial else {}
                col.proto_state = {}
                col.missing_seen = set()
                col.last_scan = -10
                col.entity_candidates = [initial] if initial else []
                col.klass = {"entitydata": 33}
                col.r = Mock()
                col.snap = Mock()
                col.snap.find_heap_class.return_value = [4096]
                col.snap.u64.return_value = col.snap.u32.return_value = 0
                col.snap.read.side_effect = lambda addr, n: bytes(n)
                fields = {4096: 33, 4096 + 0x208: 7, 4096 + 0x184: 55, 4096 + 0x174: 3}
                col.br = lambda requests, strict: [
                    fields.get(addr, 0).to_bytes(n, "little") for addr, n in requests]
                col.refresh()
                self.assertEqual(col.proto_state["7"]["hp"], 55)
                self.assertEqual(col.proto_state["7"]["count"], 3)
                self.assertEqual(col.snap.find_heap_class.call_count, int(initial != 4096))
