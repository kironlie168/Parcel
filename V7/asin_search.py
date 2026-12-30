"""Search-only filtering for the SellerSprite workspace. Never schedules detail pages."""

import re
import time
from collections import Counter
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from scrapling import Selector

MODE = "搜索页 ASIN"
SEL = '[data-component-type="s-search-result"][data-asin]'
BAD = re.compile(
    r"il ne reste|plus que\s*\d|reste seulement|stock (?:très )?(?:faible|limité|insuffisant|épuisé)|rupture|indisponible|pas disponible|non disponible|bientôt disponible|aucune offre mise en avant|temporairement en rupture|seulement \d+|only \d+|out of stock|low stock|left in stock|currently unavailable|almost gone|nur noch|nicht (?:mehr )?(?:auf lager|verfügbar)|ausverkauft|quedan|solo quedan|no disponible|agotado|pocas unidades|non disponibile|disponibilità limitata|rimast[ie]|esaurito|solo \d+|仅剩|缺货|库存不足",
    re.I,
)
SHORT = {
    "fr": "janv févr mars avr mai juin juil août sept oct nov déc",
    "de": "jan feb mär apr mai jun jul aug sep okt nov dez",
    "it": "gen feb mar apr mag giu lug ago set ott nov dic",
    "es": "ene feb mar abr may jun jul ago sept oct nov dic",
}


def deadline(text, site, today):
    from engine import SITES

    s = " ".join(text.casefold().replace("’", "'").split())
    months = {
        m: i
        for words in (SITES[site][2], SHORT[site])
        for i, m in enumerate(words.split(), 1)
    }
    months.update(
        {
            "fév": 2,
            "jan": 1,
            "juil": 7,
            "déc": 12,
            "sept": 9,
            "août": 8,
            "märz": 3,
            "mrz": 3,
            "sep": 9,
        }
    )
    dates = []
    for m in re.finditer(
        r"(?<!\d)(\d{1,2})(?:er|\.)?\s+(?:de\s+)?([a-zéûä]+)\.?(?:\s+(?:de\s+)?(20\d\d))?\b",
        s,
    ):
        month = months.get(m[2])
        if not month:
            continue
        try:
            year = int(m[3]) if m[3] else today.year
            day = date(year, month, int(m[1]))
            if day < today and not m[3]:
                day = day.replace(year=year + 1)
            dates.append(day)
        except ValueError:
            return None
    if dates:
        return max(dates)
    if re.search(r"\b(?:après-demain|übermorgen|dopodomani|pasado mañana)\b", s):
        return today + timedelta(days=2)
    if re.search(r"\b" + SITES[site][3] + r"\b", s):
        return today + timedelta(days=1)
    if re.search(r"\b(aujourd'hui|heute|oggi|hoy)\b", s):
        return today
    return None


def card(n):
    from engine import ASIN, euros, txt

    a = n.attrib["data-asin"]
    plugin_ids = {
        x.get_all_text().strip()
        for x in n.css(".quick-view-ext span.font-weight-b")
        if ASIN.fullmatch(x.get_all_text().strip())
    }
    modes = set()
    for b in n.css(".quick-view-ext .offers-button"):
        for val in [
            b.attrib.get("title", ""),
            b.attrib.get("aria-label", ""),
            b.get_all_text(separator=" "),
        ]:
            m = re.fullmatch(
                r"(?:(?:Fulfillment|配送方式|配送)\s*[:：]\s*)?(AMZ|FBA|FBM)",
                val.strip(),
                re.I,
            )
            if m:
                modes.add(m[1].upper())
    mode = next(iter(modes)) if len(modes) == 1 and plugin_ids == {a} else ""
    stock = " ".join(
        x.get_all_text(separator=" ")
        for x in n.css(
            '.a-row.a-color-secondary,.a-color-price,.a-color-success,.a-color-error,[data-cy="delivery-recipe"],.a-color-state'
        )
    )
    prices = [
        euros(x.get_all_text().strip())
        for x in n.css(".a-price:not(.a-text-price) .a-offscreen")
    ]
    return dict(
        asin=a,
        plugin_match=plugin_ids == {a},
        mode=mode,
        conflict=bool(plugin_ids - {a}) or len(modes) > 1,
        title=txt(n, "h2"),
        price=next((v for v in prices if v), None),
        stock=" ".join(stock.split()),
        primary=txt(n, ".udm-primary-delivery-message"),
        secondary=txt(n, ".udm-secondary-delivery-message"),
    )


def decision(x, cfg, today):
    if x.get("conflict") or x["mode"] not in ("AMZ", "FBA"):
        return "FBM" if x["mode"] == "FBM" else "配送未确认"
    if BAD.search(x["stock"]):
        return "库存不足"
    if not x.get("price") or not cfg["low"] <= x["price"] / 100 <= cfg["high"]:
        return "价格不符或未知"
    if not x["title"] or any(
        w.casefold() in x["title"].casefold() for w in cfg["exclude"]
    ):
        return "标题不符"
    if cfg["days"]:
        eta = [deadline(x[k], cfg["site"], today) for k in ("primary", "secondary")]
        if not any(d and 0 <= (d - today).days <= cfg["days"] for d in eta):
            return "时效不符或未知"
    return "合格"


class PluginUnavailable(ValueError):
    pass


class Paused(Exception):
    pass


MIN_SAMPLE = 10


def confirmed(row):
    return row.get("mode") in ("AMZ", "FBA", "FBM") and not row.get("conflict")


def coverage(items):
    return sum(confirmed(row) for row in items.values())


def extra_seconds(items):
    n = len(items)
    if n < MIN_SAMPLE:
        return 0
    score = 100 * coverage(items)
    return (
        0
        if score >= 80 * n
        else 5
        if score >= 50 * n
        else 10
        if score >= 20 * n
        else 30
    )


def reconcile(first, second):
    # Keep observations tied to the same ASIN, never combine separate offers.
    doc, old = first
    new_doc, new = second
    if not new:
        return first
    combined = old.copy()
    for a, row in new.items():
        prev = old.get(a)
        if prev is None:
            combined[a] = row
        elif (
            prev.get("conflict")
            or row.get("conflict")
            or (prev["mode"] and row["mode"] and prev["mode"] != row["mode"])
        ):
            combined[a] = dict(row, conflict=True)
        else:
            best = row if confirmed(row) or not confirmed(prev) else prev
            combined[a] = dict(
                best, stock=prev["stock"] if BAD.search(prev["stock"]) else row["stock"]
            )
    return new_doc, combined


def scan(tab, doc, cfg, log, stop):
    from engine import ASIN, verify

    items = {}
    matched = set()

    def snapshot(p):
        for n in p.css(SEL):
            a = n.attrib["data-asin"]
            if not ASIN.fullmatch(a):
                continue
            row = card(n)
            if row["plugin_match"]:
                matched.add(a)
            prev = items.get(a)
            if prev:
                if prev["mode"] and row["mode"] and prev["mode"] != row["mode"]:
                    row["conflict"] = True
                row["conflict"] |= prev["conflict"]
                for k in ["mode", "price", "title", "primary", "secondary", "stock"]:
                    if not row[k] or (k == "stock" and BAD.search(prev[k])):
                        row[k] = prev[k]
            items[a] = row

    def sample():
        p = Selector(tab.content())
        verify(p, tab.url, 200, cfg)
        snapshot(p)
        return p

    def wait(seconds):
        if stop.wait(seconds):
            raise Paused

    snapshot(doc)
    if not items:
        return doc, items
    start = time.monotonic()
    while not matched and time.monotonic() - start < 12:
        wait(1)
        doc = sample()
    adaptive = cfg.get("adaptive_delivery", True) and len(items) >= MIN_SAMPLE

    def settle():
        if not adaptive:
            wait(2.7)
            return sample()
        # Poll only the visible extension widgets. Parse the full DOM once per stop.
        for delay in (1.2, 0.9, 1.0, 1.4):
            wait(delay)
            ready = tab.evaluate(
                """s=>{
                const visible=[...document.querySelectorAll(s)].filter(el=>{
                    const r=el.getBoundingClientRect();
                    return r.top<innerHeight && r.bottom>0;
                });
                const count=visible.filter(el=>[...el.querySelectorAll('.quick-view-ext .offers-button')].some(b=>
                    [b.title,b.getAttribute('aria-label'),b.textContent].some(v=>v && /(?:^|[:：] *)(AMZ|FBA|FBM)$/i.test(v.trim())))).length;
                return visible.length>0 && count*5>=visible.length*4;
            }""",
                SEL,
            )
            if ready is True:
                break
        return sample()

    if matched:
        doc = settle()
    visited = set()
    for _ in range(len(items) + 1):
        if stop.is_set():
            raise Paused
        idx = tab.evaluate(
            """s=>{const a=[...document.querySelectorAll(s)];let i=a.findIndex(n=>n.getBoundingClientRect().top>innerHeight*0.74);if(i<0)return -1;a[i].scrollIntoView({block:'center',behavior:'instant'});return i}""",
            SEL,
        )
        if idx < 0 or idx in visited:
            break
        visited.add(idx)
        doc = settle()
        if len(visited) % 3 == 0:
            log(f"搜索页 · 累计匹配卖家精灵卡片 {len(matched)} 张")
    # Cards are virtualized. Allow late updates without requiring full coverage.
    for _ in range(3):
        before = len(matched)
        wait(2)
        doc = sample()
        if matched and len(matched) == before:
            break
    if not matched:
        raise PluginUnavailable(
            "未匹配到卖家精灵商品卡片，请核对工作区、插件登录和站点权限。本页保留待处理。"
        )
    if adaptive:
        seconds = extra_seconds(items)
        if seconds:
            log(
                f"配送复查 · 已确认 {coverage(items)}/{len(items)}，本页额外等待最多 {seconds} 秒"
            )
            if seconds == 5:
                wait(5)
                doc = sample()
            else:
                # Revisit unresolved cards in reverse order to trigger lazy rendering.
                targets = [a for a, x in items.items() if not confirmed(x)][::-1]
                steps = seconds // 2
                for step in range(steps):
                    if not extra_seconds(items):
                        break
                    a = targets[step * len(targets) // steps]
                    tab.evaluate(
                        """([s,a])=>{
                        const card=[...document.querySelectorAll(s)].find(el=>el.dataset.asin===a);
                        if(card)card.scrollIntoView({block:'center',behavior:'instant'});
                    }""",
                        [SEL, a],
                    )
                    wait(2)
                    doc = sample()
        log(
            f"配送识别 · 已确认 {coverage(items)}/{len(items)}（{coverage(items) / len(items):.0%}）"
        )
    return doc, items


def store(c, area, key, items, cfg):
    from engine import SITES, stamp

    today = datetime.now(ZoneInfo("Europe/" + SITES[cfg["site"]][1])).date()
    reasons = Counter()
    added = 0
    for a, x in items.items():
        state = decision(x, cfg, today)
        reasons[state] += 1
        if state != "合格":
            continue
        added += c.execute(
            "INSERT OR IGNORE INTO tasks(area,kind,key,page,source,state,updated) VALUES(?,'商品',?,1,?,'合格',?)",
            (area, a, key, stamp()),
        ).rowcount
        c.execute("INSERT OR IGNORE INTO tags VALUES(?,?,?)", (area, a, key))
    return added, "，".join(f"{k} {n}" for k, n in reasons.items())


def export_ids(db, area, path, assisted=True):
    book = Workbook()
    sheet = book.active
    sheet.title = "合格ASIN" if assisted else "直采ASIN"
    sheet.column_dimensions["A"].width = 20
    sheet.freeze_panes = "A2"
    sheet.append(["ASIN"])
    sheet["A1"].font = Font(bold=True, color="FFFFFF")
    sheet["A1"].fill = PatternFill("solid", fgColor="213751")
    for (a,) in db.execute(
        "SELECT DISTINCT key FROM tasks WHERE area=? AND kind=? AND state=? ORDER BY key",
        (area, "商品", "合格") if assisted else (area, "直采", "已收录"),
    ):
        sheet.append([a])
    book.save(path)
