import json
import threading
from contextlib import closing, nullcontext
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch
from test_v7 import AREA, CFG, SEARCH
import unittest
import tempfile
from pathlib import Path
import engine as e
import pool_sender as p


class PoolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(e, "DATA", Path(tmp.name)))
        self.db = self.enterContext(closing(e.database(True)))
        self.stop = threading.Event()
        calls = self.calls = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append((self.path, self.headers["Content-Type"], body))
                self.send_response(503 if len(calls) == 2 else 200)
                self.end_headers()
                self.wfile.write(
                    json.dumps({"ok": True, "received": len(body["items"])}).encode()
                )

        server = HTTPServer(("localhost", 0), Handler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.url = p.endpoint(f"http://localhost:{server.server_port}")

    def test_batches(self):
        with self.db:
            self.db.executemany(
                "INSERT INTO tasks(area,kind,key,page,state) VALUES(?,?,?,1,?)",
                [(AREA, "商品", f"B{i:09}", "合格") for i in range(101)]
                + [
                    (AREA, "直采", "B000000000", "已收录"),
                    ("fr-75001", "商品", "B000000000", "合格"),
                ],
            )

        def send():
            return p.send(self.db, self.url, AREA, True, lambda _: None, self.stop)

        with self.assertRaisesRegex(ValueError, "503"):
            send()
        self.assertEqual(self.calls[0][:2], ("/api/receive", "application/json"))
        self.assertEqual(self.calls[1][2], {"items": [{"asin": "B000000100"}]})
        self.assertEqual(p.pending(self.db, self.url, AREA, True, count=True), 1)
        self.assertEqual(send(), 1)
        self.assertEqual(send(), 0)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(p.pending(self.db, self.url, AREA, False, count=True), 1)
        self.assertEqual(p.pending(self.db, self.url, "fr-75001", True, count=True), 1)
        self.assertEqual(p.pending(self.db, p.DEFAULT, AREA, True, count=True), 101)

    def test_auto(self):
        cfg = dict(CFG, mode=e.lean.MODE, seller_assist=False, interval=0, limit=0)
        with self.db:
            e.push(self.db, AREA, "搜索", ["one", "two", "three"])
        log = []
        docs = iter(
            (e.Selector(SEARCH.replace("B077BDWKPV", f"B{i:09}")), None)
            for i in range(3)
        )
        cfg["pool_services"] = {p.scope(AREA, False): {"url": self.url, "auto": True}}
        with patch.object(
            e, "browser", return_value=nullcontext(lambda url: next(docs))
        ):
            e.run(cfg, self.stop, log.append)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(p.pending(self.db, self.url, AREA, False, count=True), 2)
        self.assertTrue(any("继续采集" in msg for msg in log))
