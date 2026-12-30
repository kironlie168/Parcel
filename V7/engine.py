import protection
import sys, os
import asin_search as lean
import pool_sender as pool
import exit_ip
import csv
import itertools
import json
import re
import sqlite3
import time
from contextlib import closing, ExitStack
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode, urlsplit, parse_qs, urljoin, parse_qsl
from zoneinfo import ZoneInfo

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
from scrapling.parser import Selector

FROZEN = getattr(sys, "frozen", False)
ROOT = Path(sys.executable if FROZEN else __file__).resolve().parent
DATA = (
    Path(os.environ["LOCALAPPDATA"]) / "ParcelV7" / "data" if FROZEN else ROOT / "data"
)
DATA.mkdir(parents=True, exist_ok=True)
SITES = {
    "fr": (
        "fr-FR",
        "Paris",
        "janvier février mars avril mai juin juillet août septembre octobre novembre décembre",
        "demain",
    ),
    "de": (
        "de-DE",
        "Berlin",
        "januar februar märz april mai juni juli august september oktober november dezember",
        "morgen",
    ),
    "it": (
        "it-IT",
        "Rome",
        "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre",
        "domani",
    ),
    "es": (
        "es-ES",
        "Madrid",
        "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre",
        "mañana",
    ),
}
ASIN = re.compile("[A-Z0-9]{10}")


def stamp():
    return datetime.now().isoformat(" ", timespec="seconds")


def database(asin_only=False):
    c = sqlite3.connect(
        DATA / ("asin.sqlite" if asin_only else "collector.sqlite"), timeout=8
    )
    c.row_factory = sqlite3.Row
    c.executescript("""PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS tasks(area TEXT,kind TEXT,key TEXT,page INT,source TEXT,state TEXT DEFAULT '待处理',updated TEXT,payload TEXT, PRIMARY KEY(area,kind,key,page));
    CREATE INDEX IF NOT EXISTS queue ON tasks(area,state,kind);
    CREATE TABLE IF NOT EXISTS tags(area TEXT,asin TEXT,kw TEXT,PRIMARY KEY(area,asin,kw));
    CREATE TABLE IF NOT EXISTS daily_added(area TEXT,day TEXT,n INTEGER,PRIMARY KEY(area,day));
    CREATE TABLE IF NOT EXISTS events(at TEXT,area TEXT,message TEXT);""")
    if asin_only:
        c.execute(pool.SCHEMA)
    return c


def push(c, area, kind, keys, source="手动导入", page=1):
    vals = list(dict.fromkeys(x.strip() for x in keys if x and x.strip()))
    if kind == "商品":
        vals = [x.upper() for x in vals]
        bad = next((x for x in vals if not ASIN.fullmatch(x)), None)
        if bad:
            raise ValueError("无效 ASIN：" + bad[:45])
        c.executemany(
            "INSERT OR IGNORE INTO tags VALUES(?,?,?)",
            [(area, x, source) for x in vals],
        )
    return c.executemany(
        "INSERT OR IGNORE INTO tasks(area,kind,key,page,source) VALUES(?,?,?,?,?)",
        [(area, kind, x, page, source) for x in vals],
    ).rowcount


def readfile(path, kind):
    path = Path(path)
    if path.suffix.lower() == ".txt":
        return path.read_text("utf-8-sig").splitlines()
    if path.suffix.lower() == ".xlsx":
        book = load_workbook(path, read_only=True, data_only=True)
        rows = book.worksheets[0].values
    else:
        book = path.open(encoding="utf-8-sig", newline="")
        rows = csv.reader(book)
    with closing(book):
        head = list(itertools.islice(rows, 8))
        patterns = (
            ["asin"]
            if kind == "商品"
            else ["搜索词", "关键词", "keyword", "search term"]
        )
        for pat in patterns:
            for i, row in enumerate(head):
                for j, v in enumerate(row):
                    if str(v).strip().lower().startswith(pat):
                        return [
                            str(r[j]).strip()
                            for r in itertools.chain(head[i + 1 :], rows)
                            if len(r) > j and r[j]
                        ]
        if all(len(r) == 1 for r in head):
            return [
                str(r[0]).strip() for r in itertools.chain(head, rows) if r and r[0]
            ]
        raise ValueError("请确认首张表前 8 行包含 ASIN 或搜索词列")


def txt(p, css):
    return next(
        (
            " ".join(n.get_all_text(separator=" ").split())
            for n in p.css(css)
            if n.get_all_text().strip()
        ),
        "",
    )


def euros(s):
    m = re.fullmatch(r"(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{2}))?€", "".join(s.split()))
    return int(m[1].replace(".", "")) * 100 + int(m[2] or 0) if m else None


def dates(text, site, today):
    months = SITES[site][2].split()
    text = text.casefold()
    out = []
    for k, word in enumerate(["aujourd'hui|heute|oggi|hoy", SITES[site][3]]):
        if re.search(r"\b(" + word + r")\b", text.replace("’", "'")):
            out.append(today + timedelta(days=k))
    for day, month in re.findall(
        r"\b(\d{1,2})(?:er|\.)?\s+(?:de\s+)?([a-zéûä]+)", text
    ):
        if month not in months:
            continue
        try:
            d = date(today.year, months.index(month) + 1, int(day))
            if d < today:
                d = d.replace(year=d.year + 1)
            out.append(d)
        except ValueError:
            pass
    return out


def detail(p, a, cfg, today):
    if {n.attrib["value"] for n in p.css("input#ASIN[value]") if n.attrib["value"]} != {
        a
    }:
        return "变体未确认", {}
    raw = next(
        (
            txt(p, s)
            for s in [
                "#corePriceDisplay_desktop_feature_div .priceToPay .a-offscreen",
                "#corePrice_feature_div .a-price:not(.a-text-price) .a-offscreen",
                "#priceblock_ourprice",
                "#priceblock_dealprice",
            ]
            if txt(p, s)
        ),
        "",
    )
    price = euros(raw)
    title = txt(p, "#productTitle")
    stock = txt(p, "#availability")
    seller = txt(
        p, "#merchantInfoFeature_feature_div .offer-display-feature-text-message"
    )
    ship = txt(
        p, "#fulfillerInfoFeature_feature_div .offer-display-feature-text-message"
    )
    if re.search(
        r"expéditeur\s*/\s*vendeur|ships from\s*/\s*sold by|versand und verkauf|venduto e spedito|vendido y enviado",
        txt(p, "#merchantInfoFeature_feature_div"),
        re.I,
    ):
        ship = seller
    delivery = txt(p, "#deliveryBlockMessage") or txt(p, "#mir-layout-DELIVERY_BLOCK")
    options = [
        n.attrib["data-csa-c-delivery-time"]
        for n in p.css("#deliveryBlockMessage [data-csa-c-delivery-time]")
    ]
    eta = list(
        dict.fromkeys(
            d for opt in options or [delivery] for d in dates(opt, cfg["site"], today)
        )
    )
    imgs = {}
    for n in list(p.css("#landingImage,#imgBlkFront")) + list(
        p.css("#altImages li.imageThumbnail img")
    ):
        u = n.attrib.get("data-old-hires")
        if not u:
            try:
                links = json.loads(n.attrib.get("data-a-dynamic-image", "{}"))
                u = max(links, key=lambda k: links[k][0])
            except (KeyError, TypeError, ValueError, IndexError):
                u = n.attrib.get("src", "")
        if "play-button" not in u and re.match(
            r"https://[\w.-]+\.(media-amazon\.com|ssl-images-amazon\.com)/images/I/", u
        ):
            imgs.setdefault(u.split("/I/")[1].split(".")[0], u)
    item = dict(
        title=title,
        eur=None if price is None else price / 100,
        raw=raw,
        stock=stock,
        ship=ship,
        seller=seller,
        delivery=delivery,
        eta=", ".join(d.isoformat() for d in eta),
        images="\n".join(imgs.values()),
        brand=txt(p, "#bylineInfo"),
        bullets="\n".join(
            " ".join(n.get_all_text(separator=" ").split())
            for n in p.css("#feature-bullets li:not(.aok-hidden)")
        ),
        description=txt(p, "#productDescription"),
        rating=txt(p, "#acrPopover .a-icon-alt"),
        ratings=txt(p, "#acrCustomerReviewText"),
    )
    if not title:
        return "缺少标题", item
    if any(w.casefold() in title.casefold() for w in cfg["exclude"]):
        return "标题排除", item
    if price is not None and not cfg["low"] <= price / 100 <= cfg["high"]:
        return "价格不符", item
    if (
        cfg["stock"]
        and stock
        and (
            re.search(
                "indisponible|rupture|temporairement|plus que|il ne reste|restant|pas disponible|non disponible|nicht auf lager|nur noch|non disponibile|rimangono|no disponible|agotado|quedan|out of stock|only |left in stock",
                stock,
                re.I,
            )
            or not re.search(
                "en stock|disponible|auf lager|disponibile|in stock", stock, re.I
            )
        )
    ):
        return "库存不符", item
    if (
        cfg["amazon"]
        and ship
        and not re.fullmatch(
            r"amazon(?:\.(?:fr|de|it|es)| eu s\.?à r\.?l\.?)?", ship, re.I
        )
    ):
        return "发货方不符", item
    if (
        eta
        and cfg["days"]
        and not any(0 <= (d - today).days <= cfg["days"] for d in eta)
    ):
        return "时效不符", item
    if not all([price, stock, ship, delivery, eta, imgs]):
        return "待核实", item
    return "合格", item


class TemporaryFailure(ValueError):
    """Transient page or connection failure."""


class LocationLost(ValueError):
    """Recheck the configured postcode before accepting data."""


class SiteNotice(ValueError):
    """Requires manual inspection. Never retry the intercepted request."""


def verify(p, url, status, cfg, local=True):
    if status != 200:
        raise ValueError(f"HTTP {status}，停止访问，未重试")
    check_access(p, url, cfg, local)


def check_access(p, url, cfg, local):
    if urlsplit(url).netloc != "www.amazon." + cfg["site"]:
        raise ValueError("跳转到其他站点，已停止")
    title = txt(p, "title")
    if (
        p.css(
            '#captchacharacters,form[action*="validateCaptcha"],#auth-captcha-image,form[action*="/errors/validateChallenge"],#challenge-container'
        )
        or "/errors/validateCaptcha" in urlsplit(url).path
        or re.search(r"captcha|robot check", title, re.I)
    ):
        raise SiteNotice("亚马逊要求人工验证")
    if p.css("#authportal-main-section") or urlsplit(url).path.startswith("/ap/signin"):
        raise SiteNotice("亚马逊显示登录页")
    if re.search("toutes nos excuses|désolé|sorry|access denied", title, re.I):
        raise SiteNotice("亚马逊返回错误页或拒绝访问")
    if local and not re.search(
        r"(?<!\d)" + cfg["zip"] + r"(?!\d)", txt(p, "#glow-ingress-line2")
    ):
        raise LocationLost("配送邮编未确认，已停止")


def next_search_path(p, site, num):
    base = "https://www.amazon." + site
    for link in p.css(
        'a.s-pagination-next[href],li.a-last:not(.a-disabled) a[href],a[rel~="next"][href],.s-pagination-strip a.s-pagination-item[href],ul.a-pagination li:not(.a-disabled) a[href],a[data-csa-c-element-id="pagination-next"][href]'
    ):
        attr = link.attrib
        href = attr["href"].strip()
        if (
            not href
            or href.startswith("#")
            or attr.get("aria-disabled", "").lower() == "true"
            or "disabled" in attr
            or "disabled" in attr.get("class", "").lower()
        ):
            continue
        dest = urlsplit(urljoin(base + "/s", href))
        if (
            dest.scheme != "https"
            or dest.netloc != urlsplit(base).netloc
            or not re.fullmatch(r"/s(?:/ref=[a-zA-Z0-9_-]+)?/?", dest.path)
        ):
            continue
        if parse_qs(dest.query).get("page") != [str(num + 1)]:
            continue
        return dest.path + "?" + dest.query
    return None


NO_RESULTS = re.compile(
    r"\b(?:aucun(?:e)? (?:résultat|produit|correspondance)|pas de résultats?|"
    r"nous n['’]avons (?:trouvé aucun|pas trouvé de) résultat|"
    r"no (?:results?|matches)|keine (?:ergebnisse|treffer|suchergebnisse)|"
    r"nessun risultato|non abbiamo trovato risultati|sin resultados|"
    r"no (?:se encontraron|hay|hemos encontrado) resultados|"
    r"0 (?:résultats?|results?|ergebnisse|risultati|resultados))\b",
    re.I,
)


def search_ids(doc):
    return [
        n.attrib["data-asin"]
        for n in doc.css(lean.SEL)
        if ASIN.fullmatch(n.attrib["data-asin"])
    ]


def empty_search(doc):
    if doc.css(
        ".s-no-results-result, #noResults, [data-component-type='s-no-results']"
    ):
        return True
    for n in doc.css(
        "h1,h2,h3,.s-no-results,.s-result-info-bar,.s-desktop-toolbar,#search .a-alert-content,#search .a-size-medium, #search .a-size-base-plus"
    ):
        text = " ".join(n.get_all_text(separator=" ").split())
        if NO_RESULTS.search(text):
            return True
    return False


def save(c, t, p, cfg):
    area, kind, key, num = t["area"], t["kind"], t["key"], t["page"]
    light = cfg.get("mode") == lean.MODE
    if light:
        if kind != "搜索":
            raise ValueError("此模式仅处理搜索任务")
        p, items = p
    with c:
        if kind == "搜索":
            ids = search_ids(p)
            if not ids:
                state = "无结果" if empty_search(p) else "待复查"
                reason = (
                    "没有匹配商品"
                    if state == "无结果"
                    else "未识别商品卡片，可重新排队"
                )
                item = json.loads(t["payload"] or "{}")
                item["title"] = f"第 {num} 页 · {reason}"
                c.execute(
                    "UPDATE tasks SET state=?,updated=?,payload=? WHERE rowid=?",
                    (state, stamp(), json.dumps(item, ensure_ascii=False), t["rowid"]),
                )
                return state, item
            if light:
                if cfg.get("seller_assist", True):
                    added, summary = lean.store(c, area, key, items, cfg)
                else:
                    items = set(ids)
                    added = c.executemany(
                        "INSERT OR IGNORE INTO tasks(area,kind,key,page,source,state,updated) VALUES(?,'直采',?,1,?,'已收录',?)",
                        [(area, a, key, stamp()) for a in dict.fromkeys(ids)],
                    ).rowcount
                    summary = "直采去重"
            else:
                added = push(c, area, "商品", ids, key)
            c.execute(
                "INSERT INTO daily_added VALUES(?,?,?) ON CONFLICT(area,day) DO UPDATE SET n=n+excluded.n",
                (area, stamp()[:10], added),
            )
            path = next_search_path(p, cfg["site"], num)
            if cfg["pages"] and num >= cfg["pages"]:
                paging = f"达到每词 {cfg['pages']} 页上限"
            elif path:
                result = c.execute(
                    """INSERT INTO tasks(area,kind,key,page,source,payload) VALUES(?,'搜索',?,?,?,?)
                    ON CONFLICT(area,kind,key,page) DO UPDATE SET payload=excluded.payload
                    WHERE tasks.state='待处理'""",
                    (area, key, num + 1, t["source"], json.dumps({"path": path})),
                )
                paging = (
                    f"第 {num + 1} 页已排队"
                    if result.rowcount
                    else f"第 {num + 1} 页已有记录，不重复采集"
                )
            else:
                paging = (
                    "已到末页"
                    if p.css(
                        ".s-pagination-next.s-pagination-disabled, .s-pagination-next[aria-disabled=true],li.a-last.a-disabled"
                    )
                    else "未找到可用的下一页链接"
                )
            state = "已搜索"
            item = dict(title=f"第 {num} 页 · 识别 {len(set(ids))} 件，新增 {added} 件")
            if light:
                item["title"] = (
                    f"第 {num} 页 · 识别 {len(items)}，新增 {added} · {summary}"
                )
            if (
                light
                and cfg.get("seller_assist", True)
                and cfg.get("adaptive_delivery", True)
                and len(items) >= lean.MIN_SAMPLE
            ):
                known = lean.coverage(items)
                item["delivery_known"] = known
                item["delivery_total"] = len(items)
                item["title"] = (
                    f"第 {num} 页 · 配送确认 {known}/{len(items)} · 新增 {added} · {summary}"
                )
                if known * 2 < len(items):
                    state = "待复查"
            item["paging"] = paging
            if num > 1:
                previous = json.loads(t["payload"] or "{}").get("path")
                if previous:
                    item["path"] = previous
        else:
            state, item = detail(
                p,
                key,
                cfg,
                datetime.now(ZoneInfo("Europe/" + SITES[cfg["site"]][1])).date(),
            )
        c.execute(
            "UPDATE tasks SET state=?,updated=?,payload=? WHERE rowid=?",
            (state, stamp(), json.dumps(item, ensure_ascii=False), t["rowid"]),
        )
    return state, item


class ServiceUnavailable(TemporaryFailure):
    def __init__(self, retry_after):
        from email.utils import parsedate_to_datetime
        import math

        self.delay = 0
        raw = (retry_after or "").strip()
        try:
            if raw.isascii() and raw.isdigit():
                self.delay = min(int(raw.lstrip("0")[:16] or "0"), 10**15)
            elif raw:
                self.delay = max(
                    0, math.ceil(parsedate_to_datetime(raw).timestamp() - time.time())
                )
        except (TypeError, ValueError, OverflowError, OSError):
            pass
        super().__init__("HTTP 503 · 服务暂不可用")


class RateLimited(ValueError):
    def __init__(self, header):
        self.delay = ServiceUnavailable(header).delay
        super().__init__("HTTP 429 · 请求过于频繁")


def check_unavailable(tab, response, cfg):
    doc = Selector(tab.content() or "<html></html>")
    check_access(doc, tab.url, cfg, local=False)
    if re.search(
        r"captcha|robot check|automated access|enter the characters|not a robot|pas un robot|saisissez les caractères|access denied|too many requests|rate limit|accès refusé|api-services-support@amazon",
        doc.get_all_text(separator=" "),
        re.I,
    ):
        raise SiteNotice("HTTP 503 · 站点要求验证或限制访问，请人工检查")
    raise ServiceUnavailable(response.headers.get("retry-after"))


def fetch(tab, url, cfg, home=False):
    response = tab.goto(url, wait_until="domcontentloaded", timeout=40000)
    if not response:
        raise TemporaryFailure("未收到网页响应")
    if response.status in (401, 403, 429, 503):
        try:
            if response.status == 401:
                raise SiteNotice("HTTP 401 · 请人工检查登录状态")
            if response.status == 403:
                raise SiteNotice("HTTP 403 · 拒绝访问，请人工检查")
            if response.status == 429:
                check_access(
                    Selector(tab.content() or "<html></html>"), tab.url, cfg, False
                )
                raise RateLimited(response.headers.get("retry-after"))
            check_unavailable(tab, response, cfg)
        except SiteNotice as exc:
            exc.delay = ServiceUnavailable(response.headers.get("retry-after")).delay
            exc.status = str(response.status)
            raise
    if response.status in (408, 500, 502, 504):
        failure = TemporaryFailure(f"HTTP {response.status}")
        failure.delay = ServiceUnavailable(response.headers.get("retry-after")).delay
        raise failure
    if response.status != 200:
        raise ValueError(f"HTTP {response.status}，已停止")
    tab.wait_for_timeout(1100 if home else cfg["wait"] * 1000)
    p = Selector(tab.content())
    try:
        verify(p, tab.url, response.status, cfg, not home)
    except SiteNotice as exc:
        stage = "站点首页" if home else "搜索页" if "/s?" in url else "商品页"
        raise SiteNotice(f"{stage} · {exc}") from exc
    return p


def locate(tab, base, cfg):
    p = fetch(tab, base, cfg, True)
    decline = tab.locator("#sp-cc-rejectall")
    if decline.is_visible():
        decline.click()
    if not re.search(
        r"(?<!\d)" + cfg["zip"] + r"(?!\d)", txt(p, "#glow-ingress-line2")
    ):
        tab.locator("#nav-global-location-popover-link").click()
        tab.locator("#GLUXZipUpdateInput").fill(cfg["zip"])
        tab.locator("#GLUXZipUpdate input").first.click()
        tab.wait_for_timeout(1800)
        for sel in [
            "#GLUXConfirmClose",
            "#GLUXConfirmClose-announce",
            "#GLUXZipConfirmationValue + input",
        ]:
            if tab.locator(sel).first.is_visible():
                tab.locator(sel).first.click()
                break
        tab.wait_for_timeout(2000)
    verify(Selector(tab.content()), tab.url, 200, cfg)


from contextlib import contextmanager

from chrome_users import ISOLATED, profiles, read, CHROME


SELLER_ID = "lnbmbgocenenhhhdojdielgnmeflbnfb"
STORE = "https://chromewebstore.google.com/"
EXTENSION_PAGES = {
    "seller": STORE + "detail/sellersprite-amazon-resea/" + SELLER_ID + "?hl=zh-CN",
    "manage": "chrome://extensions/",
    "store": STORE + "?hl=zh-CN",
}


def workspace_dir(cfg):
    if (
        cfg["profile"] not in ISOLATED
        or cfg["site"] not in SITES
        or not re.fullmatch("[0-9]{5}", cfg["zip"])
    ):
        raise ValueError("请选择独立工作区和有效的站点、邮编")
    return DATA / "profiles" / cfg["profile"] / (cfg["site"] + "-" + cfg["zip"])


def seller_status(cfg):
    folder = workspace_dir(cfg) / "Default"
    for name in ("Secure Preferences", "Preferences"):
        prefs = folder / name
        if not prefs.exists():
            continue
        try:
            info = (
                json.loads(prefs.read_text("utf-8-sig"))
                .get("extensions", {})
                .get("settings", {})
                .get(SELLER_ID)
            )
        except (OSError, ValueError):
            return "状态待确认"
        if not info:
            continue
        if info.get("disable_reasons") or info.get("state") == 0:
            return "已停用"
        part = Path(info.get("path", "")).name
        if (
            re.fullmatch(r"[0-9._]+", part)
            and (folder / "Extensions" / SELLER_ID / part / "manifest.json").is_file()
        ):
            return "已安装 " + part.split("_")[0]
        return "状态待确认"
    return "未检测到"


@contextmanager
def workspace(cfg):
    from playwright.sync_api import sync_playwright

    if not CHROME:
        raise ValueError("未找到 Google Chrome，请安装 Chrome 正式版后重新启动 V7。")
    path = workspace_dir(cfg)
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            str(path),
            executable_path=str(CHROME),
            chromium_sandbox=True,
            ignore_default_args=[
                "--disable-extensions",
                "--disable-component-extensions-with-background-pages",
                "--disable-component-update",
                "--disable-background-networking",
            ],
            headless=False,
            locale=SITES[cfg["site"]][0],
            timezone_id="Europe/" + SITES[cfg["site"]][1],
        )
        try:
            tab = ctx.pages[0] if ctx.pages else ctx.new_page()
            tab.set_default_timeout(9000)
            yield tab
        finally:
            from playwright.sync_api import Error

            try:
                ctx.close()
            except Error as exc:
                if recovery_kind(exc) != "restart":
                    raise


def maybe_ip(tab, cfg, stop, opening=False):
    request = cfg.get("_ip_request")
    if request is None or stop.is_set():
        return
    due = opening or time.monotonic() - cfg.get("_ip_at", 0) >= 900
    if not request.is_set() and not (due and cfg.get("auto_ip", True)):
        return
    request.clear()
    cfg["_ip_at"] = time.monotonic()
    cfg["_ip_output"](exit_ip.measure(tab, cfg["site"], stop=stop))


def hold_tab(tab, stop, cfg=None):
    from playwright.sync_api import Error

    while not stop.is_set() and not tab.is_closed():
        if cfg is not None:
            maybe_ip(tab, cfg, stop)
        try:
            tab.wait_for_timeout(250)
        except Error:
            if not tab.is_closed():
                raise


def extension_window(cfg, stop, log, action):
    from playwright.sync_api import Error

    url = EXTENSION_PAGES[action]
    with workspace(cfg) as tab:
        try:
            tab.goto(url, wait_until="commit", timeout=30000)
        except Error:
            if tab.is_closed():
                return "已关闭扩展管理窗口"
            log("扩展页面未加载，请检查 Chrome 的网络或管理策略。")
        else:
            log(
                "扩展管理已打开。请在 Chrome 内确认权限，完成后关闭该工作区的所有窗口。"
            )
        # A store install may open a welcome or sign-in tab. Do not close it
        # just because the original tab was closed.
        while not stop.is_set() and tab.context.pages:
            try:
                tab.context.pages[0].wait_for_timeout(250)
            except Error:
                if not tab.context.pages:
                    break
                if tab.context.pages[0].is_closed():
                    break
    return "扩展管理已关闭 · 卖家精灵：" + seller_status(cfg)


def preview(cfg, stop, log):
    from playwright.sync_api import Error

    with workspace(cfg) as tab:
        log("独立工作区已打开，正在核对配送邮编 " + cfg["zip"])
        try:
            locate(tab, "https://www.amazon." + cfg["site"] + "/", cfg)
        except ValueError as exc:
            if isinstance(exc, (SiteNotice, RateLimited, ServiceUnavailable)):
                with closing(protection.connect(DATA)) as db:
                    guard = protection.Guard(db, cfg["site"])
                    outcome = (
                        "429"
                        if isinstance(exc, RateLimited)
                        else "503"
                        if isinstance(exc, ServiceUnavailable)
                        else getattr(exc, "status", "notice")
                    )
                    guard.failure(
                        outcome,
                        0,
                        max(60 if outcome == "503" else 0, getattr(exc, "delay", 0)),
                        str(exc)[:100],
                        True,
                    )
                log("等待查看 · " + str(exc))
                hold_tab(tab, stop)
                return "已停止 · " + str(exc)
            log("预览 · " + str(exc) + "，请在 Chrome 中查看。未运行采集。")
        except Error:
            if tab.is_closed():
                return "已关闭独立工作区"
            log("未确认配送邮编，请在 Chrome 中检查页面和配送地址。未运行采集。")
        else:
            log("已核对配送邮编 " + cfg["zip"] + "。预览中，未运行采集。")
        hold_tab(tab, stop, cfg)
    return "已关闭独立工作区，未执行采集任务"


FREE_FR = "p_n_free_shipping_eligible:20934939031"
BEST = "exact-aware-popularity-rank"


def search_url(base, task, cfg):
    params = dict(k=task["key"], page=task["page"])
    if cfg.get("free_fr") and cfg["site"] == "fr":
        params["rh"] = FREE_FR
        params["dc"] = "1"
    if cfg.get("bestsellers"):
        params["s"] = BEST
    path = "/s"
    if task["page"] > 1 and "payload" in task.keys():
        saved = urlsplit(json.loads(task["payload"] or "{}").get("path", ""))
        query = parse_qs(saved.query)
        if (
            not saved.scheme
            and not saved.netloc
            and re.fullmatch(r"/s(?:/ref=[a-zA-Z0-9_-]+)?/?", saved.path)
            and query.get("page") == [str(task["page"])]
            and query.get("k", [task["key"]]) == [task["key"]]
        ):
            path = saved.path
            refinements = [
                part
                for value in query.get("rh", [])
                for part in value.split(",")
                if part and not part.startswith("p_n_free_shipping_eligible:")
            ]
            if "rh" in params:
                refinements.append(params["rh"])
            if refinements:
                params["rh"] = ",".join(refinements)
            # Keep Amazon's continuation identifiers; apply current filters even on resumed tasks.
            extra = [
                (k, v)
                for k, v in parse_qsl(saved.query, keep_blank_values=True)
                if k not in {"k", "page", "s", "dc", "rh"}
            ]
            return base + path + "?" + urlencode(list(params.items()) + extra)
    return base + path + "?" + urlencode(params)


def search_results(tab, url, cfg, log, stop):
    doc = fetch(tab, url, cfg)
    if not search_ids(doc) and not empty_search(doc):
        # Re-read the same DOM once for late rendering, without another navigation.
        if stop is not None:
            if stop.wait(3):
                raise lean.Paused
        else:
            tab.wait_for_timeout(3000)
        doc = Selector(tab.content())
        verify(doc, tab.url, 200, cfg)
    if not search_ids(doc):
        if not re.fullmatch(r"/s(?:/ref=[a-zA-Z0-9_-]+)?/?", urlsplit(tab.url).path):
            raise SiteNotice("已离开搜索页，请检查页面，任务保留")
        return doc, {}
    if doc.css(lean.SEL):
        query = parse_qs(urlsplit(tab.url).query)
        requested = parse_qs(urlsplit(url).query).get("page", ["1"])[0]
        selected = txt(
            doc,
            '.s-pagination-selected,ul.a-pagination li.a-selected,.s-pagination-strip [aria-current="page"]',
        )
        actual = selected if selected.isdigit() else query.get("page", ["1"])[0]
        if actual != requested:
            raise TemporaryFailure(f"请求第 {requested} 页，实际显示第 {actual} 页")
        if cfg.get("free_fr") and cfg["site"] == "fr":
            boxes = doc.css(
                '[id^="p_n_free_shipping_eligible/"] input[type="checkbox"]'
            )
            if FREE_FR not in ",".join(query.get("rh", [])).split(",") or (
                boxes and not any("checked" in b.attrib for b in boxes)
            ):
                raise TemporaryFailure("未确认 Amazon 免费配送，本页保留待处理")
        if cfg.get("bestsellers"):
            sort = doc.css("#s-result-sort-select option[selected]")
            if query.get("s") != [BEST] or (
                sort and sort[0].attrib.get("value") != BEST
            ):
                raise TemporaryFailure("未确认畅销排序，本页保留待处理")
    if not cfg.get("seller_assist", True):
        return doc, None
    return lean.scan(tab, doc, cfg, log, stop)


@contextmanager
def browser(cfg, base, log, stop=None):
    if cfg["profile"] not in ISOLATED:
        log("正在使用 " + profiles()[cfg["profile"]] + "，采集时请勿操作前台窗口")

        def visit(url):
            html, actual = read(cfg["profile"], url, cfg["wait"])
            doc = Selector(html)
            verify(doc, actual, 200, cfg)
            return doc

        yield visit
        return
    log("正在打开 V7 独立 Chrome，确认配送邮编")
    with workspace(cfg) as tab:
        try:
            locate(tab, base, cfg)
            log("已确认 " + cfg["area"])
            maybe_ip(tab, cfg, stop, opening=True)
            if cfg["mode"] == lean.MODE:

                def search_only(url):
                    path = urlsplit(url)
                    if path.netloc != "www.amazon." + cfg["site"] or not re.fullmatch(
                        r"/s(?:/ref=[a-zA-Z0-9_-]+)?/?", path.path
                    ):
                        raise ValueError("只采 ASIN 模式禁止访问详情页")
                    maybe_ip(tab, cfg, stop)
                    return search_results(tab, url, cfg, log, stop)

                yield search_only
            else:

                def visit_page(url):
                    maybe_ip(tab, cfg, stop)
                    return fetch(tab, url, cfg)

                yield visit_page
        except SiteNotice as exc:
            if cfg.get("_notice"):
                cfg["_notice"](exc)
            if stop is not None:
                log(
                    "等待查看 · "
                    + str(exc)
                    + "。采集已停止，请查看并关闭 Chrome，任务保留。"
                )
                hold_tab(tab, stop)
            raise


RETRY_DELAYS = (10, 30, 90)


def recovery_kind(exc):
    from playwright.sync_api import Error, TimeoutError as PageTimeout

    if isinstance(exc, (SiteNotice, lean.Paused)):
        return None
    if isinstance(exc, LocationLost):
        return "restart"
    if isinstance(
        exc,
        (
            TemporaryFailure,
            lean.PluginUnavailable,
            PageTimeout,
            TimeoutError,
            ConnectionError,
        ),
    ):
        return "retry"
    if isinstance(exc, Error):
        message = str(exc).lower()
        if any(
            x in message
            for x in (
                "has been closed",
                "target closed",
                "browser closed",
                "browser has disconnected",
                "page crashed",
                "target crashed",
                "connection closed while reading",
                "driver connection closed",
            )
        ):
            return "restart"
        if re.search(
            r"net::err_(?:failed|connection_reset|connection_closed|connection_refused|connection_timed_out|network_changed|name_not_resolved|internet_disconnected|timed_out|empty_response|http2_protocol_error)\b|execution context was destroyed|page is navigating",
            message,
        ):
            return "retry"
    return None


class CollectorSession:
    """Retry navigation only. Saving and pool submissions are outside this boundary."""

    def __init__(self, stack, cfg, base, stop, log):
        self.stack, self.cfg, self.base, self.stop, self.log = (
            stack,
            cfg,
            base,
            stop,
            log,
        )
        self.visit = None
        self.guard = cfg.get("_guard")
        self.started = None
        if self.guard:
            cfg["_notice"] = self.notice
        self.enabled = cfg["profile"] in ISOLATED and cfg.get("auto_recover", True)

    def notice(self, exc):
        if self.guard and not getattr(exc, "recorded", False):
            self.guard.failure(
                getattr(exc, "status", "notice"),
                time.monotonic() - self.started,
                getattr(exc, "delay", 0),
                str(exc)[:100],
                True,
            )
            exc.recorded = True

    def read(self, url):
        interval = self.cfg["interval"]
        rest = int(self.cfg.get("rest", 0))
        g = self.guard
        if g:
            if g.row["manual"]:
                raise ValueError("请先人工确认 · " + g.row["reason"])
            wait = protection.remaining(g.row)
            if wait:
                if g.row["streak"]:
                    self.log(f"自动恢复 · {g.row['reason']} · 剩余 {wait} 秒")
                if self.stop.wait(wait):
                    raise lean.Paused
                if g.row["streak"]:
                    self.log("已恢复 · 保护等待结束，低速试读当前页")
        for attempt in range(len(RETRY_DELAYS) + 1):
            if self.stop.is_set():
                raise lean.Paused
            self.started = time.monotonic()
            try:
                if self.visit is None:
                    self.visit = self.stack.enter_context(
                        browser(self.cfg, self.base, self.log, self.stop)
                    )
                if self.stop.is_set():
                    raise lean.Paused
                self.started = time.monotonic()
                result = self.visit(url)
            except SiteNotice as exc:
                self.notice(exc)
                raise
            except Exception as exc:
                kind = recovery_kind(exc)
                limited = isinstance(exc, RateLimited)
                unavailable = isinstance(exc, ServiceUnavailable)
                if isinstance(exc, lean.Paused):
                    raise
                if not kind and not limited:
                    if g:
                        g.failure(
                            "error",
                            time.monotonic() - self.started,
                            interval,
                            "页面读取异常",
                        )
                    raise
                count = max(attempt, g.row["streak"] if g else 0)
                idx = min(count, len(RETRY_DELAYS) - 1)
                delay = max(rest, interval, RETRY_DELAYS[idx], getattr(exc, "delay", 0))
                if unavailable:
                    delay = max(delay, (60, 180, 600)[idx])
                if limited:
                    delay = max(delay, 900)
                outcome = (
                    "429"
                    if limited
                    else "503"
                    if unavailable
                    else "timeout"
                    if isinstance(exc, TimeoutError)
                    or "timeout" in type(exc).__name__.lower()
                    else "network"
                )
                reason = {
                    "429": "HTTP 429 限流",
                    "503": "HTTP 503 服务暂不可用",
                    "timeout": "页面超时",
                    "network": "网络或工作区异常",
                }[outcome]
                code = re.search(r"net::ERR_[A-Z_]+|HTTP [0-9]{3}", str(exc))
                if code and code[0] not in reason:
                    reason += " · " + code[0]
                elif isinstance(exc, lean.PluginUnavailable):
                    reason = "卖家精灵未加载"
                if g:
                    delay = g.failure(
                        outcome, time.monotonic() - self.started, delay, reason
                    )
                    reason = g.row["reason"]
                    if g.row["manual"]:
                        raise ValueError(
                            ("服务持续不可用 · " if unavailable else "")
                            + reason
                            + "，请人工确认，当前任务保留待处理"
                        ) from exc
                if not self.enabled:
                    raise
                if count >= len(RETRY_DELAYS) or delay > 3600:
                    raise ValueError(
                        f"{reason}，保护等待 {delay} 秒，当前任务保留待处理"
                    ) from exc
                restart = (
                    self.visit is None
                    or kind == "restart"
                    or (attempt == 1 and not (limited or unavailable))
                )
                if restart:
                    self.stack.close()
                    self.visit = None
                action = "重启独立 Chrome 并重试" if restart else "重试当前页"
                self.log(
                    f"自动恢复 · {reason} · {delay} 秒后{action}（{count + 1}/{len(RETRY_DELAYS)}）"
                )
                if self.stop.wait(delay):
                    raise lean.Paused from exc
                self.log("已恢复 · 等待结束，低速试读当前页")
                continue
            if g:
                g.success(time.monotonic() - self.started, interval, rest)
            if self.stop.is_set():
                raise lean.Paused
            if attempt:
                self.log("已恢复 · 当前页读取成功")
            return result


def defer_page(c, t, exc):
    item = json.loads(t["payload"] or "{}")
    item["title"] = f"第 {t['page']} 页 · 重试后仍失败 · {exc}"
    with c:
        c.execute(
            "UPDATE tasks SET state='待复查',updated=?,payload=? WHERE rowid=?",
            (stamp(), json.dumps(item, ensure_ascii=False), t["rowid"]),
        )
    return item["title"]


def run(cfg, stop, log):

    base = "https://www.amazon." + cfg["site"]
    area = cfg["area"]
    light = cfg["mode"] == lean.MODE
    if light and cfg["profile"] not in ISOLATED:
        raise ValueError("请选择 V7 独立工作区")
    with closing(database(True) if light else database()) as c:

        def next_task():
            clause = {
                lean.MODE: "AND kind='搜索'",
                "搜索和详情": "",
                "只搜索": "AND kind='搜索'",
                "只采详情": "AND kind='商品'",
            }[cfg["mode"]]
            return c.execute(
                "SELECT rowid,* FROM tasks WHERE area=? AND state='待处理' "
                + clause
                + " AND (kind!='搜索' OR ?=0 OR page<=?) ORDER BY (kind='商品') DESC,page DESC,rowid LIMIT 1",
                (area, cfg["pages"], cfg["pages"]),
            ).fetchone()

        if not next_task():
            if (
                cfg["mode"] != "只采详情"
                and cfg["pages"]
                and c.execute(
                    "SELECT 1 FROM tasks WHERE area=? AND kind='搜索' AND state='待处理' AND page>? LIMIT 1",
                    (area, cfg["pages"]),
                ).fetchone()
            ):
                return (
                    "待翻页任务超过每词页数上限，请在采集设置中调高上限或勾选不限页数"
                )
            return "当前模式没有待处理任务，请先加入队列"
        if cfg["mode"] != "只采详情":
            log(
                "翻页设置 · 每个关键词"
                + (f"最多 {cfg['pages']} 页" if cfg["pages"] else "不限页数")
                + "，优先连续翻页"
            )
        if light and cfg.get("seller_assist", True):
            status = seller_status(cfg)
            if not status.startswith("已安装"):
                raise ValueError(
                    f"卖家精灵{status}，请在当前独立工作区安装并启用，或关闭辅助判断。"
                )
            log("卖家精灵" + status)
        service = pool.settings(cfg, area) if light else {}
        auto = service.get("auto", False)
        failed = False
        with ExitStack() as stack, closing(protection.connect(DATA)) as guard_db:
            cfg = dict(cfg, _guard=protection.Guard(guard_db, cfg["site"]))
            session = CollectorSession(stack, cfg, base, stop, log)
            failures = 0
            weak_pages = 0
            assisted = light and cfg.get("seller_assist", True)
            adaptive = assisted and cfg.get("adaptive_delivery", True)
            missing = 0
            limit = cfg["limit"]
            if limit < 0:
                raise ValueError("页数不能为负数")
            for i in itertools.count() if limit == 0 else range(limit):
                if stop.is_set():
                    return "已暂停，进度已保存"
                t = next_task()
                if not t:
                    return "本模式队列已完成"
                key = t["key"]
                url = (
                    search_url(base, t, cfg)
                    if light
                    else base
                    + (
                        "/dp/" + key
                        if t["kind"] == "商品"
                        else json.loads(t["payload"] or "{}").get("path")
                        or "/s?" + urlencode(dict(k=key, page=t["page"]))
                    )
                )
                progress = f"{i + 1}/{limit}" if limit else f"第 {i + 1} 页 · 不限"
                page_info = f" · 搜索第 {t['page']} 页" if t["kind"] == "搜索" else ""
                log(f"{progress}  {t['kind']}  {key}{page_info}")
                try:
                    if adaptive and session.enabled and weak_pages >= 3:
                        log(
                            "连续 3 页配送识别率低于 20%，正在重启独立 Chrome 并核对插件"
                        )
                        stack.close()
                        session.visit = None
                        weak_pages = 0
                        status = seller_status(cfg)
                        if not status.startswith("已安装"):
                            raise ValueError(
                                f"卖家精灵{status}，请检查独立工作区，当前页保留待处理"
                            )
                        log("卖家精灵" + status)
                    page = session.read(url)
                    if (
                        adaptive
                        and session.enabled
                        and lean.extra_seconds(page[1]) == 30
                    ):
                        log("配送复查 · 识别率仍低于 20%，重新加载当前页一次")
                        page = lean.reconcile(page, session.read(url))
                        log(
                            f"配送复查 · 合并后确认 {lean.coverage(page[1])}/{len(page[1])}"
                        )
                except lean.Paused:
                    return "已暂停，本页保留待处理"
                except TemporaryFailure as exc:
                    if not session.enabled:
                        raise
                    failures += 1
                    weak_pages = 0
                    if failures >= 3:
                        raise ValueError(
                            "连续 3 项重试失败，已停止。当前任务保留待处理，前两项可在待复查中重新排队。"
                        ) from exc
                    log("待复查  " + defer_page(c, t, exc))
                    continue
                failures = 0
                s, item = save(c, t, page, cfg)
                log(s + "  " + (item.get("title") or key)[:75])
                if item.get("paging"):
                    log("翻页 · " + item["paging"])
                if adaptive:
                    weak_pages = (
                        weak_pages + 1 if lean.extra_seconds(page[1]) == 30 else 0
                    )
                if s == "待复查" and "delivery_known" in item:
                    log(
                        f"配送提示 · {key} 第 {t['page']} 页不足 50%，已保留合格 ASIN，可筛选待复查重新排队"
                    )
                elif s in ("无结果", "待复查"):
                    missing = 0
                    continue
                if auto and not failed:
                    try:
                        pool.send(
                            c, service["url"], area, cfg["seller_assist"], log, stop
                        )
                    except Exception as exc:
                        failed = True
                        log(f"商品池 · {exc}。本轮暂停发送，继续采集，稍后可手动补发。")
                missing = (
                    missing + 1 if s in ("缺少标题", "变体未确认", "待核实") else 0
                )
                if missing >= 3:
                    raise ValueError("连续 3 页关键数据未确认，已停止")
            return "已达到本轮页数上限，进度已保存"


def export(c, area, path):
    b = Workbook(write_only=True)

    def sheet(name, columns):
        sh = b.create_sheet(name)
        sh.freeze_panes = "B2"
        row = []
        from openpyxl.utils import get_column_letter

        for i, (v, w) in enumerate(columns, 1):
            sh.column_dimensions[get_column_letter(i)].width = w
            cell = WriteOnlyCell(sh, value=v)
            cell.fill = PatternFill("solid", fgColor="153451")
            cell.font = Font(bold=True, color="FFFFFF")
            row.append(cell)
        sh.append(row)
        return sh

    def write(sh, values):
        cells = []
        for v in values:
            if isinstance(v, str):
                v = WriteOnlyCell(
                    sh, value=re.sub(r"[\x00-\x08\x0b-\x0c\x0e-\x1f]", "", v)
                )
                v.data_type = "s"
            cells.append(v)
        sh.append(cells)

    cols = list(
        zip(
            "ASIN 状态 标题 价格EUR 库存 发货方 卖家 预计送达 配送原文 图片链接 品牌 卖点 描述 评分 评分数 来源 地区 更新时间 商品链接".split(),
            [
                16,
                16,
                55,
                13,
                25,
                20,
                20,
                28,
                55,
                65,
                25,
                45,
                45,
                22,
                15,
                34,
                16,
                24,
                52,
            ],
        )
    )
    good = sheet("合格商品", cols)
    allrows = sheet("全部商品", cols)
    search = sheet(
        "搜索进度", [("关键词", 50), ("页码", 9), ("状态", 13), ("结果", 40)]
    )
    for r in c.execute("SELECT * FROM tasks WHERE area=? ORDER BY rowid", (area,)):
        d = json.loads(r["payload"] or "{}")
        if r["kind"] == "搜索":
            write(search, [r["key"], r["page"], r["state"], d.get("title")])
            continue
        src = c.execute(
            "SELECT group_concat(kw,' | ') FROM tags WHERE area=? AND asin=?",
            (area, r["key"]),
        ).fetchone()[0]
        values = (
            [r["key"], r["state"]]
            + [
                d.get(k)
                for k in "title eur stock ship seller eta delivery images brand bullets description rating ratings".split()
            ]
            + [
                src,
                area,
                r["updated"],
                "https://www.amazon." + area.split("-")[0] + "/dp/" + r["key"],
            ]
        )
        write(allrows, values)
        if r["state"] == "合格":
            write(good, values)
    b.save(path)
