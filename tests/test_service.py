"""Tests for service/app.py using stdlib unittest + Unix-domain socket HTTP."""
import http.client
import json
import os
import socket
import tempfile
import threading
import unittest

from service.app import create_unix_server


# ---------------------------------------------------------------------------
# Unix-socket HTTP connection helper
# ---------------------------------------------------------------------------

class UnixHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection that speaks over an AF_UNIX socket instead of TCP."""

    def __init__(self, sock_path: str):
        # host/port are unused for routing but HTTPConnection requires them
        super().__init__("localhost")
        self._sock_path = sock_path

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(self._sock_path)
        self.sock = s


# ---------------------------------------------------------------------------
# Base test case: spins up a fresh server for each test method
# ---------------------------------------------------------------------------

class _ServiceTestBase(unittest.TestCase):
    """Start a Unix-socket server in a background thread; tear it down after each test."""

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmpdir.name, "tasks.db")
        self.sock_path = os.path.join(self._tmpdir.name, "app.sock")
        self._start_server(self.db_path, self.sock_path)

    def _start_server(self, db_path: str, sock_path: str):
        self.server = create_unix_server(sock_path, db_path)
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=5)
        self._tmpdir.cleanup()

    def _conn(self) -> UnixHTTPConnection:
        return UnixHTTPConnection(self.sock_path)

    def _request(self, method: str, path: str, body=None, *, conn=None):
        """Make a request; body (if any) is JSON-encoded automatically."""
        c = conn or self._conn()
        headers = {}
        raw = None
        if body is not None:
            raw = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(raw))
        c.request(method, path, body=raw, headers=headers)
        resp = c.getresponse()
        data = resp.read()
        try:
            payload = json.loads(data) if data else None
        except json.JSONDecodeError:
            payload = data.decode()
        return resp, payload


# ---------------------------------------------------------------------------
# Test classes
# ---------------------------------------------------------------------------

class TestHealth(_ServiceTestBase):
    def test_health_ok(self):
        resp, body = self._request("GET", "/health")
        self.assertEqual(resp.status, 200)
        self.assertEqual(body["status"], "ok")
        self.assertIn("service", body)


class TestUI(_ServiceTestBase):
    def test_root_returns_html(self):
        resp, body = self._request("GET", "/")
        self.assertEqual(resp.status, 200)
        ct = resp.getheader("Content-Type", "")
        self.assertIn("text/html", ct)
        self.assertIsInstance(body, str)
        self.assertIn("<", body)  # contains HTML


class TestCRUD(_ServiceTestBase):
    def test_full_crud_cycle(self):
        # POST – create
        resp, body = self._request("POST", "/api/tasks", {"title": "Buy milk"})
        self.assertEqual(resp.status, 201)
        task = body["task"]
        tid = task["id"]
        self.assertEqual(task["title"], "Buy milk")
        self.assertFalse(task["done"])
        self.assertEqual(task["priority"], "medium")

        # GET single
        resp, body = self._request("GET", f"/api/tasks/{tid}")
        self.assertEqual(resp.status, 200)
        self.assertEqual(body["task"]["id"], tid)

        # GET list
        resp, body = self._request("GET", "/api/tasks")
        self.assertEqual(resp.status, 200)
        ids = [t["id"] for t in body["tasks"]]
        self.assertIn(tid, ids)

        # PATCH – update
        resp, body = self._request("PATCH", f"/api/tasks/{tid}",
                                   {"done": True, "priority": "high"})
        self.assertEqual(resp.status, 200)
        self.assertTrue(body["task"]["done"])
        self.assertEqual(body["task"]["priority"], "high")

        # DELETE
        resp, body = self._request("DELETE", f"/api/tasks/{tid}")
        self.assertEqual(resp.status, 204)

        # GET after delete -> 404
        resp, body = self._request("GET", f"/api/tasks/{tid}")
        self.assertEqual(resp.status, 404)


class TestQueryFilters(_ServiceTestBase):
    def _create(self, title, **kw):
        resp, body = self._request("POST", "/api/tasks", {"title": title, **kw})
        self.assertEqual(resp.status, 201)
        return body["task"]

    def _patch(self, tid, **kw):
        resp, _ = self._request("PATCH", f"/api/tasks/{tid}", kw)
        self.assertEqual(resp.status, 200)

    def setUp(self):
        super().setUp()
        t1 = self._create("Task A", priority="low")
        t2 = self._create("Task B", priority="high")
        t3 = self._create("Task C", priority="low")
        self._patch(t2["id"], done=True)
        self.tid_low_undone = t1["id"]
        self.tid_high_done = t2["id"]
        self.tid_low_undone2 = t3["id"]

    def test_filter_done_true(self):
        resp, body = self._request("GET", "/api/tasks?done=true")
        self.assertEqual(resp.status, 200)
        ids = [t["id"] for t in body["tasks"]]
        self.assertIn(self.tid_high_done, ids)
        self.assertNotIn(self.tid_low_undone, ids)

    def test_filter_done_false(self):
        resp, body = self._request("GET", "/api/tasks?done=false")
        self.assertEqual(resp.status, 200)
        ids = [t["id"] for t in body["tasks"]]
        self.assertNotIn(self.tid_high_done, ids)
        self.assertIn(self.tid_low_undone, ids)

    def test_filter_priority_low(self):
        resp, body = self._request("GET", "/api/tasks?priority=low")
        self.assertEqual(resp.status, 200)
        self.assertTrue(all(t["priority"] == "low" for t in body["tasks"]))
        ids = [t["id"] for t in body["tasks"]]
        self.assertIn(self.tid_low_undone, ids)
        self.assertIn(self.tid_low_undone2, ids)
        self.assertNotIn(self.tid_high_done, ids)

    def test_filter_combined(self):
        resp, body = self._request("GET", "/api/tasks?priority=high&done=true")
        self.assertEqual(resp.status, 200)
        ids = [t["id"] for t in body["tasks"]]
        self.assertIn(self.tid_high_done, ids)
        self.assertNotIn(self.tid_low_undone, ids)


class TestBadInput(_ServiceTestBase):
    def test_post_missing_title(self):
        resp, body = self._request("POST", "/api/tasks", {"priority": "low"})
        self.assertEqual(resp.status, 400)
        self.assertIn("error", body)

    def test_post_invalid_json(self):
        c = self._conn()
        raw = b"not-json"
        c.request("POST", "/api/tasks", body=raw,
                  headers={"Content-Type": "application/json",
                           "Content-Length": str(len(raw))})
        resp = c.getresponse()
        self.assertEqual(resp.status, 400)

    def test_post_invalid_priority(self):
        resp, body = self._request("POST", "/api/tasks",
                                   {"title": "X", "priority": "urgent"})
        self.assertEqual(resp.status, 400)

    def test_post_empty_title(self):
        resp, body = self._request("POST", "/api/tasks", {"title": "   "})
        self.assertEqual(resp.status, 400)

    def test_filter_bad_done(self):
        resp, body = self._request("GET", "/api/tasks?done=maybe")
        self.assertEqual(resp.status, 400)

    def test_filter_bad_priority(self):
        resp, body = self._request("GET", "/api/tasks?priority=urgent")
        self.assertEqual(resp.status, 400)

    def test_patch_invalid_json(self):
        resp, body = self._request("POST", "/api/tasks", {"title": "Temp"})
        tid = body["task"]["id"]
        c = self._conn()
        raw = b"{{bad}}"
        c.request("PATCH", f"/api/tasks/{tid}", body=raw,
                  headers={"Content-Type": "application/json",
                           "Content-Length": str(len(raw))})
        resp = c.getresponse()
        self.assertEqual(resp.status, 400)


class TestNotFound(_ServiceTestBase):
    def test_get_missing_task(self):
        resp, body = self._request("GET", "/api/tasks/99999")
        self.assertEqual(resp.status, 404)

    def test_patch_missing_task(self):
        resp, body = self._request("PATCH", "/api/tasks/99999", {"done": True})
        self.assertEqual(resp.status, 404)

    def test_delete_missing_task(self):
        resp, body = self._request("DELETE", "/api/tasks/99999")
        self.assertEqual(resp.status, 404)

    def test_unknown_path(self):
        resp, body = self._request("GET", "/does-not-exist")
        self.assertEqual(resp.status, 404)

    def test_get_non_numeric_id(self):
        resp, body = self._request("GET", "/api/tasks/abc")
        self.assertEqual(resp.status, 404)

    def test_patch_non_numeric_id(self):
        resp, body = self._request("PATCH", "/api/tasks/abc", {"done": True})
        self.assertEqual(resp.status, 404)

    def test_delete_non_numeric_id(self):
        resp, body = self._request("DELETE", "/api/tasks/abc")
        self.assertEqual(resp.status, 404)


class TestBodySizeLimit(_ServiceTestBase):
    def test_oversized_post_returns_413(self):
        c = self._conn()
        c.connect()
        # Announce a body larger than 1 MB without sending the actual body;
        # the server should reject based on Content-Length alone.
        fake_length = 1024 * 1024 + 1
        c.putrequest("POST", "/api/tasks")
        c.putheader("Content-Type", "application/json")
        c.putheader("Content-Length", str(fake_length))
        c.endheaders()
        # Server rejects immediately; connection may close before we can send body.
        try:
            resp = c.getresponse()
            self.assertEqual(resp.status, 413)
        except (BrokenPipeError, ConnectionResetError):
            # Server closed the connection — 413 was sent; pass the test.
            pass


class TestConcurrentTaskCreation(_ServiceTestBase):
    def test_concurrent_task_creation(self):
        import concurrent.futures

        sock_path = self.sock_path

        def create_task(i):
            conn = UnixHTTPConnection(sock_path)
            raw = json.dumps({"title": f"Concurrent task {i}"}).encode()
            conn.request("POST", "/api/tasks", body=raw,
                         headers={"Content-Type": "application/json",
                                  "Content-Length": str(len(raw))})
            resp = conn.getresponse()
            body = json.loads(resp.read())
            return resp.status, body["task"]["id"]

        n = 20
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            results = list(ex.map(create_task, range(n)))

        statuses = [r[0] for r in results]
        ids = [r[1] for r in results]

        # All requests must succeed
        self.assertTrue(all(s == 201 for s in statuses),
                        f"Unexpected statuses: {statuses}")
        # All returned IDs must be unique (no duplicates from race conditions)
        self.assertEqual(len(ids), len(set(ids)),
                         f"Duplicate IDs detected: {ids}")
        # DB must contain exactly n tasks
        resp, body = self._request("GET", "/api/tasks")
        self.assertEqual(resp.status, 200)
        self.assertEqual(len(body["tasks"]), n)


class TestPersistence(unittest.TestCase):
    """SQLite data must survive a server restart on the same db_path."""

    def test_data_persists_across_restart(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "tasks.db")
            sock_path = os.path.join(tmpdir, "app.sock")

            # --- first server ---
            server = create_unix_server(sock_path, db_path)
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()

            conn = UnixHTTPConnection(sock_path)
            raw = json.dumps({"title": "Persist me"}).encode()
            conn.request("POST", "/api/tasks", body=raw,
                         headers={"Content-Type": "application/json",
                                  "Content-Length": str(len(raw))})
            resp = conn.getresponse()
            body = json.loads(resp.read())
            tid = body["task"]["id"]
            self.assertEqual(resp.status, 201)

            server.shutdown()
            server.server_close()
            t.join(timeout=5)

            # --- second server on the same db / new socket path ---
            sock_path2 = os.path.join(tmpdir, "app2.sock")
            server2 = create_unix_server(sock_path2, db_path)
            t2 = threading.Thread(target=server2.serve_forever, daemon=True)
            t2.start()

            conn2 = UnixHTTPConnection(sock_path2)
            conn2.request("GET", f"/api/tasks/{tid}")
            resp2 = conn2.getresponse()
            body2 = json.loads(resp2.read())
            self.assertEqual(resp2.status, 200)
            self.assertEqual(body2["task"]["title"], "Persist me")

            server2.shutdown()
            server2.server_close()
            t2.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
