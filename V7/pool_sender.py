"""Send ASINs directly to the pool. Never query its inventory."""

import json
from contextlib import closing
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from urllib.parse import urlsplit

DEFAULT = "http://172.16.100.17:8899/api/receive"
SCHEMA = """CREATE TABLE IF NOT EXISTS pool_receipts(
    endpoint TEXT, area TEXT, kind TEXT, asin TEXT, sent TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(endpoint,area,kind,asin))"""
BATCH = 100


def endpoint(value):
    raw = value.strip().rstrip("/")
    u = urlsplit(raw)
    if (
        u.scheme not in ("https", "http")
        or not u.hostname
        or u.username is not None
        or u.port == 0
        or u.query
        or u.fragment
        or any(c.isspace() for c in raw)
        or "\\" in raw
        or u.path not in ("", "/api/receive")
    ):
        raise ValueError("请填写 HTTP(S) 服务地址或完整的 /api/receive 地址")
    return f"{u.scheme}://{u.netloc.lower()}/api/receive"


def scope(area, assist):
    return area + ("/合格" if assist else "/直采")


def settings(cfg, area):
    return cfg.get("pool_services", {}).get(
        scope(area, cfg.get("seller_assist", True)), {}
    )


def pending(db, url, area, assist, *, count=False):
    kind, state = ("商品", "合格") if assist else ("直采", "已收录")
    sql = (
        "SELECT "
        + ("count(*)" if count else "key")
        + """
        FROM tasks t WHERE area=? AND kind=? AND state=?
        AND NOT EXISTS (SELECT 1 FROM pool_receipts r WHERE r.endpoint=?
            AND r.area=t.area AND r.kind=t.kind AND r.asin=t.key)"""
    )
    cursor = db.execute(
        sql if count else sql + " ORDER BY rowid LIMIT ?",
        (area, kind, state, url) + (() if count else (BATCH,)),
    )
    return cursor.fetchone()[0] if count else [row[0] for row in cursor]


def post(url, ids):
    u = urlsplit(url)
    client = HTTPSConnection if u.scheme == "https" else HTTPConnection
    body = json.dumps({"items": [{"asin": a} for a in ids]}).encode()
    with closing(client(u.hostname, u.port, timeout=15)) as conn:
        conn.request("POST", u.path, body, {"Content-Type": "application/json"})
        res = conn.getresponse()
        if not 200 <= res.status < 300:
            raise ValueError(f"HTTP {res.status}")
        data = json.loads(res.read(65536))
        if (
            not isinstance(data, dict)
            or data.get("ok") is not True
            or type(data.get("received")) is not int
            or data["received"] != len(ids)
        ):
            raise ValueError("服务未确认整批接收")


def send(db, url, area, assist, log, stop):
    url = endpoint(url)
    total = 0
    while not stop.is_set():
        ids = pending(db, url, area, assist)
        if not ids:
            break
        try:
            post(url, ids)
        except (HTTPException, OSError, ValueError) as exc:
            raise ValueError(
                f"本次已确认 {total} 条，本批未确认，保留待发送 · {exc}"
            ) from exc
        with db:
            db.executemany(
                "INSERT OR REPLACE INTO pool_receipts(endpoint,area,kind,asin) VALUES(?,?,?,?)",
                [(url, area, "商品" if assist else "直采", a) for a in ids],
            )
        total += len(ids)
        log(f"商品池 · 本批确认 {len(ids)} 条，本次累计 {total} 条")
    return total
