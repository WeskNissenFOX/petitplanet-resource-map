"""Exercise worker startup with no game or numerical libraries installed."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import snapshot_server as server


THREAD_KEYS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")

# Stand in for capture_worker.py and report only the settings under test.
PROBE = f"""\
import json, os, sys

with open(sys.argv[sys.argv.index("--output") + 1], "w", encoding="utf8") as f:
    json.dump({{
        "mode": sys.argv[1],
        "refresh": "--refresh-terrain" in sys.argv,
        "threads": [os.getenv(k) for k in {THREAD_KEYS!r}],
        "profile": os.getenv("PP_GAME_PROFILE"),
    }}, f)
"""


class WorkerEnvironmentTest(unittest.TestCase):
    def test_child_only_limits(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ):
            Path(root, "capture_worker.py").write_text(PROBE, encoding="utf8")
            with patch.multiple(server, HERE=root, STATE=root), \
                    patch.object(server, "_memory_context", return_value={}):
                for key in THREAD_KEYS:
                    os.environ.pop(key, None)
                self.check_worker("map", True, "domestic")

                os.environ.update(dict.fromkeys(THREAD_KEYS, "8"))
                self.check_worker("codex", False, "international")

    def check_worker(self, mode, refresh, profile):
        os.environ["PP_GAME_PROFILE"] = profile
        before = [os.getenv(k) for k in THREAD_KEYS]
        result = server._run_capture_worker(mode, refresh_terrain=refresh, timeout=15)
        self.assertEqual(result, {"mode": mode, "refresh": refresh,
                                  "threads": ["1"] * 3, "profile": profile})
        self.assertEqual([os.getenv(k) for k in THREAD_KEYS], before)
