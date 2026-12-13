"""End-to-end test over real HTTP, without touching a real Immich library."""

import copy
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from immich_unarchiver.config import Config, User
from immich_unarchiver.service import Runner
from test_service import OWNER, TAG, asset


class HttpIntegrationTests(unittest.TestCase):
    def test_full_workflow_over_http_and_second_run_is_read_only(self):
        items = [asset(i) for i in range(1, 8)]
        originals = copy.deepcopy(items)
        calls = []
        user = User("Integration", "TEST_KEY", "integration-secret")
        retry = [True]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, body=None, status=200):
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Retry-After", "0")
                self.end_headers()
                if body is not None:
                    self.wfile.write(json.dumps(body).encode())

            def do_GET(self):
                self.assert_auth()
                calls.append(("GET", self.path, None))
                if self.path == "/api/server/version":
                    self.reply({"major": 3, "minor": 4, "patch": 2})
                elif self.path == "/api/users/me":
                    self.reply({"id": OWNER})
                elif self.path == "/api/tags":
                    self.reply([{"id": TAG, "value": "unarchived"}])
                elif self.path.startswith("/api/assets/"):
                    self.reply(next(a for a in items if a["id"] == self.path.split("/")[-1]))
                else:
                    self.reply(status=404)

            def assert_auth(self):
                if self.headers.get("x-api-key") != user.api_key:
                    raise AssertionError("Missing authentication header")

            def read_json(self):
                self.assert_auth()
                return json.loads(self.rfile.read(int(self.headers["Content-Length"])))

            def do_POST(self):
                body = self.read_json()
                calls.append(("POST", self.path, body))
                if retry[0]:
                    retry[0] = False
                    return self.reply({"message": "temporary failure"}, status=503)
                offset = int(body.get("cursor", "0"))
                size = body["size"]
                self.reply({"assets": {"items": items[offset:offset + size],
                                       "nextCursor": str(offset + size) if offset + size < len(items) else None}})

            def do_PATCH(self):
                body = self.read_json()
                calls.append(("PATCH", self.path, body))
                for a in items:
                    if a["id"] in body["ids"]:
                        a["visibility"] = body["visibility"]
                self.reply(status=204)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            c = Config(f"http://127.0.0.1:{server.server_port}/api", (user,), page_size=2, batch_size=3)
            with tempfile.TemporaryDirectory() as directory:
                lock = Path(directory) / "config.yaml"
                lock.touch()
                runner = Runner(c, threading.Event(), lock_path=str(lock))
                self.assertTrue(runner.run())
                self.assertEqual(len([x for x in calls if x[0] == "PATCH"]), 3)
                for before, after in zip(originals, items):
                    self.assertEqual(after, {**before, "visibility": "timeline"})
                calls.clear()
                self.assertTrue(runner.run())
                self.assertFalse(any(x[0] == "PATCH" for x in calls))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
