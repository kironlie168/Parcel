import unittest
from contextlib import closing, nullcontext
from unittest.mock import patch, Mock
import threading
import tempfile
from pathlib import Path
import engine as e
import protection as p
from test_v7 import CFG, AREA, SEARCH


class ProtectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        data = patch.object(e, "DATA", self.path)
        data.start()
        self.addCleanup(data.stop)
        self.cfg = dict(CFG, mode="只搜索", limit=1, interval=15, rest=5)
        with closing(e.database()) as db, db:
            e.push(db, AREA, "搜索", ["one", "two"])
        self.stop = Mock()
        self.stop.is_set.return_value = self.stop.wait.return_value = False

    def test_429_restart_and_queue(self):
        stop = threading.Event()
        with patch.object(
            e,
            "browser",
            return_value=nullcontext(Mock(side_effect=e.RateLimited("1800"))),
        ):
            msg = e.run(
                self.cfg, stop, lambda s: stop.set() if "自动恢复" in s else None
            )
        self.assertIn("暂停", msg)
        with closing(e.database()) as db:
            self.assertEqual(
                db.execute(
                    "select count(*) from tasks where state='待处理'"
                ).fetchone()[0],
                2,
            )
        with closing(p.connect(self.path)) as db:
            self.assertGreater(p.remaining(p.state(db, "fr")), 1790)
            self.assertEqual(p.remaining(p.state(db, "de")), 0)
        self.stop.wait.return_value = True
        with patch.object(e, "browser") as browser:
            e.run(self.cfg, self.stop, lambda s: None)
            browser.assert_not_called()
        self.stop.wait.return_value = False
        with patch.object(
            e,
            "browser",
            return_value=nullcontext(Mock(return_value=e.Selector(SEARCH))),
        ):
            e.run(self.cfg, self.stop, lambda s: None)
        with closing(p.connect(self.path)) as db:
            row = p.state(db, "fr")
            self.assertEqual(row["slow"], 4)
            self.assertEqual(row["streak"], 0)
            self.assertGreaterEqual(p.remaining(row), 29)
            self.assertEqual(p.summary(db, "fr")["limited"], 1)
        with closing(e.database()) as db:
            self.assertEqual(db.execute("select n from daily_added").fetchone()[0], 1)

    def test_second_limit_stops(self):
        visit = Mock(side_effect=e.RateLimited(None))
        with (
            patch.object(e, "browser", return_value=nullcontext(visit)),
            self.assertRaisesRegex(ValueError, "人工确认"),
        ):
            e.run(self.cfg, self.stop, lambda s: None)
        self.assertEqual(visit.call_count, 2)
        self.stop.wait.assert_called_once_with(900)
        with closing(p.connect(self.path)) as db:
            with self.assertRaises(ValueError):
                p.Guard(db, "fr").acknowledge()

    def test_403_manual(self):
        tab = Mock(url="https://www.amazon.fr/")
        tab.goto.return_value.status = 403
        tab.goto.return_value.headers = {}
        with (
            patch.object(
                e,
                "browser",
                return_value=nullcontext(lambda u: e.fetch(tab, u, self.cfg)),
            ),
            self.assertRaises(e.SiteNotice),
        ):
            e.run(self.cfg, self.stop, print)
        tab.goto.assert_called_once()
        with (
            patch.object(e, "browser") as browser,
            self.assertRaisesRegex(ValueError, "人工确认"),
        ):
            e.run(self.cfg, self.stop, print)
        browser.assert_not_called()
        with closing(p.connect(self.path)) as db:
            g = p.Guard(db, "fr")
            self.assertTrue(g.row["manual"])
            g.acknowledge()
            self.assertFalse(p.state(db, "fr")["manual"])

    def test_http429(self):
        tab = Mock(url="https://www.amazon.fr/")
        tab.goto.return_value.status = 429
        tab.goto.return_value.headers = {"retry-after": "2400"}
        tab.content.return_value = "<html>please wait</html>"
        with self.assertRaises(e.RateLimited) as err:
            e.fetch(tab, tab.url, self.cfg)
        self.assertEqual(err.exception.delay, 2400)
        tab.content.return_value = "<title>Robot Check</title>"
        with self.assertRaises(e.SiteNotice) as err:
            e.fetch(tab, tab.url, self.cfg)
        self.assertEqual(err.exception.delay, 2400)

    def test_long_retry_after(self):
        with (
            patch.object(
                e,
                "browser",
                return_value=nullcontext(
                    Mock(side_effect=e.ServiceUnavailable("7200"))
                ),
            ),
            self.assertRaisesRegex(ValueError, "7200"),
        ):
            e.run(self.cfg, self.stop, print)
        self.stop.wait.assert_not_called()
        with closing(p.connect(self.path)) as db:
            self.assertGreater(p.remaining(p.state(db, "fr")), 7190)

    def test_post_page_and_hour(self):
        with (
            closing(p.connect(self.path)) as db,
            patch.object(p.time, "time", return_value=5000) as clock,
        ):
            g = p.Guard(db, "fr")
            g.success(32, 15, 5)
            self.assertEqual(p.remaining(g.row), 5)
            g.success(2, 15, 5)
            self.assertEqual(p.remaining(g.row), 13)
            g.failure("timeout", 40, 10, "timeout")
            for i in range(5):
                g.success(3, 15, 5)
                self.assertEqual(p.remaining(g.row), 27 if i < 4 else 12)
            self.assertEqual(p.summary(db, "fr")["timeout"], 1)
            clock.return_value = 8601
            self.assertEqual(p.summary(db, "fr")["n"], 0)

    def test_disabled_recovery_still_protects(self):
        visit = Mock(side_effect=e.RateLimited("1200"))
        with (
            patch.object(e, "browser", return_value=nullcontext(visit)),
            self.assertRaises(e.RateLimited),
        ):
            e.run(dict(self.cfg, auto_recover=False), self.stop, print)
        self.stop.wait.assert_not_called()
        with closing(p.connect(self.path)) as db:
            self.assertGreater(p.remaining(p.state(db, "fr")), 1190)
