"""Build one sanitized snapshot release (PSS capture retained, no bridge)."""
import hashlib, json, os, re, shutil, sys, zipfile
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'dist' / '星布谷地资源地图-v1.1.1-完整包'
ZIP = ROOT / 'dist' / 'PetitPlanet-Resource-Map-v1.1.1-windows-x64.zip'
if OUT.exists(): shutil.rmtree(OUT)
if ZIP.exists(): ZIP.unlink()
(OUT / 'state').mkdir(parents=True)

def package_doc(text):
    """Remove download-link sections from docs that live inside the ZIP.

    The Release page already provides the download links; a user who has the
    ZIP open does not need a second copy pointing back at the download page.
    The repository README keeps its links for visitors on GitHub.
    """
    text = re.sub(r'(?ms)^##\s*下载[^\n]*\n.*?(?=^##\s|\Z)', '', text)
    return re.sub(r'\n{3,}', '\n\n', text)


# --- runtime code (snapshot path; no bridge/live_snapshot) ---
CODE = [
    'snapshot_server.py', 'snapshot_view.html', 'snapshot_collect.py', 'snapshot.py', 'game_process.py', 'capture_worker.py',
    'capture_diagnostics.py',
    'fish_shadow_info.py',
    'live_collector.py', 'runtime_reader.py', 'decode_metadata.py', 'entity_extract.py',
    'codex_collector.py', 'world_ops.py', 'build_terrain_height.py',
    'field_audit.py', 'game_profile.py',
]
for name in CODE:
    shutil.copy2(ROOT / name, OUT / name)

# --- map assets (exclude the non-runtime reference dump) ---
shutil.copytree(ROOT / 'map-assets', OUT / 'map-assets',
                ignore=shutil.ignore_patterns('models-3d-reference.json'))

# --- state: DO NOT ship the author's planet ---
# Terrain, live entities and terrain identity are per-account/per-planet.
# Every user has a different planet, so the first capture must discover and
# rebuild it locally. Only generic game data and an empty codex are shipped.
if (ROOT / 'state' / 'quality_by_name.json').exists():
    shutil.copy2(ROOT / 'state' / 'quality_by_name.json', OUT / 'state' / 'quality_by_name.json')
if (ROOT / 'state' / 'quality_by_config.json').exists():
    shutil.copy2(ROOT / 'state' / 'quality_by_config.json', OUT / 'state' / 'quality_by_config.json')
if (ROOT / 'state' / 'codex_catalog.json').exists():
    shutil.copy2(ROOT / 'state' / 'codex_catalog.json', OUT / 'state' / 'codex_catalog.json')
if (ROOT / 'state' / 'recipe_catalog.json').exists():
    shutil.copy2(ROOT / 'state' / 'recipe_catalog.json', OUT / 'state' / 'recipe_catalog.json')
# Ship only the generic name tables. Never ship terrain.json or star_map.json:
# those are per-account/per-planet caches, and overwriting them on an upgrade
# makes the existing terrain disappear and can leave the codex/reward progress
# blank. The service creates an empty star map when missing; the first capture
# rebuilds terrain.json and merges the name tables from terrain_names.json.
if (ROOT / 'state' / 'terrain_names.json').exists():
    shutil.copy2(ROOT / 'state' / 'terrain_names.json', OUT / 'state' / 'terrain_names.json')

# --- portable Python runtime (Windows x64) ---
RUNTIME = OUT / 'runtime'
RUNTIME.mkdir()
SRC_PY = Path(os.environ.get('PP_BUILD_PYTHON') or sys.base_prefix)
for f in ('python.exe', 'python3.dll', 'python314.dll', 'vcruntime140.dll',
          'vcruntime140_1.dll', 'LICENSE.txt'):
    src = SRC_PY / f
    if src.exists():
        shutil.copy2(src, RUNTIME / f)
if (SRC_PY / 'DLLs').exists():
    # Do not ship Python self-test modules, Tk/Tcl GUI support (the tool has no
    # Tk UI), or sqlite (unused by the snapshot runtime). These are large or
    # reference-only components and are not part of any tool feature.
    shutil.copytree(
        SRC_PY / 'DLLs', RUNTIME / 'DLLs',
        ignore=shutil.ignore_patterns(
            '_test*.pyd', '_ctypes_test.pyd', '_tkinter.pyd',
            'tcl*.dll', 'tcl*.cat', 'tcl*.ico', 'tk*.dll', 'tk*.ico',
            '_sqlite3.pyd', 'sqlite3.dll'))
lib_ignore = shutil.ignore_patterns('site-packages', 'test', 'ensurepip', 'idlelib',
                                     'tkinter', 'turtledemo', 'venv', 'pydoc_data', '__pycache__')
if (SRC_PY / 'Lib').exists():
    shutil.copytree(SRC_PY / 'Lib', RUNTIME / 'Lib', ignore=lib_ignore)
sp_src = SRC_PY / 'Lib' / 'site-packages'
sp_dst = RUNTIME / 'Lib' / 'site-packages'
sp_dst.mkdir(parents=True, exist_ok=True)
for name in ('numpy', 'numpy.libs', 'PIL', 'typing_extensions.py'):
    src = sp_src / name
    if src.is_dir():
        shutil.copytree(src, sp_dst / name, ignore=shutil.ignore_patterns('__pycache__'))
    elif src.exists():
        shutil.copy2(src, sp_dst / name)
for pattern in ('numpy-*.dist-info', 'pillow-*.dist-info'):
    for src in sp_src.glob(pattern):
        shutil.copytree(src, sp_dst / src.name, ignore=shutil.ignore_patterns('__pycache__'))

# --- docs / launcher ---
if (ROOT / 'docs' / 'screenshots').exists():
    shutil.copytree(ROOT / 'docs' / 'screenshots', OUT / 'docs' / 'screenshots')
shutil.copy2(ROOT / 'LICENSE', OUT / 'LICENSE')
shutil.copy2(ROOT / 'THIRD_PARTY_NOTICES.md', OUT / 'THIRD_PARTY_NOTICES.md')
readme = ROOT / 'README_full_v1.1.1.md'
OUT.joinpath('README.md').write_text(package_doc(readme.read_text(encoding='utf8')), encoding='utf8')
if (ROOT / 'RELEASE_NOTES.md').exists():
    OUT.joinpath('RELEASE_NOTES.md').write_text(package_doc((ROOT / 'RELEASE_NOTES.md').read_text(encoding='utf8')), encoding='utf8')
launcher_dir = ROOT / 'launcher' / 'bin' / 'Release' / 'net48'
launcher_exe = launcher_dir / 'ResourceMapLauncher.exe'
if launcher_exe.exists():
    # The WPF entry executable must have an ASCII filename. On some Windows 11
    # machines a non-ASCII output exe name makes the launcher fail before the
    # main window is created; keep the Chinese filename only as a legacy alias
    # so the 1.0.5 auto-updater can still find and extract it.
    shutil.copy2(launcher_exe, OUT / 'PetitPlanetMap.exe')
    shutil.copy2(launcher_exe, OUT / '星布谷地资源地图.exe')
    for dll in launcher_dir.glob('Microsoft.Web.WebView2.*.dll'):
        shutil.copy2(dll, OUT / dll.name)
    if (launcher_dir / 'WebView2Loader.dll').exists():
        shutil.copy2(launcher_dir / 'WebView2Loader.dll', OUT / 'WebView2Loader.dll')
    wv2_native = launcher_dir / 'runtimes' / 'win-x64' / 'native' / 'WebView2Loader.dll'
    if wv2_native.exists():
        dst_native = OUT / 'runtimes' / 'win-x64' / 'native'
        dst_native.mkdir(parents=True, exist_ok=True)
        shutil.copy2(wv2_native, dst_native / 'WebView2Loader.dll')
else:
    print('warning: launcher not built; run dotnet build launcher/ResourceMapLauncher.csproj -c Release')


# --- zip ---
with zipfile.ZipFile(ZIP, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
    for base, dirs, files in os.walk(OUT):
        for f in files:
            fp = Path(base) / f
            z.write(fp, fp.relative_to(OUT))
print('output', OUT)
print('zip', ZIP, round(ZIP.stat().st_size / 1048576, 1), 'MB')

# Refuse to publish a package that a normal user cannot start from. GitHub
# downloads occasionally arrived with a missing script or runtime; the launcher
# also shows a clear missing-file prompt, but a bad ZIP should never be built.
PACKAGE_REQUIRED = list(CODE) + [
    'runtime/python.exe', 'runtime/Lib/site-packages/PIL/__init__.py',
    'map-assets/models-3d.json',
    'state/terrain_names.json',
    'PetitPlanetMap.exe', '星布谷地资源地图.exe',
]
with zipfile.ZipFile(ZIP) as z:
    names = {n.replace('\\', '/') for n in z.namelist()}
    missing = [n for n in PACKAGE_REQUIRED if n not in names]
    if missing:
        raise SystemExit('packaging incomplete; missing: ' + ', '.join(missing))
    icon_files = [n for n in names if n.startswith('icons/') or '/icons/' in n]
    if icon_files:
        raise SystemExit('full package must not contain game icons: ' + ', '.join(icon_files[:5]))
    forbidden = [n for n in ('state/terrain.json', 'state/star_map.json') if n in names]
    if forbidden:
        raise SystemExit('packaging must not contain per-account state: ' + ', '.join(forbidden))
print('package check ok', len(PACKAGE_REQUIRED), 'required entries')
print('models', len(json.load(open(OUT / 'map-assets' / 'models-3d.json', encoding='utf8'))))
sha256 = hashlib.sha256(ZIP.read_bytes()).hexdigest()
(ROOT / 'dist' / 'SHA256-v1.1.1.txt').write_text(
    f"{sha256}  {ZIP.name}\n", encoding='utf8')
print('sha256', sha256)
