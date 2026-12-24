"""Local map UI with external PSS snapshot capture (no injection)."""
import json
import stat
import hashlib
import os
import ctypes
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import glob
import field_audit
import capture_diagnostics as diag

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state")
LIVE = os.path.join(STATE, "live-latest.json")
TERRAIN = os.path.join(STATE, "terrain.json")
TERRAIN_IDENTITY = os.path.join(STATE, "terrain_identity.json")
STARS = os.path.join(STATE, "star_map.json")
THEME = os.path.join(STATE, "theme.json")
QUALITY = os.path.join(STATE, "quality_by_name.json")
QUALITY_CONFIG = os.path.join(STATE, "quality_by_config.json")
PAGE = os.path.join(HERE, "snapshot_view.html")
MOBILE_PAGE = os.path.join(HERE, "mobile_view.html")
CONFIG = os.path.join(STATE, "config.json")

_busy = False
_stopping = False
_lock = threading.Lock()
_last_ok = 0.0
_last_error = ""
_last_error_kind = ""
_last_error_category = ""
_last_error_code = None
_codex_busy = False
_auto_lock = threading.Lock()
_auto_on = False
_auto_interval = 10.0
_auto_stop = None
_auto_thread = None
_auto_failures = 0
_capture_requests = 0
_capture_requests_by_trigger = {}
_auto_captures = 0
_capture_proc = None
_capture_proc_lock = threading.Lock()


class _JobBasicLimitInfo(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class _JobIoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class _JobExtendedLimitInfo(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JobBasicLimitInfo),
        ("IoInfo", _JobIoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def _create_capture_job():
    """Kill-on-job-close job for one-shot capture workers.

    This is the final safety net for a hard-killed server: when its job handle
    closes, Windows terminates any capture worker still alive in the job.
    """
    if os.name != "nt":
        return None, None
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = ctypes.c_void_p
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        k32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                                ctypes.c_void_p, ctypes.c_uint32]
        k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None, None
        info = _JobExtendedLimitInfo()
        info.BasicLimitInformation.LimitFlags = 0x00002000  # KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            return None, None
        return job, k32
    except Exception:
        return None, None


_CAPTURE_JOB, _CAPTURE_JOB_K32 = _create_capture_job()


def _assign_capture_job(proc):
    if proc is None or not _CAPTURE_JOB or _CAPTURE_JOB_K32 is None:
        return False
    try:
        return bool(_CAPTURE_JOB_K32.AssignProcessToJobObject(
            ctypes.c_void_p(_CAPTURE_JOB), ctypes.c_void_p(int(proc._handle))))
    except Exception:
        return False


def clear_all_caches():
    """Called on every Stop Service. Keep the shipped name/quality tables and
    structural diagnostics (schema-audit.json, schema-types.json,
    capture-analysis.json), remove account/map capture caches, and restore
    terrain.json to its names-only baseline."""
    global _last_ok, _last_error, _last_error_kind, _last_error_category, _last_error_code
    terrain_base = {}
    try:
        with open(TERRAIN, encoding="utf-8-sig") as f:
            old = json.load(f)
        if isinstance(old, dict):
            terrain_base = {k: old[k] for k in
                            ("names", "names_by_config",
                             "official_names_by_config",
                             "official_names_by_stem") if k in old}
    except Exception:
        pass

    for name in ("live-latest.json", "live-timeline.jsonl",
                 "discovery.json", "pointers.json", "entity-pointers.json",
                 "codex_objects.json", "terrain_identity.json", "terrain_hash.json", "static_entities.json",
                 "config.json", "terrain_bg.png"):
        try:
            os.remove(os.path.join(STATE, name))
        except OSError:
            pass
    for name in ("terrain-live", "terrain_live"):
        try:
            shutil.rmtree(os.path.join(STATE, name))
        except OSError:
            pass

    try:
        os.makedirs(STATE, exist_ok=True)
        with open(TERRAIN, "w", encoding="utf8") as f:
            json.dump(terrain_base, f, ensure_ascii=False)
        # Long-term Codex progress is intentionally preserved across
        # Stop Service and app exit. Use the explicit Codex cache-clear action
        # to remove star_map.json.
        if not os.path.exists(STARS):
            with open(STARS, "w", encoding="utf8") as f:
                json.dump({}, f)
    except Exception:
        pass
    _last_ok = 0.0
    _last_error = ""
    _last_error_kind = ""
    _last_error_category = ""
    _last_error_code = None


def read_theme():
    try:
        with open(THEME, encoding="utf-8-sig") as f:
            theme = str(json.load(f).get("theme") or "")
        return theme if theme in ("light", "dark") else None
    except Exception:
        return None


def write_theme(theme):
    theme = "dark" if theme == "dark" else "light" if theme == "light" else None
    if theme is None:
        return False
    tmp = THEME + ".tmp"
    with open(tmp, "w", encoding="utf8") as f:
        json.dump({"theme": theme}, f, separators=(",", ":"))
    os.replace(tmp, THEME)
    return True


def get_player_uid():
    try:
        uid = int(os.environ.get("PP_PLAYER_UID") or 0)
        if uid > 0:
            return uid
    except ValueError:
        pass
    try:
        with open(CONFIG, encoding="utf-8-sig") as f:
            return int(json.load(f).get("player_uid") or 0)
    except Exception:
        return 0


class WorkerCaptureError(RuntimeError):
    """Structured failure from one short-lived capture worker."""

    def __init__(self, message, *, mode, code=None, category="other", legacy_kind="other",
                 phase=None, worker_traceback="", stdout="", stderr="", returncode=None,
                 timeout=False, worker_resources=None):
        super().__init__(message)
        self.mode = mode
        self.code = code
        self.category = category
        self.legacy_kind = legacy_kind
        self.phase = phase
        self.worker_traceback = worker_traceback
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode
        self.timeout = timeout
        self.worker_resources = worker_resources or {}

    def worker_info(self):
        return {
            "mode": self.mode,
            "code": self.code,
            "category": self.category,
            "phase": self.phase,
            "traceback": self.worker_traceback,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "returncode": self.returncode,
            "timeout": self.timeout,
            "resources": self.worker_resources,
        }


def _tail_text(value, limit=8192):
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    text = str(value or "")
    return text[-limit:] if len(text) > limit else text


def _memory_context(include_processes=False):
    try:
        return diag.memory_snapshot(include_game=True, include_processes=include_processes)
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def _error_info(exc):
    if isinstance(exc, WorkerCaptureError):
        return {"code": exc.code, "category": exc.category or "other",
                "legacy_kind": exc.legacy_kind or "other"}
    return diag.classify_error(exc, fallback_code=getattr(exc, "code", None))


def _cleanup_stale_state_files():
    """Remove temp/partial files left by an interrupted capture or service."""
    try:
        for pattern in (".capture-*", "*.tmp", "*.trim"):
            for path in glob.glob(os.path.join(STATE, pattern)):
                try:
                    if os.path.isfile(path):
                        os.remove(path)
                except OSError:
                    pass
    except Exception:
        pass


def _kill_active_capture_worker():
    with _capture_proc_lock:
        proc = _capture_proc
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.kill()
    except Exception:
        pass


def _worker_environment():
    # NumPy can start a BLAS thread pool at import, even for integer scans.
    # Limit it before each one-shot worker starts, without changing the server.
    env = os.environ.copy()
    for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        env[key] = "1"
    return env


def _run_capture_worker(mode, refresh_terrain=False, timeout=900, trigger="manual"):
    """Run one PSS capture in a short-lived child process.

    PSS VA-clone snapshots consume commit equal to the cloned target. Windows
    and some PSS builds have been observed to retain that commit after
    PssFreeSnapshot; a long-running server then reaches 1450/1455 after a
    handful of captures. Exiting the child is the only cleanup the OS
    guarantees, so the HTTP server deliberately owns no VA-clone snapshot.
    """
    global _capture_proc
    fd, output = tempfile.mkstemp(prefix=f".capture-{mode}-", suffix=".json", dir=STATE)
    os.close(fd)
    args = [sys.executable, "-X", "utf8", os.path.join(HERE, "capture_worker.py"),
            mode, "--output", output]
    if refresh_terrain:
        args.append("--refresh-terrain")
    started = time.monotonic()
    started_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    before = _memory_context()
    event = {
        "event": "capture_worker", "mode": mode, "trigger": trigger,
        "refresh_terrain": bool(refresh_terrain), "started": started_iso,
        "before": before,
    }
    failure = None
    data = None
    stdout = stderr = ""
    proc = None
    try:
        try:
            proc = subprocess.Popen(
                args, cwd=HERE, env=_worker_environment(),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            event["job_assigned"] = _assign_capture_job(proc)
            with _capture_proc_lock:
                _capture_proc = proc
            try:
                out, errout = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    out, errout = proc.communicate(timeout=10)
                except Exception:
                    out, errout = "", ""
                stdout = _tail_text(out or "")
                stderr = _tail_text(errout or "")
                info = diag.classify_error(exc)
                failure = WorkerCaptureError(
                    f"capture worker timed out after {timeout}s", mode=mode,
                    code=info.get("code"), category="timeout", legacy_kind="other",
                    stdout=stdout, stderr=stderr, timeout=True)
                raise failure
            stdout = _tail_text(out or "")
            stderr = _tail_text(errout or "")
            returncode = proc.returncode
            try:
                with open(output, encoding="utf8") as f:
                    data = json.load(f)
            except Exception:
                pass
            if isinstance(data, dict) and data.get("__worker_error__"):
                info = diag.classify_error(
                    RuntimeError(str(data.get("__worker_error__"))),
                    fallback_code=data.get("__worker_code__"))
                # The worker still had the original exception (including
                # winerror/errno and filename). Do not overrule it with text.
                category = data.get("__worker_category__") or info["category"]
                failure = WorkerCaptureError(
                    f"{data.get('__worker_error__')}", mode=mode,
                    code=info["code"], category=category,
                    legacy_kind=diag.legacy_kind(category),
                    phase=data.get("__worker_phase__"),
                    worker_traceback=str(data.get("__worker_traceback__") or ""),
                    stdout=stdout, stderr=stderr, returncode=returncode,
                    worker_resources=data.get("__worker_resources__") or {})
                raise failure
            if returncode != 0 or data is None:
                tail = (stderr + "\n" + stdout).strip()
                # A full disk can prevent even the worker error JSON from
                # being written. Classify only the final exception line.
                info = diag.classify_error(RuntimeError(tail.splitlines()[-1] if tail else ""))
                failure = WorkerCaptureError(
                    "capture worker failed: " + (tail[-2000:] or f"exit {returncode}"),
                    mode=mode, code=info["code"], category=info["category"],
                    legacy_kind=info["legacy_kind"], stdout=stdout, stderr=stderr, returncode=returncode)
                raise failure
            event["ok"] = True
            # Surface the PSS clone reaper line in launcher.log as well as the
            # detailed capture-resources.jsonl event (success stdout is normally
            # not echoed to the long-running server).
            for line in stdout.splitlines():
                if line.startswith("[pss]"):
                    print(line, flush=True)
            return data
        except Exception as exc:
            if failure is None:
                if isinstance(exc, WorkerCaptureError):
                    failure = exc
                else:
                    info = diag.classify_error(exc)
                    failure = WorkerCaptureError(
                        f"{type(exc).__name__}: {exc}", mode=mode,
                        code=info.get("code"), category=info.get("category", "other"),
                        legacy_kind=info.get("legacy_kind", "other"),
                        stdout=stdout, stderr=stderr)
            raise failure
    finally:
        with _capture_proc_lock:
            if _capture_proc is proc:
                _capture_proc = None
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.kill()
            except Exception:
                pass
            try:
                proc.stdout.close()
                proc.stderr.close()
            except Exception:
                pass
        event["duration_ms"] = int((time.monotonic() - started) * 1000)
        event["after"] = _memory_context()
        if failure is None:
            event.update(ok=bool(event.get("ok")), stdout=stdout, stderr=stderr)
        else:
            event.update(
                ok=False, code=failure.code, category=failure.category,
                error_kind=failure.legacy_kind, error=str(failure),
                worker=failure.worker_info(), stdout=stdout, stderr=stderr)
            _record_capture_failure(
                "worker:" + mode, str(failure), failure.legacy_kind,
                code=failure.code, category=failure.category,
                extra={"mode": mode, "trigger": trigger, "worker": failure.worker_info(),
                       "before": before, "after": event.get("after")})
        diag.append_jsonl(os.path.join(STATE, "capture-resources.jsonl"), event)
        try:
            os.remove(output)
        except OSError:
            pass


def codex_capture_now():
    """Refresh only the player's Codex data from a PSS snapshot.

    The map, entities, terrain, auto-capture timer and live-latest state are
    intentionally untouched.
    """
    global _codex_busy
    with _lock:
        if _stopping:
            return {"ok": False, "error": "service_stopping"}
        if _busy or _codex_busy:
            return {"ok": False, "error": "capture_in_progress"}
        _codex_busy = True
    try:
        print("[codex] begin", flush=True)
        stars = _run_capture_worker("codex", trigger="manual")
        print(f"[codex] ok configs={len(stars)}", flush=True)
        return {"ok": True, "configs": len(stars), "unlocked": sum(1 for v in stars.values() if v > 0)}
    except Exception as exc:
        info = _error_info(exc)
        if not isinstance(exc, WorkerCaptureError):
            _record_capture_failure("codex", f"{type(exc).__name__}: {exc}",
                                    info.get("legacy_kind", "other"), info.get("code"),
                                    info.get("category"))
        print(f"[codex] failed error={type(exc).__name__}: {exc}", flush=True)
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                "error_kind": info.get("legacy_kind", "other"),
                "error_code": info.get("code"), "error_category": info.get("category")}
    finally:
        _codex_busy = False


def _codex_view_version(owner):
    """Match the exact owner and view bytes shown by the launcher."""
    with open(owner, "rb") as f:
        version = hashlib.sha256(f.read())
    version.update(b"\0")
    with open(STARS, "rb") as f:
        version.update(f.read())
    return version.hexdigest()


def _codex_cache_paths(owner):
    from codex_collector import read_star_map

    with open(owner, encoding="utf-8-sig") as f:
        record = json.load(f)
    uid = record.get("uid") if isinstance(record, dict) else None
    if type(uid) is not int or uid <= 0 or get_player_uid() not in (0, uid):
        return None
    history = os.path.join(STATE, f"star_map_{uid}.json")
    if read_star_map(history) != read_star_map(STARS):
        return None
    return [os.path.join(STATE, "codex_objects.json"), owner, history]


def _clear_codex_files(paths):
    # Windows can rename read-only files but refuses to delete them. Reject
    # the whole request before moving even one file in that case.
    existing = []
    for path in [*paths, STARS]:
        try:
            metadata = os.lstat(path)
        except FileNotFoundError:
            continue
        if (not stat.S_ISREG(metadata.st_mode) or not os.access(path, os.W_OK) or
                (os.name == "nt" and metadata.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)):
            raise OSError("invalid or read-only cache file")
        if path != STARS:
            existing.append(path)
    # Check write access before touching existing data. Keep originals on
    # the same volume until publication succeeds, and never delete a backup
    # that failed to move back.
    staging = tempfile.mkdtemp(prefix=".codex-clear-", dir=STATE)
    fresh = os.path.join(staging, "empty.json")
    parked = []
    cleanup_pending = False
    try:
        with open(fresh, "x", encoding="utf8") as f:
            f.write("{}")
        for original in existing:
            backup = os.path.join(staging, os.path.basename(original))
            os.rename(original, backup)
            parked.append((original, backup))
        os.replace(fresh, STARS)
    except OSError:
        for original, backup in reversed(parked):
            try:
                if not os.path.lexists(original):
                    os.rename(backup, original)
            except OSError:
                pass
        raise
    else:
        # The empty view is committed. A locked backup must not signal a
        # failed clear or prevent removal of the other staged files.
        for _, backup in parked:
            try:
                os.remove(backup)
            except FileNotFoundError:
                pass
            except OSError:
                cleanup_pending = True
    finally:
        try:
            os.remove(fresh)
        except OSError:
            pass
        try:
            os.rmdir(staging)  # only if empty
        except OSError:
            pass
    return cleanup_pending


def clear_codex_cache(expected_version=None):
    """Clear only the displayed account, after verifying its ownership."""
    with _lock:
        if _stopping:
            return {"ok": False, "error": "service_stopping"}
        if _busy or _codex_busy:
            return {"ok": False, "error": "capture_in_progress"}
        owner = os.path.join(STATE, "star_map_owner.json")
        try:
            try:
                if expected_version is not None and expected_version != _codex_view_version(owner):
                    return {"ok": False, "error": "codex_view_changed"}
                paths = _codex_cache_paths(owner)
            except (FileNotFoundError, ValueError):
                paths = None
            if paths is None:
                return {"ok": False, "error": "codex_owner_unknown"}
            cleanup_pending = _clear_codex_files(paths)
        except OSError:
            return {"ok": False, "error": "cache_clear_failed"}
    return {"ok": True, "cleared": True, "kind": "codex", "cleanup_pending": cleanup_pending}


def status():
    return {"ok": True, "monitoring": os.path.exists(LIVE),
            "capturing": _busy, "last_capture": _last_ok or None,
            "last_error": _last_error or None,
            "last_error_kind": _last_error_kind or None,
            "last_error_category": _last_error_category or None,
            "last_error_code": _last_error_code,
            "uid_configured": bool(get_player_uid()),
            "auto_on": bool(_auto_on), "auto_interval": float(_auto_interval),
            "capture_requests": int(_capture_requests),
            "capture_requests_by_trigger": dict(_capture_requests_by_trigger),
            "auto_captures": int(_auto_captures)}


def auto_status():
    return {"ok": True, "on": bool(_auto_on), "interval": float(_auto_interval),
            "capturing": bool(_busy), "last_capture": _last_ok or None,
            "last_error": _last_error or None,
            "last_error_kind": _last_error_kind or None,
            "last_error_category": _last_error_category or None,
            "last_error_code": _last_error_code}


def _game_started_recently(seconds=30.0):
    """True while a freshly started game is still loading.

    If the launcher was started before the game, the auto loop can see the
    game process before its world/network is ready. Taking a PSS snapshot in
    that window can coincide with the client's initial state sync. Wait for a
    short grace period after the process creation time; when the game was
    already running before the service started this is false immediately.
    """
    try:
        from game_process import find_game_process
        ident = find_game_process()
        created = int(ident.get("create_time") or 0)
        if not created:
            return False
        now = int(time.time() * 10_000_000) + 11644473600 * 10_000_000
        return (now - created) < seconds * 10_000_000
    except Exception:
        return False


_auto_grace_logged_pid = None


def _auto_loop(stop):
    global _auto_failures, _auto_captures
    while not stop.is_set() and _auto_on:
        if _stopping:
            break
        delay = max(1.0, float(_auto_interval or 10.0))
        try:
            # Do not snapshot a game that is still loading right after launch.
            if _game_started_recently(30.0):
                global _auto_grace_logged_pid
                try:
                    from game_process import find_game_process
                    _gpid = find_game_process().get("pid")
                except Exception:
                    _gpid = None
                if _gpid != _auto_grace_logged_pid:
                    _auto_grace_logged_pid = _gpid
                    print("[auto] game startup grace; waiting before first capture", flush=True)
                if stop.wait(1.0):
                    break
                continue
            _auto_captures += 1
            result = capture_now(refresh_terrain=False, trigger="auto")
            if result.get("ok"):
                _auto_failures = 0
            else:
                _auto_failures = min(4, _auto_failures + 1)
                # Repeated PSS failures (especially 1450/1455) must back off
                # instead of creating a new snapshot every interval and
                # worsening memory pressure.
                delay = min(300.0, delay * (2 ** _auto_failures))
                print(f"[auto] backoff failures={_auto_failures} delay={delay:g}s", flush=True)
                # Keep pausing on 1450/1455 and failed PSS creation, even
                # when the specific diagnosis is not a commit limit.
                if (result.get("error_kind") == "commit_limit" or
                        result.get("error_category") == "system_resources" or
                        "PssCaptureSnapshot" in result.get("error", "")):
                    print("[auto] snapshot or resource failure; pausing auto capture", flush=True)
                    set_auto(False)
                    break
        except Exception as exc:
            _auto_failures = min(4, _auto_failures + 1)
            delay = min(300.0, delay * (2 ** _auto_failures))
            print("[auto] capture error", type(exc).__name__, exc, flush=True)
        if stop.wait(delay):
            break


def set_auto(on, interval=None, immediate=True):
    """Toggle server-owned intermittent PSS capture.

    The browser and the launcher hotkey are both clients of this state, so the
    hotkey still works when the map page is not open and the page can reflect a
    hotkey toggle via polling.
    """
    global _auto_on, _auto_interval, _auto_stop, _auto_thread, _auto_failures
    with _auto_lock:
        if interval is not None:
            try:
                _auto_interval = max(5.0, min(3600.0, float(interval)))
            except Exception:
                pass
        if _auto_stop is not None:
            _auto_stop.set()
        _auto_stop = None
        _auto_thread = None
        _auto_on = bool(on)
        _auto_failures = 0
        if not _auto_on:
            return auto_status()
        stop = threading.Event()
        _auto_stop = stop
        t = threading.Thread(target=_auto_loop, args=(stop,), daemon=True)
        _auto_thread = t
        t.start()
        return auto_status()


def _capture_failure_context():
    """Best-effort system/process counters for 1450/1455 diagnosis."""
    out = _memory_context(include_processes=True)
    # Keep the old top-level keys for compatibility with older diagnostics.
    system = out.get("system") or {}
    for key in ("physical_total", "physical_avail", "commit_limit", "commit_avail",
                "memory_load_percent"):
        if key in system:
            out[key] = system[key]
    return out


def _record_capture_failure(stage, error, kind, code=None, category=None, extra=None):
    try:
        rec = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "stage": stage,
            "error_kind": kind,
            "error_category": category,
            "error_code": code,
            "error": error,
        }
        rec.update(_capture_failure_context())
        if extra:
            rec.update(extra)
        diag.append_jsonl(os.path.join(STATE, "capture-failures.jsonl"), rec)
    except Exception:
        pass


def capture_now(refresh_terrain=False, trigger="manual"):
    global _busy, _last_ok, _last_error, _last_error_kind
    global _last_error_category, _last_error_code
    with _lock:
        if _stopping:
            return {"ok": False, "error": "service_stopping"}
        if _busy or _codex_busy:
            return {"ok": False, "error": "capture_in_progress"}
        _busy = True
    started = time.monotonic()
    try:
        stage = 'capture'
        print(f"[capture] begin refresh_terrain={bool(refresh_terrain)}", flush=True)
        # Each PSS snapshot lives in a one-shot capture_worker.py child.
        st = _run_capture_worker("map", refresh_terrain=refresh_terrain, trigger=trigger)
        # Runs after the PSS snapshot is released. Each capture validates every
        # entity; the first capture (or a changed global-metadata.dat) also
        # performs a full metadata/type audit and writes state/schema-audit.json.
        stage = 'audit'
        st, _analysis = field_audit.audit_capture(st)
        print(f"[capture] ok entities={(st.get('capture_analysis') or {}).get('entity_count')} "
              f"dropped={(st.get('capture_analysis') or {}).get('dropped')} "
              f"schema_ok={(st.get('capture_analysis') or {}).get('schema_ok')}", flush=True)
        try:
            live_tmp = LIVE + ".tmp"
            with open(live_tmp, "w", encoding="utf8") as f:
                json.dump(st, f, ensure_ascii=False, separators=(",", ":"),
                          allow_nan=False)
            os.replace(live_tmp, LIVE)
        except Exception:
            pass
        _last_ok = time.time()
        _last_error = ""
        _last_error_kind = ""
        _last_error_category = ""
        _last_error_code = None
        diag.append_jsonl(os.path.join(STATE, "capture-resources.jsonl"), {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "event": "capture_success", "mode": "map", "trigger": trigger,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "ok": True,
            "entity_count": (st.get("capture_analysis") or {}).get("entity_count"),
            "schema_ok": (st.get("capture_analysis") or {}).get("schema_ok"),
            "after": _memory_context(),
        })
        # Return the complete captured state: the page applies it directly and
        # no longer polls /api/live for new frames.
        return {"ok": True, "state": st}
    except Exception as e:
        info = _error_info(e)
        _last_error = f"{type(e).__name__}: {e}"
        _last_error_kind = info.get("legacy_kind", "other")
        _last_error_category = info.get("category", "other")
        _last_error_code = info.get("code")
        if _last_error_category == "commit_limit":
            _last_error += "（系统提交额度不足；请检查任务管理器的已提交 X/Y、页面文件和磁盘空间。）"
        elif _last_error_category == "system_resources":
            _last_error += "（Windows 系统资源不足，可能涉及提交内存或内核资源；不能仅凭 1450 判为页面文件不足。）"
        elif _last_error_category == "permission":
            _last_error += "（若游戏以管理员身份运行，请同样以管理员身份启动本软件）"
        elif _last_error_category == "process_memory":
            _last_error += "（抓取进程内存分配失败；本次结果未替换上次成功数据。）"
        elif _last_error_category == "disk":
            _last_error += "（磁盘空间不足，请检查程序目录和临时目录所在磁盘的剩余空间。）"
        elif _last_error_category == "files":
            _last_error += "（文件读写失败，请检查目录权限、文件占用及磁盘状态。）"
        elif _last_error_category == "not_ready":
            _last_error = "暂未取得角色数据，请等待场景加载完成后重试。"
        elif _last_error_category == "snapshot":
            _last_error += "（创建快照失败，请核对系统错误码和诊断日志。）"
        if not isinstance(e, WorkerCaptureError):
            _record_capture_failure(stage, _last_error, _last_error_kind,
                                    code=_last_error_code, category=_last_error_category,
                                    extra={"mode": "map", "trigger": trigger})
        print(f"[capture] failed stage={stage} code={_last_error_code} "
              f"category={_last_error_category} error={_last_error}", flush=True)
        return {"ok": False, "error": _last_error, "error_kind": _last_error_kind,
                "error_code": _last_error_code, "error_category": _last_error_category}
    finally:
        _busy = False


# Lazy mobile compact-state builder (stdlib only).
_MOBILE_BUILDER = None
_MOBILE_BUILDER_LOCK = threading.Lock()


def _get_mobile_builder():
    global _MOBILE_BUILDER
    if _MOBILE_BUILDER is None:
        with _MOBILE_BUILDER_LOCK:
            if _MOBILE_BUILDER is None:
                import mobile_state
                _MOBILE_BUILDER = mobile_state.MobileStateBuilder(
                    STATE, os.path.join(HERE, "icons"), os.path.join(HERE, "map-assets")
                )
    return _MOBILE_BUILDER


class QuietHTTPServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # Browsers routinely close/refresh a tab while images/JSON are still
        # loading. That is a normal ConnectionResetError, not an app fault.
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, mime):
        try:
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionError, BrokenPipeError):
            self.close_connection = True
            raise

    def _json(self, code, obj):
        self._send(code, field_audit.dumps_json(obj).encode("utf8"),
                  "application/json; charset=utf-8")

    def _file(self, fp, mime):
        try:
            with open(fp, "rb") as f:
                body = f.read()
        except OSError:
            self._json(404, {"ok": False, "error": "not_found"})
            return
        try:
            self._send(200, body, mime)
        except (ConnectionError, BrokenPipeError):
            return

    def _terrain(self):
        """Serve terrain metadata with a stable world identity.

        terrain_id changes whenever the terrain content changes; the page must
        not refit the camera for those edits. Only a real map/world switch may
        reset the camera, so expose terrain_identity (core + player GUID).
        """
        try:
            with open(TERRAIN, encoding="utf8") as f:
                data = json.load(f)
            try:
                with open(TERRAIN_IDENTITY, encoding="utf8") as f:
                    ident = json.load(f)
                data["map_id"] = "%s|%s" % (ident.get("core", ""), ident.get("player_guid", ""))
            except (OSError, ValueError, TypeError):
                pass
            body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf8")
            self._send(200, body, "application/json; charset=utf-8")
        except (OSError, ValueError, TypeError):
            self._file(TERRAIN, "application/json; charset=utf-8")

    def _mobile_state(self):
        from urllib.parse import urlparse, parse_qs
        qs = parse_qs(urlparse(self.path).query)
        since = (qs.get("since") or [""])[0]
        version, raw, head = _get_mobile_builder().get_payload_bytes(status)
        if since and since == version and head:
            self._json(200, {"unchanged": True, **head})
            return
        self._send(200, raw, "application/json; charset=utf-8")

    def _mobile_terrain(self):
        raw, _gz = _get_mobile_builder().get_terrain_bytes()
        if raw is None:
            self._json(200, {})
            return
        self._send(200, raw, "application/json; charset=utf-8")

    def _allowed_hosts(self):
        port = int(self.server.server_address[1])
        return {f"127.0.0.1:{port}", f"localhost:{port}", "127.0.0.1", "localhost"}

    def _host_ok(self):
        host = (self.headers.get("Host") or "").strip().lower()
        return host in self._allowed_hosts()

    def _origin_ok(self):
        origin = (self.headers.get("Origin") or "").strip().lower()
        if not origin:
            return True
        port = int(self.server.server_address[1])
        return origin in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    def _local_write_ok(self):
        # A custom header forces a CORS preflight for cross-origin browser JS;
        # this server never answers preflight, so a random website cannot POST
        # a capture / shutdown / config change to the localhost service. Host
        # and Origin checks also stop DNS-rebinding reads.
        return (self._host_ok() and self._origin_ok() and
                self.headers.get("X-PetitPlanet-Action") == "1")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        try:
            if not self._host_ok():
                self._json(403, {"ok": False, "error": "forbidden_host"})
                return
            if path in ("/", "/index.html", "/snapshot_view.html"):
                ua = (self.headers.get("User-Agent") or "").lower()
                if ("full=1" not in self.path and "desktop=1" not in self.path
                        and any(t in ua for t in ("mobile", "android", "iphone", "ipod"))):
                    self.send_response(302)
                    self.send_header("Location", "/mobile")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self._file(PAGE, "text/html; charset=utf-8")
                return
            if path in ("/mobile", "/mobile.html", "/mobile/"):
                self._file(MOBILE_PAGE, "text/html; charset=utf-8")
                return
            if path == "/api/mobile/state":
                self._mobile_state()
                return
            if path == "/api/mobile/terrain":
                self._mobile_terrain()
                return
            if path == "/api/auto/status":
                self._json(200, auto_status())
                return
            if path == "/api/live":
                self._file(LIVE, "application/json; charset=utf-8")
                return
            if path == "/api/terrain":
                self._terrain()
                return
            if path == "/api/stars":
                self._file(STARS, "application/json; charset=utf-8")
                return
            if path == "/api/theme":
                self._json(200, {"theme": read_theme()})
                return
            if path == "/api/quality":
                self._file(QUALITY, "application/json; charset=utf-8")
                return
            if path == "/api/quality-config":
                self._file(QUALITY_CONFIG, "application/json; charset=utf-8")
                return
            if path in ("/api/health", "/api/monitor/status", "/api/snapshot/status"):
                self._json(200, status())
                return
            if path.startswith("/map-assets/"):
                rel = path[len("/map-assets/"):]
                root = os.path.join(HERE, "map-assets")
                fp = os.path.normpath(os.path.join(root, rel))
                ext = os.path.splitext(fp)[1].lower()
                allowed = {".png", ".webp", ".jpg", ".jpeg", ".json", ".js",
                           ".html", ".css", ".woff2", ".ttf", ".otf"}
                if (ext not in allowed or not fp.startswith(root + os.sep)
                        or ".." in rel.split("/") or not os.path.isfile(fp)):
                    self._json(404, {"ok": False, "error": "not_found"})
                    return
                mime = {".png": "image/png", ".webp": "image/webp",
                        ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                        ".json": "application/json; charset=utf-8",
                        ".js": "text/javascript; charset=utf-8",
                        ".html": "text/html; charset=utf-8",
                        ".css": "text/css; charset=utf-8",
                        ".woff2": "font/woff2", ".ttf": "font/ttf",
                        ".otf": "font/otf"}[ext]
                self._file(fp, mime)
                return
            if path.startswith("/icons/"):
                name = os.path.basename(path[len("/icons/"):])
                ext = os.path.splitext(name)[1].lower()
                if ext not in (".png", ".webp", ".jpg", ".jpeg", ".json"):
                    self._json(404, {"ok": False, "error": "not_found"})
                    return
                fp = os.path.join(HERE, "icons", name)
                mime = {".png": "image/png", ".webp": "image/webp",
                        ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                        ".json": "application/json; charset=utf-8"}[ext]
                self._file(fp, mime)
                return
            self._json(404, {"ok": False, "error": "not_found"})
        except (ConnectionError, BrokenPipeError):
            self.close_connection = True
        except Exception as exc:
            try:
                self._json(500, {"ok": False, "error": str(exc)})
            except (ConnectionError, BrokenPipeError):
                self.close_connection = True

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            if not self._local_write_ok():
                self._json(403, {"ok": False, "error": "forbidden"})
                return
            if path == "/api/snapshot/capture":
                from urllib.parse import urlparse, parse_qs
                global _capture_requests
                qs = parse_qs(urlparse(self.path).query)
                refresh = qs.get("terrain", ["0"])[0] == "1"
                trigger = (self.headers.get("X-PetitPlanet-Trigger") or "manual").strip().lower()
                if trigger not in ("manual", "hotkey", "auto"):
                    trigger = "manual"
                with _lock:
                    _capture_requests += 1
                    _capture_requests_by_trigger[trigger] = _capture_requests_by_trigger.get(trigger, 0) + 1
                r = capture_now(refresh_terrain=refresh, trigger=trigger)
                self._json(200 if r.get("ok") else 500, r)
                return
            if path == "/api/theme":
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if 0 < n < 4096 else b"{}"
                try:
                    body = json.loads(raw.decode("utf8") or "{}")
                except Exception:
                    self._json(400, {"ok": False, "error": "bad_json"})
                    return
                if not write_theme(body.get("theme")):
                    self._json(400, {"ok": False, "error": "invalid_theme"})
                    return
                self._json(200, {"ok": True, "theme": body.get("theme")})
                return
            if path == "/api/codex/capture":
                self._json(200, codex_capture_now())
                return
            if path == "/api/codex/cache/clear":
                version = self.headers.get("X-PetitPlanet-Codex-Version")
                self._json(200, clear_codex_cache(version))
                return
            if path == "/api/auto":
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if 0 < n < 4096 else b"{}"
                try:
                    body = json.loads(raw.decode("utf8") or "{}")
                except Exception:
                    self._json(400, {"ok": False, "error": "bad_json"})
                    return
                interval = body.get("interval")
                result = set_auto(bool(body.get("on")), interval=interval)
                self._json(200, result)
                return
            if path == "/api/shutdown":
                # Local-only stop control. The custom header prevents a random
                # cross-origin page from stopping the local server via a
                # simple no-preflight POST. Every stop clears all capture
                # caches before the process exits.
                if self.headers.get("X-PetitPlanet-Stop") != "1":
                    self._json(403, {"ok": False, "error": "forbidden"})
                    return
                global _stopping
                _stopping = True
                set_auto(False)
                deadline = time.time() + 12
                while _busy and time.time() < deadline:
                    time.sleep(0.1)
                if _busy:
                    _kill_active_capture_worker()
                    for _ in range(20):
                        if not _busy:
                            break
                        time.sleep(0.1)
                clear_all_caches()
                self._json(200, {"ok": True, "stopping": True, "cache_cleared": True})
                threading.Timer(0.35, lambda: os._exit(0)).start()
                return
            if path == "/api/config/player_uid":
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if 0 < n < 4096 else b"{}"
                body = json.loads(raw.decode("utf8") or "{}")
                uid = int(body.get("player_uid") or 0)
                if uid <= 0:
                    self._json(400, {"ok": False, "error": "invalid_player_uid"})
                    return
                os.makedirs(STATE, exist_ok=True)
                with open(CONFIG, "w", encoding="utf8") as f:
                    json.dump({"player_uid": uid}, f)
                self._json(200, status())
                return
            self._json(404, {"ok": False, "error": "not_found"})
        except (ConnectionError, BrokenPipeError):
            self.close_connection = True
        except Exception as exc:
            try:
                self._json(500, {"ok": False, "error": str(exc)})
            except (ConnectionError, BrokenPipeError):
                self.close_connection = True

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8791
    server = QuietHTTPServer(("127.0.0.1", port), Handler)
    _cleanup_stale_state_files()
    print(f"PetitPlanet snapshot map: http://127.0.0.1:{port}/", flush=True)
    server.serve_forever()
