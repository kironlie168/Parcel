import tempfile
import threading
import unittest
from contextlib import closing, nullcontext
from datetime import date
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

import engine as e

A = "B077BDWKPV"
AREA = "fr-93120"
CFG = dict(
    area=AREA,
    site="fr",
    zip="93120",
    pages=2,
    low=25,
    high=1000,
    days=5,
    stock=True,
    amazon=True,
    exclude=[],
    wait=1,
    mode="搜索和详情",
    limit=4,
    interval=1,
    profile="默认",
)
HOME = '<span id="glow-ingress-line2">93120</span>'
SEARCH = HOME + f'<div data-component-type="s-search-result" data-asin="{A}"></div>'
ITEM = (
    HOME
    + f"""<input id="ASIN" value="{A}"><span id="productTitle">Test</span>
<span id="availability">En stock</span><span id="priceblock_ourprice">29,90€</span>
<div id="deliveryBlockMessage">Livraison demain</div>
<div id="merchantInfoFeature_feature_div">Expéditeur / Vendeur <span class="offer-display-feature-text-message">Amazon</span></div>
<img id="landingImage" src="https://m.media-amazon.com/images/I/abc.jpg">"""
)


class TestV7(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.patch = patch.object(e, "DATA", Path(tmp.name))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_extension_scope(self):
        import json

        db = e.workspace_dir(CFG) / "Default"
        self.assertEqual(e.seller_status(CFG), "未检测到")
        manifest = db / "Extensions" / e.SELLER_ID / "5.0.7_0" / "manifest.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text("{}")
        for disabled, want in [([], "已安装 5.0.7"), ([1], "已停用")]:
            (db / "Secure Preferences").write_text(
                json.dumps(
                    {
                        "extensions": {
                            "settings": {
                                e.SELLER_ID: {
                                    "path": "5.0.7_0",
                                    "disable_reasons": disabled,
                                }
                            }
                        }
                    }
                )
            )
            self.assertEqual(e.seller_status(CFG), want)
        self.assertEqual(e.seller_status(dict(CFG, zip="75001")), "未检测到")
        self.assertEqual(e.seller_status(dict(CFG, profile="工作区 2")), "未检测到")
        with self.assertRaises(ValueError):
            e.workspace_dir(dict(CFG, profile="Profile 1"))

    def test_guards(self):
        for s, code, host in [
            (HOME, 503, "fr"),
            (HOME, 200, "it"),
            (HOME.replace("93120", "75001"), 200, "fr"),
            (HOME + '<input id="captchacharacters">', 200, "fr"),
        ]:
            with self.assertRaises(ValueError):
                e.verify(e.Selector(s), "https://www.amazon." + host, code, CFG)

    def test_filters(self):
        for before, after, state in [
            ("Test", "Test", "合格"),
            ("En stock", "Il ne reste que 2 en stock", "库存不符"),
            ("demain", "31 décembre", "时效不符"),
            ("€", "$", "待核实"),
            ("Amazon", "Other", "发货方不符"),
            ("29,90", "1000,01", "价格不符"),
            (A, "B077BDWKPA", "变体未确认"),
        ]:
            self.assertEqual(
                e.detail(
                    e.Selector(ITEM.replace(before, after)), A, CFG, date(2026, 12, 25)
                )[0],
                state,
            )

    def test_queue(self):
        with closing(e.database()) as c, c:
            self.assertEqual(e.push(c, AREA, "商品", [A, A]), 1)
            self.assertEqual(e.push(c, AREA, "商品", [A]), 0)
            self.assertEqual(e.push(c, "fr-75001", "商品", [A]), 1)
        with closing(e.database()) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 2)

    def test_page_limit_and_drain(self):

        with closing(e.database()) as db, db:
            e.push(db, AREA, "搜索", [f"query{x}" for x in range(10)])
        visits = []

        def visit(url):
            visits.append(url)
            return e.Selector(ITEM if "/dp/" in url else SEARCH)

        stop = threading.Event()
        with patch.object(e, "browser", return_value=nullcontext(visit)):
            config = dict(CFG, limit=5, interval=0, mode="只搜索")
            self.assertIn("上限", e.run(config, stop, lambda _: None))
            self.assertEqual(len(visits), 5)
            config.update(limit=0, mode="搜索和详情")
            stop.set()
            self.assertIn("暂停", e.run(config, stop, lambda _: None))
            self.assertEqual(len(visits), 5)
            stop.clear()
            self.assertIn("已完成", e.run(config, stop, lambda _: None))
            self.assertEqual(len(visits), 11)
            self.assertIn("/dp/", visits[5])
        with closing(e.database()) as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM tasks WHERE state='待处理'"
                ).fetchone()[0],
                0,
            )

    def test_empty_and_unknown_continue(self):
        from unittest.mock import Mock

        cfg = dict(
            CFG, mode=e.lean.MODE, seller_assist=True, interval=0, limit=0, pages=0
        )
        with closing(e.database(True)) as db, db:
            e.push(
                db,
                AREA,
                "搜索",
                ["Jimmy aspirateur eau et poussière 800W", "empty", "blank", "next"],
            )
        pages = iter(
            [
                HOME
                + '<h1>0 résultats pour « Jimmy »</h1><a class="s-pagination-next" href="/s?page=2">Next</a>',
                HOME + '<div class="s-no-results-result">--</div>',
                HOME,
                SEARCH,
            ]
        )
        tab = Mock()
        tab.content.return_value = HOME

        def fetch(tab, url, cfg):
            tab.url = url
            return e.Selector(next(pages))

        stop = Mock()
        stop.is_set.return_value = stop.wait.return_value = False
        with (
            patch.object(e, "seller_status", return_value="已安装 5"),
            patch.object(e, "workspace", return_value=nullcontext(tab)),
            patch.object(e, "locate"),
            patch.object(e, "fetch", side_effect=fetch) as reads,
            patch.object(e.lean, "scan", return_value=(e.Selector(SEARCH), {})) as scan,
        ):
            self.assertIn("已完成", e.run(cfg, stop, lambda _: None))
            self.assertIn("没有待处理", e.run(cfg, stop, lambda _: None))
            self.assertEqual(reads.call_count, 4)
            scan.assert_called_once()
            tab.content.assert_called_once()
            stop.wait.assert_any_call(3)
        with closing(e.database(True)) as db:
            self.assertEqual(
                [r[0] for r in db.execute("SELECT state FROM tasks ORDER BY rowid")],
                ["无结果", "无结果", "待复查", "已搜索"],
            )

    def test_empty_delayed_and_blocked(self):
        from unittest.mock import Mock

        url = "https://www.amazon.fr/s?k=test"
        tab = Mock(url=url)
        cfg = dict(CFG, seller_assist=False)
        stop = Mock()
        stop.wait.return_value = False
        with patch.object(e, "fetch", return_value=e.Selector(HOME)):
            tab.content.return_value = SEARCH
            doc, _ = e.search_results(tab, url, cfg, print, stop)
            self.assertEqual(e.search_ids(doc), [A])
            tab.content.return_value = (
                HOME + '<form action="/errors/validateCaptcha"></form>'
            )
            with self.assertRaises(e.SiteNotice):
                e.search_results(tab, url, cfg, print, stop)
            tab.content.return_value = HOME
            tab.url = "https://www.amazon.fr/ap/signin"
            with self.assertRaises(e.SiteNotice):
                e.search_results(tab, url, cfg, print, stop)
        for msg in [
            "Aucun résultat pour",
            "Pas de résultats",
            "Keine Ergebnisse",
            "Nessun risultato",
            "Sin resultados",
            "No results",
        ]:
            self.assertTrue(e.empty_search(e.Selector(f"<h2>{msg}</h2>")))

    def test_recovery(self):
        from unittest.mock import Mock
        from playwright.sync_api import TimeoutError as PWTimeout

        cfg = dict(CFG, mode=e.lean.MODE, seller_assist=False, limit=1, interval=15)
        with closing(e.database(True)) as db, db:
            e.push(db, AREA, "搜索", ["one", "two"])
        visit = Mock(
            side_effect=[
                PWTimeout("slow"),
                e.lean.PluginUnavailable("loading"),
                (e.Selector(SEARCH), None),
            ]
        )
        stop = Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        with patch.object(
            e, "browser", side_effect=lambda *args: nullcontext(visit)
        ) as factory:
            self.assertIn("上限", e.run(cfg, stop, lambda _: None))
            self.assertEqual(factory.call_count, 2)
            self.assertEqual(visit.call_count, 3)
            self.assertEqual(len(set(str(c) for c in visit.call_args_list)), 1)
            stop.wait.assert_any_call(15)
            stop.wait.assert_any_call(30)
        with closing(e.database(True)) as db:
            self.assertEqual(
                db.execute(
                    "select count(*) from tasks where state='已收录'"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                db.execute(
                    "select count(*) from tasks where state='待处理'"
                ).fetchone()[0],
                1,
            )

    def test_recovery_pause_and_guards(self):
        from unittest.mock import Mock

        cfg = dict(CFG, mode="只搜索", interval=0)
        with closing(e.database()) as db, db:
            e.push(db, AREA, "搜索", ["one"])
        for exc in (
            e.SiteNotice("captcha"),
            ValueError("HTTP 429"),
            ValueError("HTTP 403"),
        ):
            visit = Mock(side_effect=exc)
            with (
                patch.object(e, "browser", return_value=nullcontext(visit)),
                self.assertRaises(ValueError),
            ):
                e.run(cfg, threading.Event(), lambda _: None)
            visit.assert_called_once()
            with closing(e.protection.connect(e.DATA)) as db:
                with db:
                    db.execute("DELETE FROM protection")
        stop = threading.Event()
        visit = Mock(side_effect=e.TemporaryFailure("timeout"))
        with patch.object(e, "browser", return_value=nullcontext(visit)):
            self.assertIn(
                "暂停",
                e.run(cfg, stop, lambda m: stop.set() if "自动恢复" in m else None),
            )
            visit.assert_called_once()
            with closing(e.protection.connect(e.DATA)) as db, db:
                self.assertGreater(
                    e.protection.remaining(e.protection.state(db, "fr")), 0
                )
                db.execute("UPDATE protection SET deadline=0")
            with self.assertRaises(e.TemporaryFailure):
                e.run(dict(cfg, auto_recover=False), threading.Event(), lambda _: None)
        with closing(e.database()) as db:
            self.assertEqual(
                db.execute("select state from tasks").fetchone()[0], "待处理"
            )

    def test_breaker_retains_queue(self):
        from unittest.mock import Mock

        cfg = dict(CFG, mode="只搜索", interval=0, limit=0)
        with closing(e.database()) as db, db:
            e.push(db, AREA, "搜索", ["one", "two"])
        visit = Mock(side_effect=ConnectionResetError("reset"))
        stop = Mock()
        stop.is_set.return_value = stop.wait.return_value = False
        with (
            patch.object(e, "browser", side_effect=lambda *x: nullcontext(visit)),
            self.assertRaisesRegex(ValueError, "人工确认"),
        ):
            e.run(cfg, stop, lambda _: None)
        self.assertEqual(visit.call_count, 4)
        self.assertEqual([c.args[0] for c in stop.wait.call_args_list], [10, 30, 900])
        with closing(e.database()) as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM tasks WHERE state='待处理'"
                ).fetchone()[0],
                2,
            )

    def test_503_wait(self):
        from unittest.mock import Mock
        from playwright.sync_api import TimeoutError as PWTimeout
        from email.utils import formatdate

        url = "https://www.amazon.fr/s?page=2"
        tab = Mock(url=url)
        tab.goto.return_value.status = 503
        tab.goto.return_value.headers = {"retry-after": "240"}
        tab.content.return_value = "<html><title>Service Unavailable</title></html>"
        with self.assertRaises(e.ServiceUnavailable) as caught:
            e.fetch(tab, url, CFG)
        self.assertEqual(caught.exception.delay, 240)
        with patch.object(e.time, "time", return_value=1000):
            self.assertEqual(
                e.ServiceUnavailable(formatdate(1300, usegmt=True)).delay, 300
            )
        stop = Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        visit = Mock(side_effect=[PWTimeout("40000ms"), caught.exception, "ok"])
        with (
            patch.object(e, "browser", return_value=nullcontext(visit)) as factory,
            e.ExitStack() as stack,
        ):
            session = e.CollectorSession(stack, dict(CFG, interval=15), "", stop, print)
            self.assertEqual(session.read(url), "ok")
            factory.assert_called_once()
            stop.wait.assert_any_call(15)
            stop.wait.assert_any_call(240)
        for body in (
            "<title>Robot Check</title>",
            "<p>automated access</p>",
            '<form action="/errors/validateCaptcha"></form>',
        ):
            tab.content.return_value = body
            with self.assertRaises(e.SiteNotice):
                e.fetch(tab, url, CFG)
        for status in (403, 429):
            tab.goto.return_value.status = status
            with self.assertRaises(ValueError) as exc:
                e.fetch(tab, url, CFG)
            self.assertIsNone(e.recovery_kind(exc.exception))

    def test_503_exhaustion(self):
        from unittest.mock import Mock

        stop = Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        with closing(e.database()) as db, db:
            e.push(db, AREA, "搜索", ["one", "two"])
        visit = Mock(side_effect=e.ServiceUnavailable(None))
        with (
            patch.object(e, "browser", return_value=nullcontext(visit)),
            self.assertRaisesRegex(ValueError, "服务持续不可用"),
        ):
            e.run(CFG, stop, lambda _: None)
        self.assertEqual(visit.call_count, 4)
        for wait in (60, 180, 900):
            stop.wait.assert_any_call(wait)
        with closing(e.database()) as db:
            self.assertEqual(
                db.execute(
                    "select count(*) from tasks where state='待处理'"
                ).fetchone()[0],
                2,
            )

    def test_err_failed_page_two(self):
        from playwright.sync_api import Error

        self.assertIsNone(e.recovery_kind(Error("net::ERR_BLOCKED_BY_CLIENT")))
        self.assertIsNone(e.recovery_kind(Error("net::ERR_FAILED_OTHER")))
        self.assertEqual(
            e.recovery_kind(Error("net::ERR_FAILED at https://www.amazon.fr/s?page=2")),
            "retry",
        )
        cfg = dict(
            CFG, mode=e.lean.MODE, seller_assist=False, interval=0, wait=0, limit=2
        )
        with closing(e.database(True)) as db, db:
            e.push(db, AREA, "搜索", ["Edifier convertisseur audio DAC USB"])
        with sync_playwright() as pw:
            typ = type(pw.chromium)
            original = typ.launch_persistent_context
        visits = []
        logs = []

        def launch(browser, *args, **kwargs):
            kwargs["headless"] = True
            ctx = original(browser, *args, **kwargs)

            def respond(route):
                u = e.urlsplit(route.request.url)
                html = HOME
                if u.path == "/s":
                    n = int(e.parse_qs(u.query)["page"][0])
                    visits.append(n)
                    if n == 2 and visits.count(2) <= 2:
                        return route.abort("failed")
                    html = (
                        SEARCH
                        + '<a class="s-pagination-next" href="/s?page=2">Next</a>'
                        if n == 1
                        else SEARCH.replace(A, "B012345678")
                    )
                route.fulfill(status=200, content_type="text/html", body=html)

            ctx.route("**/*", respond)
            return ctx

        with (
            patch.object(typ, "launch_persistent_context", launch),
            patch.object(e, "RETRY_DELAYS", (0, 0, 0)),
        ):
            self.assertIn("上限", e.run(cfg, threading.Event(), logs.append))
        self.assertEqual(visits, [1, 2, 2, 2])
        self.assertEqual(sum("ERR_FAILED" in line for line in logs), 2)
        self.assertTrue(any("重启独立 Chrome" in line for line in logs))
        with closing(e.database(True)) as db:
            self.assertEqual(
                db.execute(
                    "select count(*) from tasks where state='已收录'"
                ).fetchone()[0],
                2,
            )
            self.assertEqual(
                db.execute(
                    "select count(*) from tasks where state='已搜索'"
                ).fetchone()[0],
                2,
            )

    def test_chrome_restart(self):
        cfg = dict(CFG, mode=e.lean.MODE, seller_assist=False, interval=0, wait=0)
        with closing(e.database(True)) as db, db:
            e.push(db, AREA, "搜索", ["one"])
        with sync_playwright() as pw:
            typ = type(pw.chromium)
            original = typ.launch_persistent_context
        paths = []

        def launch(browser, *args, **kwargs):
            paths.append(args[0])
            kwargs["headless"] = True
            ctx = original(browser, *args, **kwargs)
            ctx.route(
                "**/*",
                lambda route: route.fulfill(
                    status=200,
                    content_type="text/html",
                    body=HOME if e.urlsplit(route.request.url).path == "/" else SEARCH,
                ),
            )
            return ctx

        fetch = e.fetch

        def interrupt(tab, url, cfg, home=False):
            if not home and len(paths) == 1:
                tab.context.close()
            return fetch(tab, url, cfg, home)

        with (
            patch.object(typ, "launch_persistent_context", launch),
            patch.object(e, "fetch", interrupt),
            patch.object(e, "RETRY_DELAYS", (0, 0, 0)),
        ):
            self.assertIn("已完成", e.run(cfg, threading.Event(), lambda _: None))
        self.assertEqual(paths, [str(e.workspace_dir(cfg))] * 2)
        with closing(e.database(True)) as db:
            self.assertEqual(
                db.execute(
                    "select count(*) from tasks where state='已收录'"
                ).fetchone()[0],
                1,
            )

    def test_paging_chrome(self):
        cfg = dict(
            CFG,
            mode=e.lean.MODE,
            interval=0,
            wait=0,
            limit=1,
            pages=0,
            seller_assist=False,
            free_fr=True,
            bestsellers=True,
        )
        with closing(e.database(True)) as db, db:
            e.push(db, AREA, "搜索", ["alpha", "beta"])
        with sync_playwright() as pw:
            typ = type(pw.chromium)
            original = typ.launch_persistent_context
        visits = []

        def launch(browser, *args, **kwargs):
            kwargs["headless"] = True
            ctx = original(browser, *args, **kwargs)

            def respond(route):
                u = e.urlsplit(route.request.url)
                html = HOME
                if u.path.startswith("/s"):
                    q = e.parse_qs(u.query)
                    key = q["k"][0]
                    n = int(q["page"][0])
                    visits.append((key, n, q))
                    html = SEARCH + f'<span class="s-pagination-selected">{n}</span>'
                    if key == "alpha" and n < 3:
                        css = "s-pagination-next" if n == 1 else "s-pagination-item"
                        html += f'<div class="s-pagination-strip"><a class="{css}" href="/s/ref=sr_pg_{n + 1}?page={n + 1}&amp;k=alpha&amp;pageToken=ab%2B{n}&amp;qid=111">Suivant</a></div>'
                    else:
                        html += '<span class="s-pagination-next s-pagination-disabled">Suivant</span>'
                route.fulfill(status=200, content_type="text/html", body=html)

            ctx.route("**/*", respond)
            return ctx

        messages = []
        with patch.object(typ, "launch_persistent_context", launch):
            self.assertIn("上限", e.run(cfg, threading.Event(), messages.append))
            self.assertIn(
                "已完成", e.run(dict(cfg, limit=0), threading.Event(), messages.append)
            )
        self.assertEqual(
            [(k, n) for k, n, _ in visits],
            [("alpha", 1), ("alpha", 2), ("alpha", 3), ("beta", 1)],
        )
        self.assertEqual(visits[1][2]["pageToken"], ["ab+1"])
        self.assertEqual(visits[2][2]["pageToken"], ["ab+2"])
        self.assertTrue(
            all(q["s"] == [e.BEST] and q["rh"] == [e.FREE_FR] for _, _, q in visits)
        )
        self.assertIn("翻页 · 已到末页", messages)

    def test_wrong_page_and_cap(self):
        from unittest.mock import Mock

        url = "https://www.amazon.fr/s?k=a&page=2"
        tab = Mock(url=url)
        doc = e.Selector(SEARCH + '<span class="s-pagination-selected">1</span>')
        with (
            patch.object(e, "fetch", return_value=doc),
            self.assertRaisesRegex(e.TemporaryFailure, "实际显示第 1 页"),
        ):
            e.search_results(tab, url, CFG, print, threading.Event())
        with closing(e.database(True)) as db, db:
            e.push(db, AREA, "搜索", ["a"], page=2)
        with patch.object(e, "browser", side_effect=AssertionError):
            msg = e.run(dict(CFG, mode=e.lean.MODE, pages=1), threading.Event(), print)
            self.assertIn("超过每词页数上限", msg)

    def test_ip_probe(self):
        from unittest.mock import Mock
        import exit_ip as ip

        for value in ["192.168.1.10", "100.123.108.1", "::1", "169.254.4.3", "<html>"]:
            with self.assertRaises(ValueError):
                ip.parse_ip(value)
        tab = Mock()
        page = tab.context.new_page.return_value
        page.goto.side_effect = [
            Mock(status=200, url="https://" + h + "/", text=Mock(return_value=value))
            for h, value in zip(ip.PROBES, ["8.8.8.8", "1.1.1.1"])
        ]
        amazon = {"www.amazon.fr": {("a",)}}
        with patch.object(
            ip,
            "routes",
            side_effect=[amazon, {ip.PROBES[0]: {("b",)}}, {ip.PROBES[1]: {("a",)}}],
        ):
            result = ip.measure(tab, "fr")
        self.assertEqual(result["state"], "同线路参考")
        self.assertEqual(result["ip"], "1.1.1.1")
        page.close.assert_called_once()
        self.assertEqual(ip.assessment({("a",), ("b",)}, {("b",)}), "线路未核实")
        self.assertEqual(ip.assessment({("a",)}, {("b",)}), "分流不同")
        self.assertEqual(ip.assessment(set(), set()), "线路未核实")
        page.goto.side_effect = TimeoutError()
        with patch.object(ip, "routes", return_value={}):
            self.assertEqual(ip.measure(tab, "fr")["state"], "检测失败")
        self.assertEqual(page.close.call_count, 2)

    def test_amazon_node(self):
        import exit_ip as ip
        from unittest.mock import Mock

        self.assertEqual(ip.node_name(set()), "未获取")
        self.assertEqual(ip.node_name({("DIRECT", "规则")}), "直连 (DIRECT)")
        self.assertEqual(ip.node_name({("A",), ("B",)}), "多个节点")
        tab = Mock()
        page = tab.context.new_page.return_value
        page.goto.return_value = Mock(
            status=200, url="https://api.ipify.org/", text=Mock(return_value="8.8.8.8")
        )
        routes = {
            "www.amazon.fr": {("巴黎 01", "自动选择", "代理")},
            ip.PROBES[0]: {("B",)},
        }
        with patch.object(ip, "routes", return_value=routes):
            result = ip.measure(tab, "fr")
            self.assertEqual(result["state"], "分流不同")
            self.assertEqual(result["node"], "巴黎 01")
            self.assertEqual(result["chains"], ["代理 → 自动选择 → 巴黎 01"])
            page.goto.side_effect = TimeoutError()
            self.assertEqual(ip.measure(tab, "fr")["node"], "巴黎 01")

    def test_ip_schedule(self):
        from unittest.mock import Mock

        event = threading.Event()
        stop = threading.Event()
        cfg = dict(CFG, _ip_request=event, _ip_output=Mock(), auto_ip=False)
        with patch.object(e.exit_ip, "measure", return_value={}) as probe:
            e.maybe_ip(None, cfg, stop, True)
            probe.assert_not_called()
            event.set()
            e.maybe_ip(None, cfg, stop)
            self.assertFalse(event.is_set())
            cfg["auto_ip"] = True
            e.maybe_ip(None, cfg, stop)
            probe.assert_called_once()
            cfg["_ip_at"] -= 901
            e.maybe_ip(None, cfg, stop)
            self.assertEqual(probe.call_count, 2)
            stop.set()
            e.maybe_ip(None, cfg, stop, True)
            self.assertEqual(probe.call_count, 2)

    def test_keyword_paging(self):
        from urllib.parse import parse_qs, urlsplit

        with closing(e.database()) as db, db:
            e.push(db, AREA, "搜索", ["alpha", "beta"])
        visits = []

        def visit(url):
            query = parse_qs(urlsplit(url).query)
            key = query["k"][0]
            page = int(query["page"][0])
            visits.append((key, page))
            self.assertLessEqual(page, 3)
            if key == "alpha" and page == 3:
                return e.Selector(SEARCH)
            state = 'aria-disabled="true"' if key == "beta" and page == 2 else ""
            return e.Selector(
                SEARCH
                + f'<a class="s-pagination-next" {state} href="/s?k={key}&amp;page={page + 1}&amp;marker=1">Suivant</a>'
            )

        stop = threading.Event()
        cfg = dict(CFG, mode="只搜索", pages=0, limit=2, interval=0)
        with patch.object(e, "browser", return_value=nullcontext(visit)):
            self.assertIn("上限", e.run(cfg, stop, lambda _: None))
            self.assertEqual(visits, [("alpha", 1), ("alpha", 2)])
            cfg["limit"] = 0
            self.assertIn("已完成", e.run(cfg, stop, lambda _: None))
            self.assertEqual(
                visits,
                [("alpha", 1), ("alpha", 2), ("alpha", 3), ("beta", 1), ("beta", 2)],
            )
            with closing(e.database()) as db, db:
                e.push(db, AREA, "搜索", ["fixed"])
            self.assertIn("已完成", e.run(dict(cfg, pages=1), stop, lambda _: None))
            self.assertEqual(visits[5:], [("fixed", 1)])
        for target in ["/s?page=1", "https://example.com/s?page=2", "#", "/s?page=3"]:
            doc = e.Selector(f'<a class="s-pagination-next" href="{target}">next</a>')
            self.assertIsNone(e.next_search_path(doc, "fr", 1))

    def test_manual_window_and_verification(self):
        with closing(e.database()) as c, c:
            e.push(c, AREA, "搜索", ["offline"])
        with sync_playwright() as pw:
            typ = type(pw.chromium)
            original = typ.launch_persistent_context
        calls = []
        paths = []
        stop = threading.Event()
        notes = []

        def record(message):
            notes.append(message)
            if message.startswith(("独立工作区已打开", "等待查看")):
                stop.set()

        def launch(browser, *args, **kwargs):
            paths.append(args[0])
            kwargs["headless"] = True
            ctx = original(browser, *args, **kwargs)

            def respond(route):
                if route.request.is_navigation_request():
                    calls.append(route.request.url)
                route.fulfill(
                    status=200,
                    content_type="text/html",
                    body='<title>Robot Check</title><input id="captchacharacters">',
                )

            ctx.route("**/*", respond)
            return ctx

        with patch.object(typ, "launch_persistent_context", launch):
            e.preview(CFG, stop, record)
            self.assertTrue(stop.is_set())
            stop.clear()
            with closing(e.protection.connect(e.DATA)) as db:
                guard = e.protection.Guard(db, "fr")
                self.assertTrue(guard.row["manual"])
                guard.acknowledge()
            with self.assertRaisesRegex(e.SiteNotice, "站点首页.*人工验证"):
                e.run(CFG, stop, record)
        self.assertTrue(stop.is_set())
        self.assertEqual(paths[0], paths[1])
        self.assertEqual(calls, ["https://www.amazon.fr/"] * 2)
        with closing(e.database()) as c:
            self.assertEqual(
                c.execute("SELECT state FROM tasks").fetchone()[0], "待处理"
            )

    def test_preview_postcode_and_sandbox(self):
        from contextlib import contextmanager

        @contextmanager
        def offline(cfg):
            with orig(cfg) as tab:
                tab.goto("chrome://version")
                args = tab.locator("#command_line").inner_text(timeout=4000)
                self.assertIn("--user-data-dir", args)
                self.assertNotIn("--no-sandbox", args)
                self.assertNotIn("--disable-extensions", args.split())
                tab.goto("chrome://extensions/")
                self.assertTrue(tab.url.startswith("chrome://extensions/"))
                html = """<span id="glow-ingress-line2">Japon</span>
                <button id="nav-global-location-popover-link">Location</button>
                <input id="GLUXZipUpdateInput">
                <div id="GLUXZipUpdate"><input type="button" value="OK" onclick="document.getElementById('glow-ingress-line2').innerText=document.getElementById('GLUXZipUpdateInput').value"></div>"""
                tab.context.route(
                    "**/*",
                    lambda r: r.fulfill(
                        status=200, content_type="text/html", body=html
                    ),
                )
                yield tab

        orig = e.workspace
        stop = threading.Event()

        def logger(message):
            if message.startswith("已核对配送邮编 93120"):
                stop.set()

        with patch.object(e, "workspace", offline), patch.object(e, "hold_tab"):
            e.preview(CFG, stop, logger)
        self.assertTrue(stop.is_set())

    def test_adaptive_chrome_visible(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=str(e.CHROME), headless=True, chromium_sandbox=True
            )
            try:
                tab = browser.new_page(viewport={"width": 1100, "height": 700})
                body = HOME + "".join(
                    f'<div style="height:210px" data-component-type="s-search-result" data-asin="B{i:09}"><div class="quick-view-ext"><span class="font-weight-b">B{i:09}</span><span class="offers-button"></span></div></div>'
                    for i in range(12)
                )
                tab.route(
                    "**/*",
                    lambda route: route.fulfill(content_type="text/html", body=body),
                )
                tab.goto("https://www.amazon.fr/s?k=offline")
                waits = []

                class Clock:
                    def wait(self, seconds):
                        waits.append(seconds)
                        if len(waits) == 2:
                            tab.evaluate(
                                """()=>document.querySelectorAll('.offers-button').forEach((b,i)=>{if(i<11)b.textContent='FBA'})"""
                            )
                        return False

                    def is_set(self):
                        return False

                _, items = e.lean.scan(
                    tab, e.Selector(tab.content()), CFG, lambda _: None, Clock()
                )
                self.assertEqual(e.lean.coverage(items), 11)
                self.assertEqual(waits[:3], [1.2, 0.9, 1.2])
                self.assertGreater(tab.evaluate("window.scrollY"), 0)
            finally:
                browser.close()

    def test_adaptive_timing(self):
        from unittest.mock import Mock

        def html(n):
            return HOME + "".join(
                f'<div data-component-type="s-search-result" data-asin="B{i:09}"><div class="quick-view-ext"><span class="font-weight-b">B{i:09}</span><span class="offers-button">{("FBA" if i < n else "")}</span></div></div>'
                for i in range(10)
            )

        for n, extra in [(8, 0), (5, 5), (2, 10), (1, 30)]:
            tab = Mock(url="https://www.amazon.fr/s?k=x")
            tab.content.return_value = html(n)
            tab.evaluate.side_effect = lambda script, *args: (
                n >= 8 if "const visible" in script else -1
            )
            stop = Mock()
            stop.wait.return_value = stop.is_set.return_value = False
            _, items = e.lean.scan(tab, e.Selector(html(n)), CFG, lambda _: None, stop)
            self.assertEqual(e.lean.coverage(items), n)
            self.assertAlmostEqual(
                sum(x.args[0] for x in stop.wait.call_args_list),
                (1.2 if n >= 8 else 4.5) + 2 + extra,
            )
        tab.content.side_effect = [html(1), html(1), html(9)]
        _, items = e.lean.scan(tab, e.Selector(html(1)), CFG, lambda _: None, stop)
        self.assertEqual(e.lean.coverage(items), 9)
        self.assertEqual(e.lean.extra_seconds(dict(list(items.items())[:4])), 0)
        self.assertFalse(e.lean.confirmed(dict(mode="AMZ", conflict=True)))

    def test_low_delivery_restart(self):
        from unittest.mock import Mock

        cfg = dict(CFG, mode=e.lean.MODE, limit=4, interval=0, days=0, pages=0)
        with closing(e.database(True)) as db, db:
            e.push(db, AREA, "搜索", ["one", "two"])

        def result(n, page):
            doc = e.Selector(
                SEARCH
                + (
                    f'<a class="s-pagination-next" href="/s?page={page + 1}">Next</a>'
                    if page < 3
                    else ""
                )
            )
            cards = {
                f"B{i:09}": dict(
                    mode="FBA" if i < n else "",
                    stock="",
                    title="item",
                    price=3000,
                    conflict=False,
                )
                for i in range(10)
            }
            return doc, cards

        visit = Mock(
            side_effect=[result(1, i) for i in (1, 1, 2, 2, 3, 3)] + [result(8, 1)]
        )
        notes = []
        with (
            patch.object(
                e, "browser", side_effect=lambda *args: nullcontext(visit)
            ) as opened,
            patch.object(e, "seller_status", return_value="已安装 5") as status,
        ):
            e.run(cfg, threading.Event(), notes.append)
        self.assertEqual(
            (visit.call_count, opened.call_count, status.call_count), (7, 2, 2)
        )
        with closing(e.database(True)) as db:
            self.assertEqual(
                [
                    r[0]
                    for r in db.execute(
                        "select state from tasks where kind='搜索' and key='one' order by page"
                    )
                ],
                ["待复查"] * 3,
            )
            self.assertEqual(
                db.execute("select count(*) from tasks where state='合格'").fetchone()[
                    0
                ],
                8,
            )
            self.assertEqual(
                db.execute(
                    "select count(*) from tasks where source='one' and state='合格'"
                ).fetchone()[0],
                1,
            )
        _, merged = e.lean.reconcile(result(1, 1), result(9, 1))
        self.assertEqual(e.lean.coverage(merged), 9)
        _, new = result(9, 1)
        new["B000000000"]["mode"] = "FBM"
        _, conflict = e.lean.reconcile(result(1, 1), (None, new))
        self.assertTrue(conflict["B000000000"]["conflict"])

    def test_plugin_without_delivery(self):
        from unittest.mock import Mock

        tab = Mock(url="https://www.amazon.fr/s?k=test")
        tab.evaluate.return_value = -1
        stop = Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        html = SEARCH.replace(
            "</div>",
            f'<div class="quick-view-ext"><span class="font-weight-b">{A}</span></div></div>',
        ) + SEARCH.replace(A, "B012345678")
        tab.content.return_value = html
        _, items = e.lean.scan(tab, e.Selector(html), CFG, print, stop)
        self.assertEqual(stop.wait.call_count, 2)
        self.assertEqual(e.lean.decision(items[A], CFG, date.today()), "配送未确认")
        tab.content.return_value = SEARCH
        with (
            patch.object(e.lean.time, "monotonic", side_effect=[0, 13]),
            self.assertRaisesRegex(ValueError, "未匹配"),
        ):
            e.lean.scan(tab, e.Selector(SEARCH), CFG, print, stop)

    def test_direct(self):
        cfg = dict(CFG, mode=e.lean.MODE, free_fr=True, bestsellers=True, interval=0)
        with closing(e.database(True)) as db, db:
            e.push(db, AREA, "搜索", ["robot piscine"])
        with patch.object(e, "browser", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "卖家精灵"):
                e.run(cfg, threading.Event(), print)
        cfg.update(seller_assist=False)
        seen = []

        def fetch(tab, url, cfg):
            tab.url = url
            seen.append(e.parse_qs(e.urlsplit(url).query))
            extra = (
                '<a class="s-pagination-next" href="/s?page=2">Next</a>'
                if len(seen) == 1
                else SEARCH.replace(A, "B012345678")
            )
            return e.Selector(SEARCH + SEARCH + extra)

        with (
            patch.object(e, "workspace", return_value=nullcontext(threading.Event())),
            patch.object(e, "locate"),
            patch.object(e, "fetch", side_effect=fetch),
            patch.object(e, "seller_status", side_effect=AssertionError),
            patch.object(e.lean, "scan", side_effect=AssertionError),
            patch.object(e.lean, "decision", side_effect=AssertionError),
        ):
            e.run(cfg, threading.Event(), lambda _: None)
        self.assertEqual([d["page"] for d in seen], [["1"], ["2"]])
        for d in seen:
            self.assertEqual(d["rh"], [e.FREE_FR])
            self.assertEqual(d["s"], [e.BEST])
        with closing(e.database(True)) as db:
            self.assertEqual(
                db.execute(
                    "select count(*) from tasks where state='已收录'"
                ).fetchone()[0],
                2,
            )
            for assist, n in ((True, 1), (False, 3)):
                path = e.DATA / "test.xlsx"
                e.lean.export_ids(db, AREA, path, assist)
                self.assertEqual(e.load_workbook(path).active.max_row, n)
        for free in (True, False):
            for sort in (True, False):
                url = e.search_url(
                    "https://www.amazon.fr",
                    dict(key="test", page=2),
                    dict(cfg, free_fr=free, bestsellers=sort),
                )
                args = e.parse_qs(e.urlsplit(url).query)
                self.assertEqual("rh" in args, free)
                self.assertEqual("s" in args, sort)

    @patch.object(e, "seller_status", return_value="已安装 5.0.7")
    def test_qualified_ids(self, status):
        import asin_search as lean

        cfg = dict(CFG, mode=lean.MODE, limit=0, interval=0)
        source = SEARCH.replace(
            "</div>",
            f"""<h2>Test Robot</h2>
        <span class="a-price"><span class="a-offscreen">29,90 €</span></span>
        <div class="quick-view-ext"><span class="font-weight-b">{A}</span><span class="offers-button">Fulfillment: AMZ</span></div>
        <div class="udm-primary-delivery-message">Livraison GRATUITE demain</div></div>""",
        )
        doc = e.Selector(source)
        x = lean.card(doc.css(lean.SEL)[0])
        base = date(2026, 12, 25)
        for edits, state in [
            ({}, "合格"),
            ({"mode": "FBA"}, "合格"),
            ({"mode": "FBM"}, "FBM"),
            ({"mode": ""}, "配送未确认"),
            ({"conflict": True}, "配送未确认"),
            ({"price": 2499}, "价格不符或未知"),
            ({"price": None}, "价格不符或未知"),
            ({"stock": "Il ne reste plus que 11 exemplaire(s) en stock."}, "库存不足"),
            ({"stock": "Actuellement indisponible"}, "库存不足"),
            ({"primary": "29 - 31 déc."}, "时效不符或未知"),
            ({"primary": "4 - 6 janv.", "secondary": "mer. 30 déc."}, "合格"),
            ({"primary": ""}, "时效不符或未知"),
        ]:
            self.assertEqual(lean.decision(dict(x, **edits), cfg, base), state)
        self.assertEqual(
            lean.decision(x, dict(cfg, exclude=["roBot"]), base), "标题不符"
        )
        self.assertEqual(lean.deadline("4 - 6 janv.", "fr", base), date(2027, 1, 6))
        with closing(e.database(True)) as db, db:
            e.push(db, AREA, "搜索", ["test1", "test2"])
        seen = []

        def visit(url):
            self.assertEqual(e.urlsplit(url).path, "/s")
            seen.append(url)
            return doc, {A: x}

        with (
            patch.object(e, "browser", return_value=nullcontext(visit)),
            patch.object(e, "detail", side_effect=AssertionError),
        ):
            e.run(cfg, threading.Event(), lambda _: None)
        self.assertEqual(len(seen), 2)
        with closing(e.database(True)) as db:
            self.assertEqual(
                db.execute(
                    "select count(*) from tasks where state='待处理'"
                ).fetchone()[0],
                0,
            )
            f = e.DATA / "asin.xlsx"
            lean.export_ids(db, AREA, f)
            w = e.load_workbook(f)
            self.assertEqual(list(w.active.values), [("ASIN",), (A,)])
            w.close()

    def test_chrome_offline(self):
        with closing(e.database()) as c, c:
            e.push(c, AREA, "搜索", ["=demo"])
        with sync_playwright() as pw:
            typ = type(pw.chromium)
            orig = typ.launch_persistent_context

            def launch(browser, *a, **kw):
                kw["headless"] = True
                ctx = orig(browser, *a, **kw)

                def respond(route):
                    path = e.urlsplit(route.request.url).path
                    route.fulfill(
                        status=200,
                        content_type="text/html; charset=utf-8",
                        body=ITEM
                        if path.startswith("/dp/")
                        else SEARCH
                        if path == "/s"
                        else HOME,
                    )

                ctx.route("**/*", respond)
                return ctx

        with patch.object(typ, "launch_persistent_context", launch):
            self.assertIn("已完成", e.run(CFG, threading.Event(), print))
        with closing(e.database()) as c:
            self.assertEqual(
                c.execute("SELECT state FROM tasks WHERE kind='商品'").fetchone()[0],
                "合格",
            )
            f = e.DATA / "sample.xlsx"
            e.export(c, AREA, f)
            book = e.load_workbook(f)
            self.assertEqual(book.worksheets[0]["A2"].value, A)
            self.assertEqual(book.worksheets[0]["D2"].value, 29.9)
            self.assertEqual(book.worksheets[2]["A2"].data_type, "s")
            book.close()
            self.assertEqual(e.readfile(f, "商品"), [A])


class ControllerTests(unittest.TestCase):
    def test_compat(self):
        import clash_local as c
        import exit_ip as ip

        hosts = ("www.amazon.fr", "api.ipify.org")
        ports = {("127.0.0.1", 9097): ""}
        data = {
            "connections": [
                {
                    "metadata": {
                        "host": "1.2.3.4",
                        "sniffHost": "www.amazon.fr:443",
                        "process": r"C:\test\Chrome.exe",
                    },
                    "chains": ["Paris", "Group"],
                }
            ]
        }
        with (
            patch.object(c, "controllers", return_value=(["old", "new"], ports)),
            patch.object(ip, "_read_pipe", side_effect=[OSError(), data]),
        ):
            self.assertEqual(ip.routes(hosts)[hosts[0]], {("Paris", "Group")})
        with (
            patch.object(c, "controllers", return_value=([], ports)),
            patch.object(c, "read_http", side_effect=[data, PermissionError("auth")]),
        ):
            self.assertEqual(ip.routes(hosts).via, "本机 HTTP")
            self.assertIn("认证失败", ip.routes(hosts).reason)
        with patch.object(c, "controllers", return_value=([], {})):
            self.assertIn("未发现", ip.routes(hosts).reason)

    def test_discovery(self):
        import clash_local as c

        cfg = [
            {
                "external-controller": "127.0.0.1:9097",
                "external-controller-pipe": c.PREFIX + "custom",
            },
            {"external-controller": "example.org:9999"},
        ]
        with (
            patch.object(c, "configs", return_value=cfg),
            patch.object(c.os, "listdir", return_value=["other", "mihomo", "custom"]),
        ):
            self.assertEqual(
                c.controllers(), (["custom", "mihomo"], {("127.0.0.1", 9097): ""})
            )
        with (
            patch.object(c, "HTTPConnection") as mock,
            patch.object(c, "verified", return_value=False),
        ):
            with self.assertRaises(PermissionError):
                c.read_http(("127.0.0.1", 9097), "test")
            mock.return_value.request.assert_not_called()

    def test_short_connection(self):
        import exit_ip as ip
        import time
        from unittest.mock import Mock

        tab = Mock()
        page = tab.context.new_page.return_value

        def visit(url, **kwargs):
            if "amazon.fr" in url:
                time.sleep(0.32)
            return Mock(status=200, url=url, text=Mock(return_value="1.1.1.1"))

        page.goto.side_effect = visit
        samples = iter([{}, {"www.amazon.fr": {("Paris",)}}])
        with patch.object(
            ip,
            "routes",
            side_effect=lambda hosts: next(samples, {"api.ipify.org": {("Paris",)}}),
        ):
            result = ip.measure(tab, "fr", True)
        self.assertEqual(result["node"], "Paris")
        self.assertEqual(result["state"], "同线路参考")
        self.assertEqual(page.goto.call_count, 2)
        tab.context.new_cdp_session.assert_called_once_with(page)
        tab.context.new_cdp_session.return_value.send.assert_any_call(
            "Network.setCacheDisabled", {"cacheDisabled": True}
        )

    def test_no_amazon_route(self):
        import exit_ip as ip
        from unittest.mock import Mock

        tab = Mock()
        page = tab.context.new_page.return_value
        page.goto.side_effect = [
            TimeoutError(),
            Mock(
                status=200,
                url="https://api.ipify.org/",
                text=Mock(return_value="1.1.1.1"),
            ),
        ]
        with patch.object(ip, "routes", return_value={"api.ipify.org": {("test",)}}):
            result = ip.measure(tab, "fr", True)
        self.assertIn("超时", result["reason"])
        self.assertEqual(result["node"], "未获取")
        self.assertEqual(result["ip"], "1.1.1.1")


if __name__ == "__main__":
    unittest.main()
