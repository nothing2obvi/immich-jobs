import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import main


class ExistingPolicyTests(unittest.TestCase):
    def test_ratio_aborts_before_api(self):
        with patch.dict(os.environ, {"DRY_RUN": "false", "MAX_MISSING_RATIO": "0.05"}), \
             patch.object(main, "get_assets", return_value=[("a", "/missing")]), \
             patch.object(main, "storage_ready", return_value=True), \
             patch.object(main.os.path, "exists", return_value=False), \
             patch.object(main, "delete_assets") as delete:
            main.delete_offline_assets()
            delete.assert_not_called()

    def test_default_dry_run_never_trashes(self):
        with patch.dict(os.environ, {"MAX_MISSING_RATIO": "1"}, clear=True), \
             patch.object(main, "get_assets", return_value=[("a", "/missing")]), \
             patch.object(main, "storage_ready", return_value=True), \
             patch.object(main.os.path, "exists", return_value=False), \
             patch.object(main, "delete_assets") as delete:
            main.delete_offline_assets()
            delete.assert_not_called()

    def test_unverified_storage_never_trashes(self):
        with patch.dict(os.environ, {"DRY_RUN": "false"}), \
             patch.object(main, "get_assets", return_value=[("a", "/missing")]), \
             patch.object(main, "storage_ready", return_value=False), \
             patch.object(main, "delete_assets") as delete:
            main.delete_offline_assets()
            delete.assert_not_called()

    def test_empty_results_never_trash(self):
        with patch.dict(os.environ, {"DRY_RUN": "false"}), \
             patch.object(main, "get_assets", return_value=[]), \
             patch.object(main, "delete_assets") as delete:
            main.delete_offline_assets()
            delete.assert_not_called()


if __name__ == "__main__":
    unittest.main()
