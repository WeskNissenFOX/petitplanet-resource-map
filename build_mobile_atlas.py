#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""Build compact WebP sprite atlases for the mobile map (/mobile).

Why this exists:
The desktop map loads 1744 hitmask PNGs (one per model angle) and thousands of
256x256 icons. Mobile browsers choke on the request count and decoded RAM.
This script packs them offline into a handful of 2048x2048 WebP sheets plus a
small JSON manifest. The mobile client downloads 5 images total instead of
~1800+, and /api/mobile/state only needs to send integer sprite indices.

Run with the bundled runtime (it already ships Pillow 13):
    runtime\python.exe build_mobile_atlas.py
or on any Python with Pillow installed (map-assets/ and icons/ in repo root):
    python build_mobile_atlas.py [--force]
"""
import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

APP = ROOT = Path(__file__).resolve().parent
HITMASK_DIR = APP / "map-assets" / "hitmasks"
ICONS_DIR = APP / "icons"
SITE_MAP_JSON = APP / "map-assets" / "site-map.json"
OUT_DIR = APP / "map-assets" / "mobile-atlas"
STAMP_PATH = OUT_DIR / ".source-stamp"

SHEET = 2048
MODEL_CELL = 66   # 62px image + 4px padding (31 cols per sheet)
MODEL_MAX = 62
ICON_CELL = 48    # 44px image + 4px padding (42 cols per sheet)
ICON_MAX = 44


def _load_pil():
    try:
        from PIL import Image  # noqa: F401
    except ImportError:
        sys.stderr.write(
            "缺少 Pillow。请使用项目内置运行时执行：\n"
            f'  "{APP / "runtime" / "python.exe"}" "{Path(__file__).resolve()}"\n'
        )
        raise SystemExit(2)
    from PIL import Image
    return Image


def _file_stamp(paths):
    parts = [str(Path(__file__).resolve().stat().st_mtime_ns)]
    for p in paths:
        try:
            st = os.stat(p)
            parts.append(f"{st.st_size}:{st.st_mtime_ns}")
        except OSError:
            parts.append("missing")
    return "|".join(parts)


def _load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _trim_and_fit(Image, src_path, max_side):
    im = Image.open(src_path).convert("RGBA")
    bbox = im.getbbox()
    if bbox:
        im = im.crop(bbox)
    if im.width <= 0 or im.height <= 0:
        return None
    im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return im


def _pack(items, load_image, cell_size, max_side, sheet_names, quality):
    """Pack (key, extra, image) tuples into WebP sheets. Returns (sheets, rects).

    rects[i] corresponds to items[i] and is [sheetIndex, x, y, w, h] of the
    exact pasted (non-padding) image rectangle.
    """
    Image = _load_pil()
    per_sheet = (SHEET // cell_size) * (SHEET // cell_size)
    cols = SHEET // cell_size
    rects = [None] * len(items)
    sheets = []
    for s_idx in range((len(items) + per_sheet - 1) // per_sheet):
        canvas = Image.new("RGBA", (SHEET, SHEET), (0, 0, 0, 0))
        chunk = items[s_idx * per_sheet:(s_idx + 1) * per_sheet]
        for local_i, item in enumerate(chunk):
            global_i = s_idx * per_sheet + local_i
            im = item["im"]
            col = local_i % cols
            row = local_i // cols
            x = col * cell_size + (cell_size - im.width) // 2
            y = row * cell_size + (cell_size - im.height) // 2
            canvas.paste(im, (x, y), im)
            rects[global_i] = [s_idx, x, y, im.width, im.height]
            item.pop("im", None)
        out_name = sheet_names[s_idx]
        out_path = OUT_DIR / out_name
        canvas.save(out_path, format="WEBP", quality=quality, method=4)
        sheets.append(out_name)
    return sheets, rects


def main():
    parser = argparse.ArgumentParser(description="Build mobile WebP sprite atlases")
    parser.add_argument("--force", action="store_true", help="force rebuild even if inputs unchanged")
    args = parser.parse_args()

    Image = _load_pil()
    t0 = time.time()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    hm_manifest_path = HITMASK_DIR / "manifest.json"
    icon_manifest_path = ICONS_DIR / "manifest.json"
    inputs = [hm_manifest_path, icon_manifest_path, SITE_MAP_JSON]
    stamp = _file_stamp(inputs)
    if not args.force and STAMP_PATH.exists():
        old_stamp = STAMP_PATH.read_text(encoding="utf-8").strip()
        manifest = _load_json(OUT_DIR / "manifest.json", {})
        sheets_exist = manifest and all((OUT_DIR / n).exists() for n in manifest.get("sheets", []))
        if old_stamp == stamp and sheets_exist and manifest.get("models") and manifest.get("icons"):
            print("Mobile atlas is up to date; use --force to rebuild.")
            return 0

    # Collect model angles (8 directions per model key).
    hm_manifest = _load_json(hm_manifest_path, {})
    model_items = []
    model_meta = []
    for key in sorted(hm_manifest.keys()):
        entry = hm_manifest[key] or {}
        angles_map = entry.get("angles") or {}
        angles_imgs = []
        for idx in range(8):
            fn = angles_map.get(str(idx))
            im = None
            if fn:
                p = HITMASK_DIR / fn
                if p.exists():
                    im = _trim_and_fit(Image, p, MODEL_MAX)
            angles_imgs.append(im)
        if not any(a is not None for a in angles_imgs):
            continue
        # Fallback missing angle to the first available one so client always has 8 rects.
        first_im = next(a for a in angles_imgs if a is not None)
        angles_imgs = [a if a is not None else first_im for a in angles_imgs]
        base_i = len(model_items)
        for a_im in angles_imgs:
            model_items.append({"im": a_im})
        model_meta.append((key, float(entry.get("height") or 1.0), base_i))

    m_sheet_names = [f"model-{i}.webp" for i in range((len(model_items) + 961 - 1) // 961)]
    m_sheets, m_rects = _pack(
        model_items, None, MODEL_CELL, MODEL_MAX, m_sheet_names, quality=86
    )
    models_out = []
    for key, h, base_i in model_meta:
        models_out.append([key, round(h, 4), [m_rects[base_i + k] for k in range(8)]])

    # Collect unique icon files referenced by config, stem or custom entries.
    im_manifest = _load_json(icon_manifest_path, {})
    icon_files = set()
    for mp in (im_manifest.get("by_config") or {}).values():
        if isinstance(mp, str) and mp:
            icon_files.add(mp)
    for mp in (im_manifest.get("by_stem") or {}).values():
        if isinstance(mp, str) and mp:
            icon_files.add(mp)
    for cv in (im_manifest.get("custom") or {}).values():
        if isinstance(cv, dict) and cv.get("file"):
            icon_files.add(cv["file"])
    # Custom icon files may live outside manifest's by_config; include any icon files
    # referenced by custom config overrides as well.
    icon_names = sorted(icon_files)
    icon_items = []
    kept_icon_names = []
    for fn in icon_names:
        p = ICONS_DIR / fn
        if not p.exists() or Path(fn).name != fn:
            continue
        im = _trim_and_fit(Image, p, ICON_MAX)
        if im is None:
            continue
        icon_items.append({"im": im})
        kept_icon_names.append(fn)

    i_sheet_names = [f"icon-{i}.webp" for i in range((len(icon_items) + 1764 - 1) // 1764)]
    i_sheets, i_rects = _pack(
        icon_items, None, ICON_CELL, ICON_MAX, i_sheet_names, quality=82
    )
    icons_out = [[fn, i_rects[i]] for i, fn in enumerate(kept_icon_names)]

    # Order sheets in manifest so sheet indices match indices written into rects.
    # Model sheets are 0..len(m_sheets)-1, icon sheets follow them.
    all_sheets = m_sheets + i_sheets
    shifted_icons_out = []
    for fn, r in icons_out:
        r2 = list(r)
        r2[0] += len(m_sheets)
        shifted_icons_out.append([fn, r2])

    payload = {
        "version": "",
        "sheetSize": SHEET,
        "sheets": all_sheets,
        "models": models_out,   # [key, height, [rect8]]
        "icons": shifted_icons_out,  # [filename, rect]
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    payload["version"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]

    manifest_path = OUT_DIR / "manifest.json"
    tmp = manifest_path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, manifest_path)
    STAMP_PATH.write_text(stamp, encoding="utf-8")

    total_bytes = sum((OUT_DIR / n).stat().st_size for n in all_sheets)
    decoded_mb = len(all_sheets) * SHEET * SHEET * 4 / (1024 * 1024)
    print(
        f"Mobile atlas built: {len(models_out)} models, {len(icons_out)} icons, "
        f"{len(all_sheets)} WebP sheets ({total_bytes / 1048576:.2f} MB), "
        f"manifest {manifest_path.stat().st_size / 1024:.0f} KB, "
        f"decoded RGBA ~{decoded_mb:.0f} MB, version={payload['version']}, "
        f"elapsed={time.time() - t0:.1f}s"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
