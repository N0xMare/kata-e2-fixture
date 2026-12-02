import http.server
import json
import pathlib
import socketserver
import sys
from urllib.parse import urlparse, parse_qs

from service.store import TaskStore, ValidationError

_HTML = pathlib.Path(__file__).with_name("index.html").read_text(encoding="utf-8")


def _send(handler, code, body=None, *, content_type="application/json"):
    raw = b"" if body is None else (json.dumps(body).encode() if content_type == "application/json" else body if isinstance(body, bytes) else body.encode("utf-8"))
    handler.send_response(code)
    if raw:
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(raw)))
    handler.end_headers()
    if raw:
        handler.wfile.write(raw)


_MAX_BODY = 1 * 1024 * 1024  # 1 MB


class _BodyTooLarge(Exception):
    pass


def _read_json(handler):
    length = int(handler.headers.get("Content-Length", 0))
    if length > _MAX_BODY:
        raise _BodyTooLarge()
    return json.loads(handler.rfile.read(length))


class TaskRequestHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    @property
    def _store(self) -> TaskStore:
        return self.server.store

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = parse_qs(parsed.query, keep_blank_values=True)

        if path == "/health":
            return _send(self, 200, {"status": "ok", "service": "task-tracker"})

        if path == "/":
            return _send(self, 200, _HTML, content_type="text/html; charset=utf-8")

        if path == "/api/tasks":
            done_filter, priority_filter = None, None
            if "done" in qs:
                val = qs["done"][-1].lower()
                if val == "true":
                    done_filter = True
                elif val == "false":
                    done_filter = False
                else:
                    return _send(self, 400, {"error": "Invalid 'done' value; use true or false"})
            if "priority" in qs:
                priority_filter = qs["priority"][-1].lower()
                if priority_filter not in ("low", "medium", "high"):
                    return _send(self, 400, {"error": "Invalid 'priority' value; use low, medium, or high"})
            tasks = self._store.list_tasks(done=done_filter, priority=priority_filter)
            return _send(self, 200, {"tasks": tasks})

        if path.startswith("/api/tasks/"):
            task_id = self._parse_id(path)
            if task_id is None:
                return _send(self, 404, {"error": "not_found"})
            task = self._store.get_task(task_id)
            if task is None:
                return _send(self, 404, {"error": "not_found"})
            return _send(self, 200, {"task": task})

        _send(self, 404, {"error": "not_found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        if path != "/api/tasks":
            return _send(self, 404, {"error": "not_found"})
        try:
            data = _read_json(self)
        except _BodyTooLarge:
            return _send(self, 413, {"error": "Request body too large"})
        except (json.JSONDecodeError, ValueError):
            return _send(self, 400, {"error": "Invalid JSON"})
        if not isinstance(data, dict) or "title" not in data:
            return _send(self, 400, {"error": "Missing required field: title"})
        try:
            task = self._store.create_task(data["title"], data.get("priority", "medium"))
        except ValidationError as exc:
            return _send(self, 400, {"error": str(exc)})
        _send(self, 201, {"task": task})

    def do_PATCH(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        if not path.startswith("/api/tasks/"):
            return _send(self, 404, {"error": "not_found"})
        task_id = self._parse_id(path)
        if task_id is None:
            return _send(self, 404, {"error": "not_found"})
        try:
            data = _read_json(self)
        except _BodyTooLarge:
            return _send(self, 413, {"error": "Request body too large"})
        except (json.JSONDecodeError, ValueError):
            return _send(self, 400, {"error": "Invalid JSON"})
        if not isinstance(data, dict):
            return _send(self, 400, {"error": "Expected JSON object"})
        try:
            task = self._store.update_task(task_id, title=data.get("title"), done=data.get("done"), priority=data.get("priority"))
        except ValidationError as exc:
            return _send(self, 400, {"error": str(exc)})
        if task is None:
            return _send(self, 404, {"error": "not_found"})
        _send(self, 200, {"task": task})

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        if not path.startswith("/api/tasks/"):
            return _send(self, 404, {"error": "not_found"})
        task_id = self._parse_id(path)
        if task_id is None:
            return _send(self, 404, {"error": "not_found"})
        deleted = self._store.delete_task(task_id)
        if not deleted:
            return _send(self, 404, {"error": "not_found"})
        _send(self, 204)

    @staticmethod
    def _parse_id(path: str):
        try:
            return int(path.rsplit("/", 1)[-1])
        except (ValueError, IndexError):
            return None


class _StoreServer(http.server.ThreadingHTTPServer):
    store: TaskStore

    def server_close(self):
        super().server_close()
        self.store.close()


class _StoreUnixServer(socketserver.ThreadingUnixStreamServer):
    store: TaskStore

    def server_close(self):
        super().server_close()
        self.store.close()


def create_server(host: str, port: int, db_path: str) -> _StoreServer:
    server = _StoreServer((host, port), TaskRequestHandler)
    server.store = TaskStore(db_path)
    return server


def create_unix_server(socket_path: str, db_path: str) -> _StoreUnixServer:
    server = _StoreUnixServer(socket_path, TaskRequestHandler)
    server.store = TaskStore(db_path)
    return server


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Task Tracker HTTP server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db", default="tasks.db")
    args = parser.parse_args()
    srv = create_server(args.host, args.port, args.db)
    print(f"Listening on http://{args.host}:{args.port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
