"""PSS-only fish shadow group resolver for the independent v1.0.3 test build.

Reads the PSS snapshot through runtime_reader.Reader and returns fish_groups
entries keyed to the fish-shadow entities already present in state.entities.

No bridge/injection is used.  Star mapping is currently the experimental
1 -> 1, 50 -> 2, 99 -> 3 rule, to be validated in-game.
"""
from __future__ import annotations
import struct

LAST_DEBUG = {}


def _scan(snap, klass, limit=3000):
    if hasattr(snap, "find_heap_class"):
        return snap.find_heap_class(klass, limit=limit)
    needle = struct.pack("<Q", klass)
    out = []
    for m in snap.regions():
        if not (0x70000000000 <= m["base"] < 0x80000000000):
            continue
        if m["state"] != 0x1000 or (m["protect"] & 0x100):
            continue
        if (m["protect"] & 0xFF) not in (2, 4, 8):
            continue
        for off in range(0, m["size"], 4 * 1024 * 1024):
            base = m["base"] + off
            size = min(4 * 1024 * 1024, m["size"] - off)
            try:
                data = snap.read(base, size)
            except Exception:
                continue
            pos = 0
            while True:
                i = data.find(needle, pos)
                if i < 0:
                    break
                p = base + i
                if (p & 7) == 0:
                    out.append(p)
                    pos = i + 8
                    if len(out) >= limit:
                        return out
                else:
                    pos = (i + 7) & ~7
    return out


def _star(scale):
    if scale is None:
        return None
    try:
        v = float(scale)
    except Exception:
        return None
    if abs(v - 1.0) < 0.01:
        return 1
    if abs(v - 50.0) < 1.0:
        return 2
    if abs(v - 99.0) < 1.0:
        return 3
    return None


def collect(snap, reader, entities, fast=None, meta=None):
    k_entity = reader.klass(35044)
    k_move = reader.klass(22648)
    k_fish = reader.klass(1466)
    if hasattr(snap, "scan_heap_classes"):
        scanned = snap.scan_heap_classes([k_entity, k_move, k_fish])
        entity_ptrs = scanned.get(int(k_entity), [])[:3000] if k_entity else []
        move_ptrs = scanned.get(int(k_move), [])[:128] if k_move else []
        fish_ptrs = scanned.get(int(k_fish), [])[:128] if k_fish else []
    else:
        entity_ptrs = _scan(snap, k_entity, 3000)
        move_ptrs = _scan(snap, k_move, 128)
        fish_ptrs = _scan(snap, k_fish, 128)

    # logical fish instances captured from the PSS snapshot
    entitydata = {}
    for p in entity_ptrs:
        try:
            cfg = snap.u32(p + 0x18c)
            if not (41000 <= cfg <= 41500):
                continue
            guid = snap.u64(p + 0x208)
            scale = struct.unpack("<d", snap.read(p + 0x1e8, 8))[0]
            color_id = snap.u32(p + 0x1d4)
            king = bool(snap.read(p + 0x1ad, 1)[0])
            entitydata[(cfg, str(guid))] = (scale, _star(scale), color_id, king, hex(p))
        except Exception:
            pass

    moves = []
    for p in move_ptrs:
        try:
            lf = snap.u64(p + 0x60)
            if lf:
                moves.append((lf, struct.unpack("<3f", snap.read(p + 0x90, 12))))
        except Exception:
            pass

    fish = []
    for lf in fish_ptrs:
        if not lf:
            continue
        try:
            pos = None
            for lfp, mp in moves:
                if lfp == lf:
                    pos = mp
                    break
            fast_obj = snap.u64(lf + 0x20)
            cfg = snap.u32(fast_obj + 0x20) if fast_obj else 0
            fid = snap.u64(lf + 0x30)
            serial = snap.u32(lf + 0x38)
            # Full entity table (fast.positions) contains the logical fish
            # entity even when it has no model path and is filtered from the
            # displayed entity list.  Identity: x30 == guid, config matches,
            # x38 == entity serial (fast.active[guid]).
            epos = None
            eident = False
            if fast:
                key = str(fid)
                ppos = (fast.get("positions") or {}).get(key)
                emeta = (meta or {}).get(key) or {}
                eser = (fast.get("active") or {}).get(key)
                if (ppos and any(abs(float(v)) > 0.01 for v in ppos)
                        and emeta.get("config_id") == cfg
                        and (eser is None or int(eser) == int(serial))):
                    epos = tuple(float(v) for v in ppos[:3])
                    eident = True
            # lcFishMove position is authoritative for moving fish.  Some fish
            # have it zeroed (e.g. freshly spawned/stationary); lcfish+0x80 is
            # the fish-object interaction component and its +0x40 Vector3 is
            # the preserved anchor/spawn position.  Use it only as a fallback.
            q80 = snap.u64(lf + 0x80)
            anchor = None
            if q80:
                try:
                    anchor = struct.unpack("<3f", snap.read(q80 + 0x40, 12))
                except Exception:
                    anchor = None
            if (pos is None) or (abs(pos[0]) < 0.01 and abs(pos[2]) < 0.01):
                if epos is not None:
                    pos = epos
                elif anchor and (abs(anchor[0]) > 0.01 or abs(anchor[2]) > 0.01):
                    pos = anchor
            fish.append({"lcfish": lf, "cfg": cfg, "fish_id": str(fid),
                         "serial": serial, "entity_pos": epos, "entity_ident": eident,
                         "pos": pos, "anchor": anchor, "scale": None, "star": None})
        except Exception:
            pass
    for f in fish:
        ed = entitydata.get((f["cfg"], f["fish_id"]))
        if ed:
            f["scale"], f["star"], f["color_id"], f["is_fish_king"], f["edata"] = ed
        if f["pos"] is None:
            f["pos"] = (0.0, 0.0, 0.0)

    # group fish-shadow entities
    groups = {}
    for e in entities or []:
        a = str(e.get("asset_path") or "")
        al = a.lower()
        if "3_fish" not in al or "shadow" not in al:
            continue
        g = e.get("grid_xy") or []
        if len(g) < 2:
            continue
        key = (e.get("config_id"), round(float(g[0]), 2), round(float(g[1]), 2))
        grp = groups.get(key)
        if grp is None:
            grp = {"shadow_config": e.get("config_id"), "shadow_grid": [g[0], g[1]],
                   "shadow_world": e.get("world_xyz"),
                   "shadow_guids": [], "shadow_count": 0}
            groups[key] = grp
        grp["shadow_guids"].append(str(e.get("guid")))
        grp["shadow_count"] += 1

    # One-to-one assignment: a logical fish may drive only one shadow group.
    # Greedy nearest pairs avoids a close school stealing the same lcfish twice.
    glist = list(groups.values())
    pairs = []
    for gi, grp in enumerate(glist):
        w = grp.get("shadow_world") or [0, 0, 0]
        for fi, f in enumerate(fish):
            if not f["cfg"]:
                continue
            p = f["pos"]
            d = ((p[0]-w[0])**2 + (p[1]-w[1])**2 + (p[2]-w[2])**2) ** 0.5
            if d <= 4.0:
                pairs.append((d, gi, fi))
    pairs.sort(key=lambda x: x[0])
    used_g = set()
    used_f = set()
    assign = {}
    for d, gi, fi in pairs:
        if gi in used_g or fi in used_f:
            continue
        used_g.add(gi)
        used_f.add(fi)
        assign[gi] = (d, fish[fi], "move")

    out = []
    for gi, grp in enumerate(glist):
        item = dict(grp)
        hit = assign.get(gi)
        if hit:
            d, best, how = hit
            item.update({
                "fish_config": best["cfg"],
                "logical_fish_id": best["fish_id"],
                "size_scale": best.get("scale"),
                "star": best.get("star"),
                "color_id": best.get("color_id", 0),
                "rainbow": bool(best.get("color_id", 0)),
                "is_fish_king": bool(best.get("is_fish_king", False)),
                "lcfish_addr": hex(best["lcfish"]),
                "match_distance": round(d, 4),
                "matched_by": how,
                "matched": True,
            })
        else:
            item.update({"fish_config": None, "logical_fish_id": None,
                         "size_scale": None, "star": None, "color_id": 0,
                         "rainbow": False, "is_fish_king": False, "matched": False})
        out.append(item)
    return out
