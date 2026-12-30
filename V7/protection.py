"""Per-site pacing. Wall deadlines survive restarts, Event.wait is interruptible."""

import math
import sqlite3
import time


def connect(folder):
    c = sqlite3.connect(folder / "protection.sqlite", timeout=2)
    c.row_factory = sqlite3.Row
    c.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS protection(site TEXT PRIMARY KEY, deadline REAL, reason TEXT, streak INTEGER, slow INTEGER, manual INTEGER);
    CREATE TABLE IF NOT EXISTS samples(site TEXT, at REAL, outcome TEXT, elapsed REAL);
    CREATE INDEX IF NOT EXISTS sample_window ON samples(site,at);
    """)
    return c


def state(c, site):
    row = c.execute("SELECT * FROM protection WHERE site=?", (site,)).fetchone()
    return dict(row) if row else dict(deadline=0, reason="", streak=0, slow=0, manual=0)


def remaining(row):
    return max(0, math.ceil(row["deadline"] - time.time()))


def summary(c, site):
    return c.execute(
        """SELECT count(*) n, sum(outcome='ok') ok, avg(elapsed) avg,
        sum(outcome='503') unavailable, sum(outcome='429') limited, sum(outcome='timeout') timeout
        FROM samples WHERE site=? AND at>=?""",
        (site, time.time() - 3600),
    ).fetchone()


def duration(seconds):
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    return (f"{h:02}:" if h else "") + f"{m:02}:{s:02}"


class Guard:
    def __init__(self, c, site):
        self.c = c
        self.site = site
        self.row = state(c, site)
        with c:
            c.execute("DELETE FROM samples WHERE at<?", (time.time() - 7 * 86400,))

    def commit(self):
        self.c.execute(
            "INSERT OR REPLACE INTO protection VALUES(?,?,?,?,?,?)",
            (
                self.site,
                *(
                    self.row[k]
                    for k in ("deadline", "reason", "streak", "slow", "manual")
                ),
            ),
        )

    def acknowledge(self):
        if remaining(self.row):
            raise ValueError("仍在站点保护期")
        with self.c:
            self.row.update(manual=0, streak=0, slow=5, reason="", deadline=0)
            self.commit()

    def record(self, kind, elapsed, delay, reason, manual=False):
        now = time.time()
        old = self.row
        count = 0 if kind == "ok" else old["streak"] + 1
        slow = max(0, old["slow"] - 1) if kind == "ok" else 5
        self.row = dict(
            deadline=now + delay,
            reason=reason,
            streak=count,
            slow=slow,
            manual=int(manual),
        )
        with self.c:
            self.c.execute(
                "INSERT INTO samples VALUES(?,?,?,?)", (self.site, now, kind, elapsed)
            )
            self.commit()

    def success(self, elapsed, interval, rest):
        spacing = max(interval, 30) if self.row["slow"] > 1 else interval
        delay = max(0, rest, spacing - elapsed)
        self.record(
            "ok", elapsed, delay, "恢复降速" if spacing > interval else "页间等待"
        )

    def failure(self, kind, elapsed, delay, reason, manual=False):
        count = self.row["streak"] + 1
        if kind == "429":
            delay = max(900, delay)
            if self.c.execute(
                "SELECT 1 FROM samples WHERE site=? AND at>=? AND outcome='429' LIMIT 1",
                (self.site, time.time() - 3600),
            ).fetchone():
                manual = True
                reason = "一小时内重复 HTTP 429"
        if count >= 3 and not manual:
            delay = max(900, delay)
            reason = f"连续 {count} 次异常，站点熔断 · " + reason
        if count >= 4:
            manual = True
        self.record(kind, elapsed, delay, reason, manual)
        return delay
