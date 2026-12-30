"""Offline smoke check for the packaged executable, using only disposable data."""

import sys
import tempfile
import traceback
from contextlib import closing
from pathlib import Path


def run(App, q):
    import engine as e
    from playwright.sync_api import sync_playwright

    report = e.DATA / "self-test.txt"
    results = []
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            sys.modules[App.__module__].DATA = e.DATA = Path(folder)
            a = App()
            a.show()
            q.processEvents()
            assert a.lean_mode() and not a.cfg.get("pool_services")
            assert a.pool_btn.isVisible()
            import threading
            from contextlib import ExitStack, nullcontext

            original_browser = e.browser
            original_delays = e.RETRY_DELAYS
            counter = []

            def test_visit(url):
                counter.append(url)
                if len(counter) < 3:
                    from playwright.sync_api import Error

                    raise Error(
                        "Page.goto: net::ERR_FAILED at https://www.amazon.fr/s?page=2"
                    )
                return "ok"

            try:
                e.browser = lambda *args: nullcontext(test_visit)
                e.RETRY_DELAYS = (0, 0, 0)
                with ExitStack() as stack:
                    session = e.CollectorSession(
                        stack,
                        {"profile": "默认", "interval": 0},
                        "",
                        threading.Event(),
                        lambda msg: None,
                    )
                    assert session.read("offline") == "ok" and len(counter) == 3
                results.append("OK   采集重试及工作区重建模拟")
            finally:
                e.browser = original_browser
                e.RETRY_DELAYS = original_delays
            assert e.ServiceUnavailable("240").delay == 240
            results.append("OK   HTTP 503 等待时间")
            assert a.cfg["adaptive_delivery"]
            for n, seconds in [(0, 30), (2, 10), (5, 5), (8, 0)]:
                assert (
                    e.lean.extra_seconds(
                        {i: {"mode": "FBM" if i < n else ""} for i in range(10)}
                    )
                    == seconds
                )
            results.append("OK   配送动态等待及复查阈值")
            import exit_ip

            assert exit_ip.assessment({("a",)}, {("b",)}) == "分流不同"
            assert exit_ip.assessment(set(), set()) == "线路未核实"
            assert a.ip_btn.isEnabled()
            results.append("OK   出口 IP 界面及分流判定")
            guard = e.protection.Guard(a.guard_db, "fr")
            guard.failure("429", 1, 1200, "HTTP 429 限流")
            a.refresh_guard()
            assert "退避等待" in a.health.text() and "429" in a.health.text()
            with closing(e.protection.connect(e.DATA)) as check:
                assert e.protection.remaining(e.protection.state(check, "fr")) > 1190
                assert e.protection.remaining(e.protection.state(check, "de")) == 0
            results.append("OK   站点保护、倒计时与退避持久化")
            a.edit.setPlainText("robot piscine")
            assert a.add()
            a.close()
            results.append("OK   界面、配置及任务队列")
            with closing(e.database(True)) as db:
                row = db.execute("SELECT rowid,* FROM tasks").fetchone()
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(
                        executable_path=str(e.CHROME),
                        chromium_sandbox=True,
                        headless=True,
                    )
                    tab = browser.new_page()
                    tab.set_content(
                        '<div data-component-type="s-search-result" data-asin="B012345678"><h2>示例</h2></div><a class="s-pagination-next" href="/s?page=2&amp;pageToken=abc">Suivant</a>'
                    )
                    doc = e.Selector(tab.content())
                    browser.close()
                results.append("OK   本机 Chrome 和 Playwright")
                cfg = {
                    "site": "fr",
                    "mode": e.lean.MODE,
                    "seller_assist": False,
                    "pages": 0,
                }
                assert e.lean.card(doc.css(e.lean.SEL)[0])["title"] == "示例"
                e.save(db, row, (doc, None), cfg)
                next_row = db.execute(
                    "SELECT * FROM tasks WHERE kind='搜索' AND page=2"
                ).fetchone()
                assert "pageToken=abc" in e.search_url(
                    "https://www.amazon.fr", next_row, cfg
                )
                results.append("OK   下一页入队和翻页参数")
                assert e.pool.pending(db, e.pool.DEFAULT, row["area"], False) == [
                    "B012345678"
                ]
                for text, expected in [
                    ("<h1>Aucun résultat pour ce terme</h1>", "无结果"),
                    ("<div>?</div>", "待复查"),
                ]:
                    e.push(db, row["area"], "搜索", [expected])
                    task = db.execute(
                        "SELECT rowid,* FROM tasks WHERE key=?", (expected,)
                    ).fetchone()
                    assert e.save(db, task, (e.Selector(text), {}), cfg)[0] == expected
                results.append("OK   无结果及待复查状态")
                out = e.DATA / "导出.xlsx"
                e.lean.export_ids(db, row["area"], out, False)
                book = e.load_workbook(out)
                assert book.active["A2"].value == "B012345678"
                book.close()
                assert e.ZoneInfo("Europe/Paris")
                results.append("OK   搜索解析、时区、ASIN 入库、待发统计及 Excel 导出")
        code = 0
    except Exception:
        results.append(traceback.format_exc())
        code = 1
    report.write_text("\n".join(results), "utf-8-sig")
    return code
