"""One-shot external PSS snapshot capture for the map page.

No DLL injection and no bridge: PssCaptureSnapshot copies the game process,
then the existing IL2CPP reader parses the copy.
"""
import contextlib
import io
import hashlib
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from snapshot import Snapshot
import live_collector
import field_audit


class BridgeAdapter:
    """Minimal read-only bridge compatible with Collector's batch reads."""

    def __init__(self, snap):
        self.snap = snap

    def read(self, addr, size):
        return self.snap.read(addr, size)

    def close(self):
        return None

    def read_many(self, requests, timeout=3.0, strict=True):
        out = []
        for addr, size in requests:
            try:
                out.append(self.snap.read(addr, size))
            except Exception:
                if strict:
                    raise
                out.append(None)
        return out


def current_game_identity():
    """Full validated identity (pid + image path + creation time), not just PID."""
    from game_process import find_game_process
    return find_game_process()


def current_game_pid():
    return current_game_identity()["pid"]


def configured_uid():
    """World discovery needs the player UID after a game restart. The server
    process may not inherit PP_PLAYER_UID, so fall back to state/config.json."""
    try:
        uid = int(os.environ.get("PP_PLAYER_UID") or 0)
        if uid > 0:
            return uid
    except ValueError:
        pass
    try:
        with open(os.path.join(HERE, "state", "config.json"), encoding="utf-8-sig") as f:
            return int(json.load(f).get("player_uid") or 0)
    except Exception:
        return 0


def _terrain_identity(col):
    """Cheap world identity: EntityManagerCore/PlayerSyncData change when the
    player enters a different map instance. No terrain arrays are read."""
    if col is None:
        return {}
    # `sync` is deliberately not part of the terrain identity: discovery can
    # select a different PlayerSyncData candidate while the same world is
    # active, which used to trigger a full terrain rebuild on every capture.
    return {
        "core": hex(int(getattr(col, "core", 0) or 0)),
        "player_guid": str(getattr(col, "player_guid", "") or ""),
    }


def _read_json(path):
    try:
        with open(path, encoding="utf8") as f:
            return json.load(f)
    except Exception:
        return {}


def _static_cache_path():
    return os.path.join(HERE, "state", "static_entities.json")


def _merge_static_entities(st, loaded, same_map, map_key):
    """Keep only dynamic mineral state + replay fixed reef positions.

    The map page still receives every reef and mineral, but a same-map
    recapture no longer needs their transform data. Mineral positions are
    reused; live hp/count and presence still come from the fresh snapshot.
    If the map instance changed, the cache is discarded.
    """
    entities = [e for e in (st.get("entities") or []) if isinstance(e, dict)]
    old_minerals = loaded.get("minerals") if isinstance(loaded.get("minerals"), dict) else {}
    old_reefs = loaded.get("reefs") if isinstance(loaded.get("reefs"), dict) else {}
    merged = []
    for e in entities:
        cat = e.get("category")
        if cat == "reef":
            if same_map:
                continue
            merged.append(e)
            continue
        if cat == "mineral" and same_map:
            old = old_minerals.get(str(e.get("guid")))
            if isinstance(old, dict):
                for key in ("world_xyz", "grid_xy", "rotation_xyzw"):
                    if old.get(key) is not None:
                        e[key] = old[key]
        merged.append(e)
    if same_map:
        merged.extend(v for v in old_reefs.values() if isinstance(v, dict))
    st["entities"] = merged
    # Keep summary/category counts consistent with the merged payload.
    by_cat = {}
    for e in merged:
        cat = e.get("category") or "unknown"
        by_cat[cat] = by_cat.get(cat, 0) + 1
    summary = st.setdefault("summary", {})
    summary["categories"] = by_cat
    summary["with_transform"] = len(merged)
    summary["with_asset"] = sum(1 for e in merged if e.get("asset_path"))
    summary["with_proto_state"] = sum(1 for e in merged if "hp" in e)
    cache = {
        "map_key": map_key,
        "saved_at": st.get("captured_at"),
        "minerals": {str(e.get("guid")): e for e in merged if e.get("category") == "mineral"},
        "reefs": {str(e.get("guid")): e for e in merged if e.get("category") == "reef"},
    }
    try:
        path = _static_cache_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf8") as f:
            json.dump(cache, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
    except Exception as exc:
        print("static_cache_write_failed", type(exc).__name__, exc, flush=True)
    return st


def _terrain_hash():
    """Hash the raw terrain arrays that build_terrain_height consumes.

    Terrain can be edited in-place while the same world/core stays alive, so
    addresses alone are not a valid "terrain unchanged" test. This smaller
    hash lets us rebuild only for genuine content changes.
    """
    h = hashlib.sha256()
    base = os.path.join(HERE, "state", "terrain-live")
    for name in ("tile-array.bin", "heightmap-levels.bin", "overlay-array.bin"):
        path = os.path.join(base, name)
        if os.path.exists(path):
            h.update(name.encode("ascii"))
            with open(path, "rb") as f:
                while True:
                    chunk = f.read(1024 * 1024)
                    if not chunk:
                        break
                    h.update(chunk)
    return h.hexdigest()


def _cleanup_terrain_live():
    try:
        import shutil
        shutil.rmtree(os.path.join(HERE, "state", "terrain-live"), ignore_errors=True)
    except Exception:
        pass


def capture(pid=None, refresh_terrain=False):
    from game_process import find_game_process, process_identity
    if pid is None:
        game_identity = find_game_process()
        pid = game_identity["pid"]
    else:
        game_identity = process_identity(pid)
        if not game_identity:
            raise RuntimeError("PetitPlanet.exe is not running")
    try:
        print("game_process", "pid=%s" % pid, "image=%s" % game_identity.get("image_path"),
              "created=%s" % game_identity.get("create_time"), flush=True)
    except Exception:
        pass
    from snapshot import Snapshot as _Snapshot
    with _Snapshot(pid=pid, manual_once=True, identity=game_identity) as snap:
        snap.bridge = BridgeAdapter(snap)
        snap.close = lambda: None  # Collector.run closes its source; context frees PSS
        old_connect = live_collector.connect
        loaded_static = {}
        try:
            live_collector.connect = lambda: snap
            terrain_path = os.path.join(HERE, "state", "terrain.json")
            terrain_identity_path = os.path.join(HERE, "state", "terrain_identity.json")
            terrain_hash_path = os.path.join(HERE, "state", "terrain_hash.json")
            old_identity = _read_json(terrain_identity_path)
            try:
                old_hash = str((_read_json(terrain_hash_path) or {}).get("hash", ""))
            except Exception:
                old_hash = ""
            # Read the terrain arrays every capture and hash their content.
            # A map can be edited in place while core/player GUID stay the
            # same, so a pointer identity alone must never suppress a valid
            # terrain rebuild. The expensive image rebuild is still skipped
            # when the content hash is unchanged.
            terrain_ok = False
            terrain_hash = ""
            _probe = None
            import world_ops
            import codex_collector
            try:
                from runtime_reader import Reader as _ProbeReader
                _probe = _ProbeReader(snap)
                if hasattr(snap, "scan_heap_classes"):
                    prewarm_indices = (
                        world_ops.TGRID_CLASS_INDEX,
                        world_ops.TYPE_INDEX["core"],
                        world_ops.TYPE_INDEX["sync"],
                        world_ops.TYPE_INDEX["entity"],
                        world_ops.TYPE_INDEX["camera"],
                        22648,  # lcFishMove
                        1466,   # lcfish
                        codex_collector.CODEX_CLASS,
                    )
                    snap.scan_heap_classes([p for p in (_probe.klass(i) for i in prewarm_indices) if p])
            except Exception as pe:
                print("heap_prewarm_failed", type(pe).__name__, pe, flush=True)
            try:
                if _probe is None:
                    from runtime_reader import Reader as _ProbeReader
                    _probe = _ProbeReader(snap)
                terrain_ok = bool(world_ops.extract_terrain(snap, _probe))
                if terrain_ok:
                    terrain_hash = _terrain_hash()
            except Exception as te:
                print("terrain_probe_failed", type(te).__name__, te, flush=True)
                terrain_ok = False
            # Collector prints per-frame movement/state lines in live mode.
            # A snapshot capture only needs the summaries written by this
            # module; keep the launcher log concise.
            fish_groups = []
            _quiet = io.StringIO()
            with contextlib.redirect_stdout(_quiet):
                col = live_collector.Collector(
                    rate=20.0, write_hz=1000.0, duration=0.35,
                    uid=configured_uid() or None, skip_aux=True,
                    reader=_probe, max_frames=1)
                # Same-map static data: reefs are replayed and mineral
                # coordinates reused; only mineral hp/count/presence is live.
                # Force/missing terrain, a map change, or a genuine terrain
                # content change must do a full read instead of reusing it.
                loaded_static = _read_json(_static_cache_path())
                terrain_ident = _terrain_identity(col)
                map_changed = bool(terrain_ident) and terrain_ident != old_identity
                content_changed = bool(terrain_ok and terrain_hash and terrain_hash != old_hash)
                force_terrain = bool(
                    refresh_terrain or os.environ.get("PP_REFRESH_TERRAIN") == "1")
                missing_terrain = not os.path.exists(terrain_path)
                allow_static = (
                    not force_terrain
                    and not missing_terrain
                    and terrain_ok
                    and not content_changed
                    and not map_changed
                )
                if allow_static and loaded_static and loaded_static.get("map_key") == terrain_ident:
                    col.static_cache = loaded_static
                # Discovery/camera/fishing scans happen inside __init__ and can
                # take longer than the capture loop duration; restart the clock now.
                col.start = time.perf_counter()
                col.run()
                try:
                    import fish_shadow_info
                    _fst = getattr(col, "latest_state", None) or {}
                    fish_groups = fish_shadow_info.collect(
                        snap, col.r, _fst.get("entities") or [],
                        fast=getattr(col, "fast", None) or {},
                        meta=getattr(col, "meta", None) or {})
                except Exception as _fe:
                    fish_groups = []
                    print("fish_groups_failed", type(_fe).__name__, _fe, flush=True)
            # Refresh the player's Codex unlock state in the same PSS snapshot.
            # First capture after a game restart caches CodexData object
            # addresses; every later capture re-reads their current maxStars.
            try:
                codex_collector.collect(snap, pid=pid, identity=game_identity, scan=True, reader=_probe)
            except Exception as ce:
                print("codex_refresh_failed", type(ce).__name__, ce, flush=True)
            # Rebuild only for a real terrain content change, a map change, a
            # missing terrain file, or an explicit refresh request.
            build_terrain = bool(
                force_terrain or missing_terrain or content_changed or map_changed
                or (not terrain_ok and not old_hash)
            )
            if terrain_ok and build_terrain:
                try:
                    # The raw arrays are on disk now. Release the full PSS
                    # clone before the CPU/memory-heavy image rebuild so the
                    # two peaks do not overlap on 16 GB machines; the outer
                    # context exits idempotently.
                    snap.__exit__(None, None, None)
                except Exception:
                    pass
                try:
                    import build_terrain_height
                    build_terrain_height.main()
                except Exception as te:
                    print("terrain_refresh_failed", type(te).__name__, te, flush=True)
                    terrain_ok = False
                if terrain_ok:
                    with open(terrain_identity_path, "w", encoding="utf8") as f:
                        json.dump(terrain_ident, f, ensure_ascii=False, separators=(",", ":"))
                    with open(terrain_hash_path, "w", encoding="utf8") as f:
                        json.dump({"hash": terrain_hash}, f, ensure_ascii=False,
                                  separators=(",", ":"))
                    _cleanup_terrain_live()
                    reason = ("content_changed" if content_changed else
                              "map_changed" if map_changed else "forced")
                    print("terrain_refreshed", reason, terrain_ident.get("core", ""),
                          flush=True)
            elif terrain_ok:
                # No image rebuild: still persist the current map identity
                # and content hash, and discard the scratch arrays.
                with open(terrain_identity_path, "w", encoding="utf8") as f:
                    json.dump(terrain_ident, f, ensure_ascii=False, separators=(",", ":"))
                with open(terrain_hash_path, "w", encoding="utf8") as f:
                    json.dump({"hash": terrain_hash}, f, ensure_ascii=False,
                              separators=(",", ":"))
                _cleanup_terrain_live()
                print("terrain_unchanged", terrain_ident.get("core", ""), flush=True)
            else:
                _cleanup_terrain_live()
            st = col.latest_state
            if not st:
                raise RuntimeError("snapshot produced no state")
            st["fish_groups"] = fish_groups
            # Drop the four noisy buckets from the persisted live state. The
            # page already ignores them; omitting them shrinks the JSON and
            # avoids parsing/transfer work on every snapshot. Seaplants are
            # decoration and are intentionally not part of the map payload.
            ignored_kinds = {"other", "unknown", "mesh", "scene", "seaplant"}
            if isinstance(st.get("entities"), list):
                st["entities"] = [
                    e for e in st["entities"]
                    if isinstance(e, dict) and e.get("category") not in ignored_kinds
                ]
            # Sanitize non-finite floats and drop malformed entities before
            # writing. One NaN in JSON makes browser JSON.parse fail and the
            # whole map becomes blank.
            st, _early_audit = field_audit.clean_state(st)
            same_static = bool(
                loaded_static and loaded_static.get("map_key") == terrain_ident
                and terrain_ok and not map_changed and not content_changed
                and not refresh_terrain
                and os.environ.get("PP_REFRESH_TERRAIN") != "1"
            )
            st = _merge_static_entities(st, loaded_static, same_static, terrain_ident)
            # The run loop may exit on duration before its write tick; persist
            # the captured state explicitly so the page can load it.
            with open(os.path.join(HERE, "state", "live-latest.json"),
                      "w", encoding="utf8") as f:
                json.dump(st, f, ensure_ascii=False, separators=(",", ":"),
                          allow_nan=False)
            # Rotate the live sampling history: it is diagnostic only, but
            # grows without bound (tens of MB) and makes each capture/file
            # scan heavier. Keep about the latest 1MB / 2000 lines.
            try:
                hist = os.path.join(HERE, "state", "live-timeline.jsonl")
                if os.path.exists(hist) and os.path.getsize(hist) > 2_500_000:
                    with open(hist, "rb") as f:
                        f.seek(-1_000_000, os.SEEK_END)
                        tail = f.read()
                    cut = tail.find(b"\n")
                    if cut >= 0:
                        tail = tail[cut + 1:]
                    tmp = hist + ".trim"
                    with open(tmp, "wb") as f:
                        f.write(tail)
                    os.replace(tmp, hist)
            except Exception as he:
                print("history_trim_failed", type(he).__name__, he, flush=True)
            return st
        finally:
            live_collector.connect = old_connect


def capture_codex(pid=None):
    """PSS snapshot that only refreshes the player's Codex state.

    This deliberately skips world discovery, entity extraction, terrain and
    the map state file. It is used by the Codex window's own single-capture
    control and is independent of the map's manual/auto captures.
    """
    from game_process import find_game_process, process_identity
    if pid is None:
        game_identity = find_game_process()
        pid = game_identity["pid"]
    else:
        game_identity = process_identity(pid)
        if not game_identity:
            raise RuntimeError("PetitPlanet.exe is not running")
    print("codex_capture", "pid=%s" % pid, "image=%s" % game_identity.get("image_path"),
          "created=%s" % game_identity.get("create_time"), flush=True)
    from snapshot import Snapshot as _Snapshot
    with _Snapshot(pid=pid, manual_once=True, identity=game_identity) as snap:
        import codex_collector
        stars = codex_collector.collect(snap, pid=pid, identity=game_identity, scan=True)
    return stars



if __name__ == "__main__":
    t0 = time.time()
    try:
        st = capture(pid=int(sys.argv[1]) if len(sys.argv) > 1 else None)
        print("captured", st.get("captured_at"), "entities", len(st.get("entities", [])),
              "player", (st.get("player") or {}).get("grid_xy"),
              "seconds", round(time.time() - t0, 2), flush=True)
    except Exception as e:
        print("capture_failed", type(e).__name__, e, flush=True)
        raise
