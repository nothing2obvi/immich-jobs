import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, mock_open, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import main

OWNER = "11111111-1111-4111-8111-111111111111"


class ScopeTests(unittest.TestCase):
    def test_owner_required_by_default(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(main.SafetyError):
                main.scope()

    def test_explicit_legacy_scope(self):
        with patch.dict(os.environ, {"OFFLINE_SCOPE": "legacy-unscoped"}, clear=True):
            self.assertEqual(main.scope(), ("legacy-unscoped", ""))
        with patch.dict(os.environ, {"OFFLINE_SCOPE": "legacy-unscoped", "IMMICH_USER_ID": OWNER}):
            with self.assertRaises(main.SafetyError):
                main.scope()

    def test_query_preserves_owner_and_legacy_filters(self):
        for mode in ("owner", "legacy-unscoped"):
            connection = MagicMock()
            cursor = connection.__enter__.return_value.cursor.return_value.__enter__.return_value
            cursor.fetchall.return_value = [("asset", "/usr/src/app/upload/library/example")]
            with patch.dict(os.environ, {}, clear=True), patch.object(main.psycopg, "connect", return_value=connection):
                main.get_assets(mode, OWNER if mode == "owner" else "")
            sql, params = cursor.execute.call_args.args
            self.assertEqual('"ownerId"' in sql, mode == "owner")
            self.assertEqual(len(params), 2 if mode == "owner" else 1)

    def test_wrong_api_owner_aborts(self):
        with patch.dict(os.environ, {"IMMICH_USER_ID": OWNER}, clear=True), \
             patch.object(main, "api_request", side_effect=[{"major": 4}, {"id": "other"}]):
            with self.assertRaises(main.SafetyError):
                main.check_target()

    def test_missing_storage_never_queries_or_trashes(self):
        with patch.dict(os.environ, {"DRY_RUN": "false"}), \
             patch.object(main, "check_target", side_effect=main.SafetyError("storage")), \
             patch.object(main, "get_assets") as query, patch.object(main, "delete_assets") as delete:
            main.delete_offline_assets()
            query.assert_not_called()
            delete.assert_not_called()

    def test_ratio_and_dry_run(self):
        assets = [("a", "/missing"), ("b", "/present")]
        for dry, ratio in [("false", "0.05"), ("true", "1")]:
            with patch.dict(os.environ, {"DRY_RUN": dry, "MAX_MISSING_RATIO": ratio}), \
                 patch.object(main, "check_target", return_value=("owner", OWNER)), \
                 patch.object(main, "get_assets", return_value=assets), \
                 patch.object(main, "storage_ready", return_value=True), \
                 patch.object(main.os.path, "exists", side_effect=lambda p: p == "/present"), \
                 patch.object(main, "delete_assets") as delete:
                main.delete_offline_assets()
                delete.assert_not_called()

    def test_database_failure_aborts(self):
        with patch.object(main.psycopg, "connect", side_effect=main.psycopg.OperationalError("failure")):
            with self.assertRaises(main.SafetyError):
                main.get_assets("owner", OWNER)

    def test_storage_requires_mount_marker_and_contained_paths(self):
        root = main.UPLOAD_ROOT
        mount = "42 21 0:1 / " + root + " ro - virtiofs storage ro\n"
        with patch("builtins.open", mock_open(read_data=mount)), \
             patch.object(main.os.path, "isfile", return_value=True):
            self.assertTrue(main.storage_ready([("a", root + "/library/a")]))
            self.assertFalse(main.storage_ready([("b", "/external/b")]))
        with patch("builtins.open", mock_open(read_data=mount)), \
             patch.object(main.os.path, "isfile", return_value=False):
            self.assertFalse(main.storage_ready())
        with patch("builtins.open", mock_open(read_data="")), \
             patch.object(main.os.path, "isfile", return_value=True):
            self.assertFalse(main.storage_ready())

    def test_startup_skip_is_consumed_once(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "skip"
            marker.touch()
            with patch.object(main, "STARTUP_SKIP", str(marker)):
                self.assertTrue(main.skip_startup_once())
                self.assertFalse(main.skip_startup_once())

    def test_no_force_in_trash_request(self):
        with patch.object(main, "api_request") as request:
            main.delete_assets(["a"])
            request.assert_called_once_with("DELETE", "/assets", {"ids": ["a"]})


if __name__ == "__main__":
    unittest.main()
