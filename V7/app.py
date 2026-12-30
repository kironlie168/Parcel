import protection, time, sqlite3
import os, json, threading, queue, subprocess, traceback, re, math, sys
from PySide6.QtCore import QTimer
from PySide6.QtGui import QRegularExpressionValidator, QShortcut, QKeySequence
from design import *
import chrome_users as chrome
import asin_search as lean
import pool_sender as pool
import exit_ip
from engine import workspace
from contextlib import closing
from engine import extension_window, seller_status
from engine import database, stamp, export, readfile, push, run, preview, DATA, ROOT


class Drop(QPlainTextEdit):
    def insertFromMimeData(self, m):
        if m.hasUrls() and m.urls()[0].isLocalFile():
            self.window().load(m.urls()[0].toLocalFile())
        else:
            super().insertFromMimeData(m)

    def canInsertFromMimeData(self, m):
        return m.hasUrls() or super().canInsertFromMimeData(m)


class PopupRows(QStyledItemDelegate):
    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(max(36, option.fontMetrics.height() + 16))
        return size


def combo(items):
    w = QComboBox()
    w.addItems(items)
    w.setView(QListView())
    w.setCursor(Qt.PointingHandCursor)
    w.setItemDelegate(PopupRows(w))
    w.view().setUniformItemSizes(True)
    w.view().setSpacing(0)
    w.view().setWordWrap(False)
    w.setMaxVisibleItems(10)
    w.setMinimumContentsLength(4)
    w.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    return w


class App(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.setWindowIcon(QIcon(mark()))
        self.setWindowTitle("Parcel   /   Amazon 采集工作台   V7.7")
        size = self.screen().availableGeometry()
        self.resize(min(size.width() - 48, 1220), min(size.height() - 60, 840))
        self.setMinimumSize(945, 580)

        self.file = DATA / "settings.json"
        self.cfg = dict(
            site="fr",
            zip="93120",
            profile="默认",
            kind="搜索",
            mode="搜索和详情",
            pages="1",
            limit="5",
            interval="15",
            rest="5",
            wait="4",
            days="5",
            low="25",
            high="1000",
            exclude="",
            stock=True,
            amazon=True,
            free_fr=True,
            bestsellers=True,
            seller_assist=True,
            auto_recover=True,
            auto_ip=True,
            adaptive_delivery=True,
        )
        if self.file.exists():
            try:
                saved = json.loads(self.file.read_text("utf-8-sig"))
                if not isinstance(saved, dict):
                    raise ValueError
                self.cfg.update(saved)
            except (ValueError, UnicodeError):
                backup = self.file.with_suffix(".invalid-" + str(os.getpid()) + ".json")
                self.file.rename(backup)
                QMessageBox.warning(
                    self,
                    "Parcel",
                    "设置文件损坏，已备份并恢复默认设置。任务和商品库保留。",
                )
        if not self.cfg.get("asin_upgrade") or self.cfg["mode"] == "只采合格 ASIN":
            self.cfg.update(mode=lean.MODE, kind="搜索", asin_upgrade=True)
        self.db = database(self.cfg["mode"] == lean.MODE)
        self.guard_db = protection.connect(DATA)
        self.stats_at = 0
        self.q = queue.Queue()
        self.stop = threading.Event()
        self.busy = False
        self.page = 0
        outer = layout(self, gap=0)
        top = QFrame()
        top.setObjectName("top")
        outer.addWidget(top)
        nav = layout(top, True, (32, 14, 32, 14), 8)
        logo = label("")
        logo.setPixmap(mark())
        nav.addWidget(logo)
        nav.addWidget(label("Parcel", "brand"))
        nav.addWidget(label("V7.7", "version"))
        nav.addSpacing(36)
        self.nav = QButtonGroup(self)
        for i, (t, ic) in enumerate(
            [("采集台", "grid"), ("商品库", "box"), ("运行日志", "log")]
        ):
            w = btn(" " + t, None, ic, "nav")
            w.setCheckable(True)
            self.nav.addButton(w, i)
            nav.addWidget(w)
        self.nav.button(0).setChecked(True)
        nav.addStretch()
        self.ip_request = threading.Event()
        self.ip_running = False
        self.ip_btn = btn(" 检测出口 IP", self.check_ip, "monitor", "tool")
        self.ip_btn.setToolTip(
            "用独立 Chrome 测公网 IP，核对 Clash 线路。采集中点击会在下一次访问时检测。"
        )
        nav.addWidget(self.ip_btn)
        nav.addWidget(btn(" 数据目录", lambda: os.startfile(DATA), "folder", "tool"))
        self.settings = btn(" 采集设置", self.options, "filters")
        nav.addWidget(self.settings)
        self.viewport = QScrollArea()
        self.viewport.setWidgetResizable(True)
        self.viewport.setFrameShape(QFrame.NoFrame)
        self.viewport.setStyleSheet("QScrollArea{background:#f5f6f9}")
        surface = QWidget()
        surface.setObjectName("root")
        surface.setMinimumHeight(700)
        self.viewport.setWidget(surface)
        outer.addWidget(self.viewport, 1)
        self.body = layout(surface, pad=(32, 18, 32, 18), gap=15)
        heading = row(self.body)
        self.title = label("采集工作台", "title")
        heading.addWidget(self.title)
        self.status = label("●   就绪", "status")
        self.status.setFixedHeight(26)
        heading.addWidget(self.status)
        heading.addStretch()
        self.note = label("", "sub")
        heading.addWidget(self.note)
        self.go = btn(" 开始采集", self.start, "play", "primary")
        heading.addWidget(self.go)
        panel = QFrame()
        panel.setObjectName("card")
        self.body.addWidget(panel)
        strip = layout(panel, True, pad=(14, 8, 14, 8), gap=12)
        self.health = label("站点就绪", "field")
        self.health.setTextFormat(Qt.PlainText)
        strip.addWidget(self.health)
        strip.addStretch()
        self.metrics = label("", "sub")
        strip.addWidget(self.metrics)
        self.metrics.setToolTip(
            "近 60 分钟按本站点采集尝试统计，包含重试和工作区打开失败。成功指成功读页，不要求商品合格。今日新增按本机日期、站点、邮编和当前数据库统计，自 V7.7 开始累计。"
        )
        self.compose = QWidget()
        self.compose.setFixedHeight(303)
        self.body.addWidget(self.compose)
        pair = layout(self.compose, True, gap=16)
        left = card(pair, 56, pad=(21, 16, 21, 17), gap=12)
        line = row(left)
        line.addWidget(label("添加任务", "head"))
        line.addStretch()
        switch = QFrame()
        switch.setObjectName("switch")
        line.addWidget(switch)
        choices = layout(switch, True, 3, 2)
        self.kinds = QButtonGroup(self)
        self.edit = Drop()
        self.edit.setMinimumHeight(75)
        self.inputs = ["", ""]
        for i, t in enumerate(["关键词", "ASIN"]):
            b = btn(t, None, role="seg")
            b.setCheckable(True)
            self.kinds.addButton(b, i)
            choices.addWidget(b)
        self.kind = 1 if self.cfg["kind"] == "商品" else 0
        self.kinds.button(self.kind).setChecked(True)
        self.kinds.idClicked.connect(self.switch)
        self.edit.setMaximumHeight(160)
        left.addWidget(self.edit, 1)
        under = row(left)
        self.hint = label("", "sub")
        under.addWidget(self.hint)
        under.addStretch()
        self.lines = label("", "sub")
        under.addWidget(self.lines)
        self.edit.textChanged.connect(self.count)
        self.switch(self.kind)
        tools = row(left)
        self.upload = btn(" 导入文件", lambda: self.load(), "upload")
        tools.addWidget(self.upload)
        tools.addWidget(label("XLSX / CSV / TXT", "sub"))
        tools.addStretch()
        self.addbtn = btn(" 加入队列", self.add, "plus", "dark")
        tools.addWidget(self.addbtn)
        right = card(pair, 44, pad=(21, 14, 21, 13), gap=6)
        line = row(right)
        line.addWidget(label("采集环境", "head"))
        line.addStretch()
        self.extensions = btn(" 扩展管理", self.extension_menu, "box", "tool")
        line.addWidget(self.extensions)
        self.reload = btn(" 刷新用户", self.refresh_users, "refresh", "tool")
        line.addWidget(self.reload)
        right.addWidget(label("Chrome 用户环境", "field"))
        line = row(right, 7)
        self.profile = combo([])
        line.addWidget(self.profile, 1)
        self.open = btn(" 打开", self.open_user, "open")
        line.addWidget(self.open)
        line = row(right)
        self.site = combo([])
        for s, c in zip(("fr", "de", "es", "it"), ("法国", "德国", "西班牙", "意大利")):
            self.site.addItem(flags(s), f" {c}  ·  amazon.{s}", s)
        self.site.setCurrentIndex(max(0, self.site.findData(self.cfg["site"])))
        self.site.setIconSize(QSize(20, 14))
        field(line, "亚马逊站点", self.site, 3)
        self.zip = QLineEdit(self.cfg["zip"])
        self.zip.setValidator(QRegularExpressionValidator("[0-9]{0,5}"))
        field(line, "配送邮编", self.zip, 2)
        line = row(right)
        self.mode = combo([lean.MODE, "搜索和详情", "只搜索", "只采详情"])
        self.mode.setCurrentText(self.cfg["mode"])
        field(line, "采集模式", self.mode, 3)
        self.limit = combo([])
        self.limit.addItem("不限 · 至清空", 0)
        self.last_limit = int(self.cfg["limit"])
        for n in sorted({5, 10, 20, 50, 100, self.last_limit} - {0}):
            self.limit.addItem(f"{n} 页", n)
        self.limit.addItem("自定义页数…", -1)
        self.limit.setCurrentIndex(self.limit.findData(self.last_limit))
        self.limit.activated.connect(self.pick_limit)
        self.limit.setToolTip(
            "不限时处理当前模式下的全部待办，直到队列清空。仍可暂停，遇到验证或错误会停止。"
        )
        field(line, "本轮上限", self.limit, 2)
        self.tip = label("", "sub")
        self.tip.setTextFormat(Qt.PlainText)
        self.tip.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        right.addWidget(self.tip)
        self.refresh_users()
        self.profile.currentIndexChanged.connect(self.user_changed)
        self.results = QFrame()
        self.results.setObjectName("card")
        self.body.addWidget(self.results, 1)
        board = layout(self.results, pad=(20, 14, 20, 12), gap=8)
        line = row(board, 14)
        self.tlabel = label("任务队列", "head")
        line.addWidget(self.tlabel)
        self.stats = []
        self.stat_names = []
        for name in ("待搜索", "待采商品", "合格", "待核实 / 筛除"):
            n = label("0", "count")
            self.stats.append(n)
            if name == "合格":
                n.setStyleSheet("color:#008264")
            box = layout(h=True, gap=6)
            stat_label = label(name, "sub")
            self.stat_names.append(stat_label)
            box.addWidget(stat_label)
            box.addWidget(n)
            line.addLayout(box)
        line.addStretch()
        self.deleted = None
        self.undo_btn = btn("撤销删除", self.undo_delete, role="tool")
        self.undo_btn.setToolTip("恢复本次打开程序后最近删除的一批记录")
        line.addWidget(self.undo_btn)
        self.retry = btn(" 重新排队", self.requeue, "refresh", "tool")
        line.addWidget(self.retry)
        self.pool_btn = btn(" 商品池", self.pool_menu, "box")
        line.addWidget(self.pool_btn)
        self.export_btn = btn(" 导出 Excel", self.output, "down")
        line.addWidget(self.export_btn)
        self.toolbar = QWidget()
        board.addWidget(self.toolbar)
        line = layout(self.toolbar, True)
        self.filters = combo(
            [
                "全部任务",
                "待处理",
                "合格",
                "待核实 / 筛除",
                "搜索记录",
                "无结果",
                "待复查",
            ]
        )
        line.addWidget(self.filters)
        self.find = QLineEdit()
        self.find.setPlaceholderText("搜索标题、关键词或 ASIN")
        self.find.setClearButtonEnabled(True)
        line.addWidget(self.find, 1)
        line.addWidget(label("双击查看详情", "sub"))
        self.remove_btn = btn(
            " 删除所选",
            self.delete_selected,
            tip="Ctrl 或 Shift 多选，Delete 删除，Ctrl+A 选择当前页",
        )
        self.remove_btn.setIcon(icon("trash", "#be3f30"))
        self.remove_btn.setStyleSheet(
            "QPushButton:enabled{color:#b63828;border-color:#f4c6bc} QPushButton:hover:enabled{background:#fff1ef}"
        )
        line.addWidget(self.remove_btn)
        self.table = QTableWidget(0, 7)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.itemSelectionChanged.connect(self.update_actions)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.task_menu)
        self.delete_key = QShortcut(QKeySequence(Qt.Key_Delete), self.table)
        self.delete_key.setContext(Qt.WidgetShortcut)
        self.delete_key.activated.connect(self.delete_selected)
        board.addWidget(self.table, 1)
        self.table.setHorizontalHeaderLabels(
            [
                "状态",
                "ASIN / 关键词",
                "标题 / 搜索结果",
                "价格 EUR",
                "库存",
                "发货方",
                "预计送达",
            ]
        )
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.setAlternatingRowColors(True)
        self.table.setStyleSheet("QTableWidget{alternate-background-color:#fafbfc}")
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        for i, w in enumerate([105, 245, 200, 85, 90, 100, 145]):
            self.table.setColumnWidth(i, w)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.cellDoubleClicked.connect(self.show_detail)
        self.empty = QWidget()
        board.addWidget(self.empty, 1)
        emp = layout(self.empty, True, gap=20)
        emp.addStretch()
        art = label("")
        art.setPixmap(parcel())
        emp.addWidget(art)
        text = layout(gap=7)
        emp.addLayout(text)
        text.addStretch()
        self.empty_title = label("", "head")
        self.empty_sub = label("", "sub")
        text.addWidget(self.empty_title)
        text.addWidget(self.empty_sub)
        text.addStretch()
        emp.addStretch()
        self.foot = QWidget()
        board.addWidget(self.foot)
        line = layout(self.foot, True)
        self.total = label("", "sub")
        line.addWidget(self.total)
        line.addStretch()
        line.addWidget(btn("", lambda: self.refresh(self.page - 1), "back", "small"))
        self.pageinfo = label("", "sub")
        line.addWidget(self.pageinfo)
        line.addWidget(btn("", lambda: self.refresh(self.page + 1), "next", "small"))
        self.logs = QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setMaximumBlockCount(2000)
        self.body.addWidget(self.logs, 1)
        self.logs.hide()
        self.latest = label("", "sub")
        self.body.addWidget(self.latest)
        self.nav.idClicked.connect(self.navigate)
        self.filters.currentIndexChanged.connect(lambda: self.refresh(0))
        self.find.textChanged.connect(lambda: self.refresh(0))
        self.site.currentIndexChanged.connect(lambda: self.refresh(0))
        self.zip.textChanged.connect(lambda: self.refresh(0))
        self.zip.textChanged.connect(self.reset_ip)
        self.site.currentIndexChanged.connect(self.reset_ip)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(200)
        self.refresh_guard()
        self.mode.currentIndexChanged.connect(self.change_mode)
        self.change_mode(initial=True)
        for at, area, msg in reversed(
            self.db.execute(
                "SELECT * FROM events ORDER BY rowid DESC LIMIT 100"
            ).fetchall()
        ):
            self.logs.appendPlainText(at + "   " + area + "   " + msg)
        self.log("本地数据库已连接   ·   任务自动保存，按站点和邮编分开管理")
        if not chrome.CHROME:
            self.log("未找到 Google Chrome，请安装 Chrome 正式版并重启 V7。")
        elif (
            self.lean_mode()
            and not self.direct()
            and self.profile.currentData() in chrome.ISOLATED
            and len(self.zip.text()) == 5
        ):
            check = seller_status(self.cfg)
            if not check.startswith("已安装"):
                self.log(
                    "卖家精灵"
                    + check
                    + " · 可在「扩展管理」安装，或在「采集设置」关闭辅助判断。"
                )

    def switch(self, i):
        if i == self.kind and self.edit.toPlainText():
            return
        self.inputs[self.kind] = self.edit.toPlainText()
        self.kind = i
        self.edit.setPlainText(self.inputs[i])
        self.edit.setPlaceholderText(
            (
                "输入或粘贴关键词，每行一个\n例如  cafetière italienne",
                "输入或粘贴 ASIN，每行一个\n例如  B077BDWKPV",
            )[i]
        )
        self.hint.setText("也可以将文件拖到输入框内")
        self.count()

    def count(self):
        self.lines.setText(
            f"{sum(bool(x.strip()) for x in self.edit.toPlainText().splitlines())} 条"
        )

    def refresh_users(self):
        old = self.profile.currentData() or self.cfg["profile"]
        self.profile.blockSignals(True)
        self.profile.clear()
        for k, v in chrome.profiles().items():
            self.profile.addItem(
                icon("monitor" if k in chrome.ISOLATED else "user"), v, k
            )
        if self.profile.findData(old) < 0:
            old = "默认"
        self.profile.setCurrentIndex(self.profile.findData(old))
        self.profile.blockSignals(False)
        self.user_changed()

    def user_changed(self):
        k = self.profile.currentData()
        self.open.setEnabled(bool(k))
        self.extensions.setEnabled(k in chrome.ISOLATED)
        self.extensions.setToolTip(
            "为当前站点及邮编的独立工作区安装、管理浏览器扩展"
            if k in chrome.ISOLATED
            else "请先选择 V7 独立工作区"
        )
        self.reset_ip()
        if k:
            self.cfg["profile"] = k
            if hasattr(self, "results"):
                self.persist()

    def reset_ip(self, *args):
        isolated = self.profile.currentData() in chrome.ISOLATED
        self.ip_btn.setEnabled(isolated and not self.busy)
        self.stats_at = 0
        self.tip.setToolTip("")
        self.tip.setText(
            "出口 IP · 未检测    点击顶部「检测出口 IP」"
            if isolated
            else "出口 IP 检测仅支持独立 Chrome 工作区。"
        )

    def attach_ip(self, cfg):
        if cfg["profile"] not in chrome.ISOLATED:
            return
        self.ip_running = True
        self.tip.setToolTip("")
        self.ip_btn.setEnabled(True)
        if not cfg.get("auto_ip", True):
            self.tip.setText("出口 IP · 自动检测已关闭，可手动检测")
        if cfg.get("auto_ip", True):
            self.ip_request.set()
            self.tip.setText("出口 IP · 等待浏览器连接")
        cfg["_ip_request"] = self.ip_request
        cfg["_ip_output"] = self.q.put

    def refresh_guard(self):
        self.stats_at = time.monotonic() + 0.9
        site = self.site.currentData()
        try:
            row = protection.state(self.guard_db, site)
            stats = protection.summary(self.guard_db, site)
            day = self.db.execute(
                "SELECT n FROM daily_added WHERE area=? AND day=?",
                (self.area(), stamp()[:10]),
            ).fetchone()
        except sqlite3.Error:
            self.health.setText("保护记录暂不可读")
            self.metrics.clear()
            return
        wait = protection.remaining(row)
        streak = row["streak"]
        if row["manual"]:
            title = "需人工确认"
        elif wait and streak:
            title = "站点熔断" if streak >= 3 else "退避等待"
        elif wait:
            title = row["reason"]
        elif row["slow"]:
            title = "恢复降速"
        else:
            title = "站点就绪"
        if streak:
            code = re.search(r"HTTP (\d{3})", row["reason"])
            if code:
                title += " · " + code[1]
        if wait:
            title += "  " + protection.duration(wait)
        if streak:
            title += f"  ·  连续异常 {streak}"
        self.health.setText(title)
        self.health.setStyleSheet(
            "color:#b54708;font-weight:600"
            if streak or row["manual"]
            else "color:#087968;font-weight:600"
        )
        self.health.setToolTip(
            row["reason"]
            if wait or streak
            else (
                f"连续成功 {row['slow']} 页后恢复常规间隔"
                if row["slow"]
                else "当前站点没有待执行的退避"
            )
        )
        n = stats["n"]
        rate = f"{stats['ok'] / n:.1%}" if n else "—"
        avg = f"{stats['avg']:.1f}s" if n else "—"
        self.metrics.setText(
            f"近 1 小时  {n} 次  ·  成功 {rate}  ·  均时 {avg}  ·  429  {stats['limited'] or 0}  ·  503  {stats['unavailable'] or 0}  ·  超时 {stats['timeout'] or 0}   |   今日新增 {day[0] if day else 0:,} ASIN"
        )

    def blocked_check(self):
        row = protection.state(self.guard_db, self.site.currentData())
        if row["streak"] and protection.remaining(row):
            self.warn(
                f"{row['reason']}，请等待 {protection.duration(protection.remaining(row))} 后再访问。"
            )
            return True
        return False

    def check_ip(self):
        if self.blocked_check():
            return
        if self.profile.currentData() not in chrome.ISOLATED:
            return
        if self.busy:
            if self.ip_running:
                self.ip_request.set()
                self.tip.setToolTip("")
                self.tip.setText("出口 IP · 下一次访问时检测")
                self.log("已请求出口 IP 检测，等待下一次访问")
            return
        if len(self.zip.text()) != 5:
            return self.warn("请先填写 5 位邮编")
        self.persist()
        cfg = dict(self.cfg, area=self.area())
        self.stop.clear()
        self.setbusy(True)
        self.status.setText("●   检测中")
        self.go.setText(" 取消检测")
        self.tip.setToolTip("")
        self.tip.setText("正在检测独立 Chrome 出口 IP…")

        def worker():
            try:
                with workspace(cfg) as tab:
                    info = exit_ip.measure(tab, cfg["site"], True, self.stop)
                self.q.put(info)
                msg = "出口 IP 检测结束 · " + info["state"]
            except Exception:
                self.q.put({"ip": "", "state": "工作区打开失败"})
                msg = "打开失败 · 请检查 Chrome 安装及工作区占用情况"
            self.q.put((cfg["area"], msg))

        threading.Thread(target=worker, daemon=True).start()

    def display_ip(self, info):
        node = info.get("node", "未获取")
        node_line = "亚马逊节点  " + node
        reason = info.get("reason", "")
        if reason and node == "未获取":
            node_line += " · " + reason
        details = "，".join(info.get("chains", []))
        if reason:
            details += " " + reason
        when = info.get("time", "")
        if info["ip"]:
            label_ip = "出口 IP" if info["state"] == "同线路参考" else "检测站 IP"
            line = f"{label_ip}  {info['ip']}  ·  {info['state']}  ·  {when}"
            note = (
                f"{info['source']} 返回的公网 IP，仅供参考，无法确认亚马逊收到的 IP。"
            )
        else:
            line = f"出口 IP · {info['state']}  {when}"
            note = "可稍后重试"
        short = self.tip.fontMetrics().elidedText(
            node_line, Qt.ElideRight, max(250, self.tip.width() - 6)
        )
        self.tip.setText(short + "\n" + line)
        self.tip.setToolTip(f"{info.get('host', '')}  {details}\n{line}\n{note}")
        self.log(
            f"{node_line}  ·  {line}  {info.get('source', '')}"
            + (f" · {reason}" if reason and node != "未获取" else "")
        )

    def extension_menu(self):
        if self.busy or self.profile.currentData() not in chrome.ISOLATED:
            return
        if len(self.zip.text()) != 5:
            return self.warn("请先填写 5 位邮编")
        self.persist()
        d = QDialog(self)
        d.setWindowTitle("扩展管理")
        d.setFixedWidth(488)
        v = layout(d, pad=22, gap=15)
        v.addWidget(label("独立工作区扩展", "title"))
        v.addWidget(
            label(
                self.profile.currentText()
                + "    /    amazon."
                + self.area().replace("-", "    /    "),
                "field",
            )
        )
        panel = card(v, pad=16)
        line = row(panel)
        line.addWidget(label("卖家精灵", "head"))
        line.addStretch()
        state = seller_status(self.cfg)
        line.addWidget(label(state, "status" if state.startswith("已安装") else "note"))
        tip = label(
            "安装仅适用于上方工作区。请在 Chrome 中核对扩展权限并确认，完成后关闭工作区。",
            "sub",
        )
        tip.setWordWrap(True)
        panel.addWidget(tip)

        def start(action):
            d.accept()
            self.open_user(extension=action)

        panel.addWidget(
            btn(
                "查看卖家精灵商店页" if state.startswith("已安装") else "安装卖家精灵",
                lambda: start("seller"),
                "open",
                "primary",
            )
        )
        line = row(v)
        line.addWidget(btn("Chrome 应用商店", lambda: start("store"), "open"))
        line.addWidget(btn("管理已安装扩展", lambda: start("manage"), "filters"))
        v.addWidget(
            label("扩展管理不会启动采集。安装状态不代表已登录或获得数据权限。", "sub")
        )
        d.exec()

    def open_user(self, checked=False, *, extension=None):
        if not extension and self.blocked_check():
            return
        if self.busy:
            return
        if self.profile.currentData() in chrome.ISOLATED:
            if len(self.zip.text()) != 5:
                return self.warn("请先填写 5 位邮编")
            self.persist()
            cfg = dict(self.cfg, area=self.area())
            self.stop.clear()
            self.setbusy(True)
            if not extension:
                self.attach_ip(cfg)
            self.go.setText(" 关闭工作区")
            self.status.setText("●   扩展管理" if extension else "●   手动查看")
            self.log("正在打开 " + self.profile.currentText() + " · 不执行采集")

            def worker():
                try:
                    if extension:
                        msg = extension_window(cfg, self.stop, self.q.put, extension)
                    else:
                        msg = preview(cfg, self.stop, self.q.put)
                except Exception as exc:
                    msg = (
                        "打开失败 · "
                        + str(exc).split("\n")[0][:180]
                        + "。请检查该工作区是否已被占用。"
                    )
                self.q.put((cfg["area"], msg))

            threading.Thread(target=worker, daemon=True).start()
            return
        try:
            subprocess.Popen(
                chrome.command(
                    self.profile.currentData(),
                    "https://www.amazon." + self.site.currentData() + "/",
                )
            )
        except Exception as x:
            self.warn(x)

    def lean_mode(self):
        return self.mode.currentText() == lean.MODE

    def direct(self):
        return self.lean_mode() and not self.cfg["seller_assist"]

    def change_mode(self, index=None, initial=False):
        light = self.lean_mode()
        if not initial:
            self.db.close()
            self.db = database(light)
            self.deleted = None
        if light:
            self.kinds.button(0).setChecked(True)
            if self.kind != 0:
                self.switch(0)
        for idx in (1, 3):
            self.stat_names[idx].setVisible(not light)
            self.stats[idx].setVisible(not light)
        self.filters.view().setRowHidden(3, light)
        self.kinds.button(1).setVisible(not light)
        self.kinds.button(1).setEnabled(not light)
        self.kinds.button(1).setToolTip(
            "本模式只输入关键词，不打开详情页" if light else ""
        )
        for col in (3, 4, 5, 6):
            self.table.setColumnHidden(col, light)
        self.table.horizontalHeaderItem(2).setText(
            "筛选结果 / 来源关键词" if light else "标题 / 搜索结果"
        )
        self.pool_btn.setVisible(light)
        self.export_btn.setText(" 导出 ASIN" if light else " 导出 Excel")
        result_label = "已收录" if self.direct() else "合格"
        self.filters.setItemText(2, result_label)
        self.stat_names[2].setText(result_label)
        self.hint.setText(
            "搜索页全部 ASIN 去重收录，不做商品筛选"
            if self.direct()
            else "仅搜索页 · 只保留 AMZ / FBA，排除缺货和仅剩提示"
            if light
            else "也可以将文件拖到输入框内"
        )
        self.filters.setCurrentIndex(0)
        self.find.clear()
        self.summary()
        self.refresh()
        if not initial:
            self.persist()
            self.log(
                "已切换至 " + self.mode.currentText() + "，ASIN 模式使用独立结果库。"
            )

    def summary(self):
        c = self.cfg
        page_note = (
            (f"每词 {c['pages']} 页" if int(c["pages"]) else "每词不限页") + "   ·   "
            if self.mode.currentText() != "只采详情"
            else ""
        )
        if self.direct():
            self.note.setText(
                page_note
                + f"ASIN 直采    ·    仅去重    ·    起始 {c['interval']}s · 页后 {c['rest']}s   "
            )
            return
        self.note.setText(
            page_note
            + f"€{c['low']} – {c['high']}    ·    "
            + (f"{c['days']} 天内送达" if int(c["days"]) else "不限时效")
            + f"    ·    起始 {c['interval']}s · 页后 {c['rest']}s   "
        )

    def navigate(self, i):
        self.compose.setVisible(i == 0)
        self.logs.setVisible(i == 2)
        self.results.setVisible(i != 2)
        self.title.setText(["采集工作台", "商品库", "运行日志"][i])
        self.tlabel.setText("商品记录" if i == 1 else "任务队列")
        self.viewport.verticalScrollBar().setValue(0)
        self.note.setVisible(i == 0)
        self.go.setVisible(i == 0 or self.busy)
        self.find.clear()
        self.filters.setCurrentIndex(0)
        self.refresh(0)

    def area(self):
        return self.site.currentData() + "-" + self.zip.text()

    def warn(self, e):
        QMessageBox.warning(self, "Parcel", str(e))

    def log(self, s):
        msg = stamp() + "    " + self.area() + "    " + s
        self.logs.appendPlainText(msg)
        self.latest.setText(
            self.latest.fontMetrics().elidedText(
                msg, Qt.ElideRight, max(self.width() - 100, 700)
            )
        )

    def refresh(self, page=0):
        if self.lean_mode():
            auto = pool.settings(self.cfg, self.area()).get("auto", False)
            self.pool_btn.setText(" 商品池 · 自动" if auto else " 商品池")

        if self.nav.checkedId() == 2:
            return
        area = self.area()
        lib = self.nav.checkedId() == 1
        product = "直采" if self.direct() else "商品"
        counts = [0] * 4
        total = 0
        for k, s, n in self.db.execute(
            "SELECT kind,state,count(*) FROM tasks WHERE area=? GROUP BY kind,state",
            (area,),
        ):
            if k not in ("搜索", product):
                continue
            total += n
            if k == "搜索" and s != "待处理":
                continue
            counts[
                0
                if k == "搜索"
                else 1
                if s == "待处理"
                else 2
                if s in ("合格", "已收录")
                else 3
            ] += n
        for w, n in zip(self.stats, counts):
            w.setText(f"{n:,}")
        clause = [
            "1",
            "state='待处理'",
            "state IN ('合格','已收录')",
            "kind='商品' AND state NOT IN ('待处理','合格')",
            "kind='搜索'",
            "state='无结果'",
            "state='待复查'",
        ][self.filters.currentIndex()]
        query = " FROM tasks WHERE area=? AND " + clause
        query += " AND kind=?" if lib else " AND kind IN ('搜索',?)"
        for ix in (4, 5, 6):
            self.filters.view().setRowHidden(ix, lib)
        args = [area, product]
        if self.find.text().strip():
            query += " AND (instr(lower(key),lower(?)) OR instr(lower(json_extract(payload,'$.title')),lower(?)))"
            args.extend([self.find.text().strip()] * 2)
        n = self.db.execute("SELECT count(*)" + query, args).fetchone()[0]
        pages = max(1, (n + 99) // 100)
        self.page = max(0, min(pages - 1, page))
        self.pageinfo.setText(f"{self.page + 1} / {pages}")
        self.total.setText(f"amazon.{area}     ·     共 {n} 条")
        self.foot.setVisible(n > 0)
        self.table.setVisible(n > 0)
        self.empty.setVisible(not n)
        self.toolbar.setVisible(bool(total))
        self.retry.setVisible(n > 0)
        self.empty_title.setText(
            "暂无匹配记录" if total else "商品库还是空的" if lib else "队列中还没有任务"
        )
        self.empty_sub.setText(
            "试试更换筛选条件或搜索内容。"
            if total
            else (
                "完成采集后，在这里查看当前模式的 ASIN。"
                if self.lean_mode()
                else "完成采集后，在这里查看商品详情。"
            )
            if lib
            else (
                "在上方输入关键词或导入文件，筛选后只导出 ASIN。"
                if self.lean_mode()
                else "在上方输入关键词或 ASIN，加入队列后即可开始。"
            )
        )
        self.table.setRowCount(0)
        for i, t in enumerate(
            self.db.execute(
                "SELECT rowid,*"
                + query
                + " ORDER BY updated DESC,rowid DESC LIMIT 100 OFFSET ?",
                args + [self.page * 100],
            )
        ):
            self.table.insertRow(i)
            d = json.loads(t["payload"] or "{}")
            for j, v in enumerate(
                [
                    t["state"],
                    t["key"],
                    d.get("title") or (t["source"] if self.lean_mode() else ""),
                    d.get("eur"),
                    d.get("stock"),
                    d.get("ship"),
                    d.get("eta"),
                ]
            ):
                it = QTableWidgetItem(str(v if v is not None else "—"))
                it.setData(Qt.UserRole, t["rowid"])
                it.setToolTip(it.text())
                if j == 0:
                    it.setForeground(
                        QColor(
                            "#008264"
                            if v in ("合格", "已收录")
                            else "#bf5825"
                            if v == "待处理"
                            else "#59677c"
                        )
                    )
                self.table.setItem(i, j, it)
        self.update_actions()

    def pick_limit(self, index):
        value = self.limit.itemData(index)
        if value == -1:
            value, confirmed = QInputDialog.getInt(
                self,
                "自定义页数",
                "本轮最多处理的搜索页和详情页总数",
                self.last_limit or 5,
                1,
                100000,
            )
            if not confirmed:
                value = self.last_limit
            if self.limit.findData(value) < 0:
                self.limit.insertItem(self.limit.count() - 1, f"{value} 页", value)
            self.limit.setCurrentIndex(self.limit.findData(value))
        self.last_limit = value
        self.persist()
        self.log(
            "本轮不限页数，直到当前模式的队列清空。遇到验证或错误会停止。"
            if not value
            else f"本轮最多处理 {value} 页。"
        )

    def persist(self):
        self.cfg.update(
            site=self.site.currentData(),
            zip=self.zip.text(),
            mode=self.mode.currentText(),
            kind=["搜索", "商品"][self.kind],
            limit=str(self.last_limit),
        )
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.cfg, ensure_ascii=False), "utf8")
        tmp.replace(self.file)

    def load(self, path=None):
        if not path:
            path = QFileDialog.getOpenFileName(
                self, "导入任务", str(ROOT), "采集文件 (*.xlsx *.csv *.txt)"
            )[0]
        if path:
            try:
                vals = readfile(path, ["搜索", "商品"][self.kind])
                self.edit.appendPlainText("\n".join(vals))
                self.log(f"已读取 {len(vals)} 条，请确认后加入队列")
            except Exception as x:
                self.warn(x)

    def add(self):
        keys = [s.strip() for s in self.edit.toPlainText().splitlines() if s.strip()]
        if not keys:
            return self.warn("请先输入关键词或 ASIN，或选择文件。")
        if len(self.zip.text()) != 5:
            return self.warn("请填写 5 位邮编")
        try:
            with self.db:
                n = push(self.db, self.area(), ["搜索", "商品"][self.kind], keys)
            self.edit.clear()
            self.inputs[self.kind] = ""
            self.persist()
            self.find.clear()
            self.filters.setCurrentIndex(0)
            self.refresh()
            self.log(f"新加入 {n} 条，跳过 {len(keys) - n} 条重复任务")
            return True
        except Exception as x:
            self.warn(x)

    def pool_menu(self):
        if self.busy or not self.lean_mode():
            return
        if len(self.zip.text()) != 5:
            return self.warn("请填写 5 位邮编")
        area = self.area()
        assist = not self.direct()
        key = pool.scope(area, assist)
        service = pool.settings(self.cfg, area)
        d = QDialog(self)
        d.setWindowTitle("商品池")
        d.setFixedWidth(500)
        form = layout(d, pad=22, gap=14)
        form.addWidget(label("发送到商品池", "head"))
        form.addWidget(
            label(
                f"amazon.{area}    ·    "
                + ("合格 ASIN" if assist else "全部直采 ASIN（未经筛选）"),
                "field",
            )
        )
        form.addWidget(label("服务地址", "field"))
        address = QLineEdit(service.get("url", pool.DEFAULT))
        address.setObjectName("poolUrl")
        form.addWidget(address)
        stats = label("", "field")
        form.addWidget(stats)
        auto = QCheckBox("每页采集完成后自动发送，含历史待发送结果")
        auto.setObjectName("poolAuto")
        auto.setChecked(service.get("auto", False))
        form.addWidget(auto)
        tip = label(
            "仅发送当前站点、邮编和模式的 ASIN。直接提交，不向商品池查重。每批最多 100 条，未确认的批次可补发。",
            "sub",
        )
        tip.setWordWrap(True)
        form.addWidget(tip)
        line = row(form)
        line.addWidget(btn("取消", d.reject))
        line.addStretch()
        line.addWidget(btn("保存设置", lambda: apply(False)))
        submit = btn("保存并发送", lambda: apply(True), role="primary")
        line.addWidget(submit)

        def update():
            try:
                url = pool.endpoint(address.text())
                n = pool.pending(self.db, url, area, assist, count=True)
                stats.setText(f"待发送  {n:,} 条    ·    按当前地址的本地回执统计")
                submit.setEnabled(n > 0)
            except ValueError:
                stats.setText("请填写服务根地址或完整的收池接口地址")
                submit.setEnabled(False)

        def apply(now):
            try:
                url = pool.endpoint(address.text())
            except ValueError as exc:
                return self.warn(exc)
            self.cfg.setdefault("pool_services", {})[key] = {
                "url": url,
                "auto": auto.isChecked(),
            }
            self.persist()
            self.refresh(self.page)
            d.accept()
            if not now:
                self.log("商品池设置已保存 · " + key)
                return
            self.stop.clear()
            self.setbusy(True)
            self.status.setText("●   发送中")
            self.go.setText(" 暂停发送")

            def worker():
                try:
                    with closing(database(True)) as db:
                        n = pool.send(db, url, area, assist, self.q.put, self.stop)
                    state = "已暂停" if self.stop.is_set() else "发送完成"
                    msg = f"商品池 · {state}，本次确认 {n} 条"
                except Exception as exc:
                    msg = f"已停止 · 商品池发送失败 · {exc}"
                self.q.put((area, msg))

            threading.Thread(target=worker, daemon=True).start()

        address.textChanged.connect(update)
        address.textEdited.connect(lambda: auto.setChecked(False))
        update()
        d.exec()

    def options(self):
        d = QDialog(self)
        d.setWindowTitle("采集设置")
        d.setFixedWidth(570)
        form = layout(d, pad=20, gap=7)
        form.addWidget(label("访问与翻页", "head"))
        controls = {}
        if self.lean_mode():
            line = row(form)
            for k, t in [
                ("free_fr", "Amazon 免费配送（法国站）"),
                ("bestsellers", "按畅销排序"),
            ]:
                w = controls[k] = QCheckBox(t)
                w.setObjectName(k)
                w.setChecked(self.cfg[k])
                line.addWidget(w)
            controls["free_fr"].setEnabled(self.site.currentData() == "fr")
        unlimited = QCheckBox("不限页数，直到没有下一页")
        unlimited.setObjectName("allKeywordPages")
        unlimited.setChecked(int(self.cfg["pages"]) == 0)
        for group in [
            [
                ("pages", "每个关键词最多页数"),
                ("interval", "起始间隔（秒）"),
                ("rest", "页后休息（秒）"),
                ("wait", "渲染等待（秒）"),
            ],
            [
                ("low", "最低价 EUR"),
                ("high", "最高价 EUR"),
                ("days", "送达天数，0 不限"),
            ],
            [("exclude", "标题排除词，用逗号分隔")],
        ]:
            if group[0][0] == "low":
                form.addWidget(label("商品筛选", "head"))
                if self.lean_mode():
                    line = row(form)
                    assist = controls["seller_assist"] = QCheckBox("卖家精灵辅助判断")
                    assist.setObjectName("seller_assist")
                    assist.setChecked(self.cfg["seller_assist"])
                    line.addWidget(assist)
                    status = label("", "sub")
                    line.addWidget(status)
                    adapt = controls["adaptive_delivery"] = QCheckBox(
                        "配送识别率偏低时放慢滚动并复查"
                    )
                    adapt.setObjectName("adaptiveDelivery")
                    adapt.setChecked(self.cfg["adaptive_delivery"])
                    adapt.setToolTip(
                        "至少 10 件时启用。确认不足 50% 的页可补采。自动刷新及重启还需开启独立 Chrome 自动恢复。"
                    )
                    form.addWidget(adapt)
            line = row(form)
            for k, t in group:
                controls[k] = QLineEdit(str(self.cfg[k]))
                field(line, t, controls[k])
                if k == "rest":
                    controls[k].setObjectName("pageRest")
                    controls[k].setToolTip(
                        "页面读完后至少等待这些秒数，可填 0。与起始间隔同时生效，取较晚的时间。"
                    )
            if group[0][0] == "pages":
                page_edit = controls["pages"]
                page_edit.setObjectName("keywordPages")
                if unlimited.isChecked():
                    page_edit.setText(str(self.cfg.get("last_pages", 1)))

                def toggle(active):
                    page_edit.setDisabled(active)
                    if active:
                        page_edit.setProperty("previous", page_edit.text())
                        page_edit.setText("不限")
                    else:
                        page_edit.setText(page_edit.property("previous") or "1")

                unlimited.toggled.connect(toggle)
                toggle(unlimited.isChecked())
                form.addWidget(unlimited)
                recover = controls["auto_recover"] = QCheckBox(
                    "独立 Chrome 自动恢复 · 最多重试 3 次，必要时重启浏览器"
                )
                recover.setObjectName("autoRecover")
                recover.setChecked(self.cfg["auto_recover"])
                recover.setToolTip(
                    "网络重试至少等待 10、30 秒，连续第三次异常暂停至少 15 分钟。暂停采集保留冷却时间。"
                )
                form.addWidget(recover)
                auto_ip = controls["auto_ip"] = QCheckBox(
                    "独立工作区打开和采集时自动检测出口 IP"
                )
                auto_ip.setChecked(self.cfg["auto_ip"])
                auto_ip.setToolTip(
                    "使用 ipify 或 checkip.amazonaws.com，并只读比对 Clash Verge 连接。可关闭后手动检测。"
                )
                form.addWidget(auto_ip)
                form.addWidget(
                    label("每个关键词独立翻页，仍受主界面「本轮上限」控制。", "sub")
                )
        if self.lean_mode():
            tip = label("", "sub")
            form.addWidget(tip)

            def sync_assist(active):
                adapt.setEnabled(active)
                for key in ("low", "high", "days", "exclude"):
                    controls[key].setEnabled(active)
                state = "已关闭 · 全部去重收录"
                if active:
                    try:
                        state = seller_status(
                            dict(
                                self.cfg,
                                profile=self.profile.currentData(),
                                site=self.site.currentData(),
                                zip=self.zip.text(),
                            )
                        )
                    except ValueError:
                        state = "请选独立工作区并核对邮编"
                status.setText(state)
                tip.setText(
                    "仅 AMZ / FBA，排除缺货及低库存。普通或加急任一达标即可。"
                    if active
                    else "仅去重，不判断价格、标题、库存、时效或配送方式。"
                )

            assist.toggled.connect(sync_assist)
            sync_assist(assist.isChecked())
        for k, t in (
            []
            if self.lean_mode()
            else [
                ("stock", "只保留库存充足的商品"),
                ("amazon", "只保留 Amazon 发货的商品"),
            ]
        ):
            controls[k] = QCheckBox(t)
            controls[k].setChecked(self.cfg[k])
            form.addWidget(controls[k])
        form.addWidget(label("设置仅影响后续采集，已保存的商品不受影响。", "sub"))

        def apply():
            c = {
                k: w.isChecked() if isinstance(w, QCheckBox) else w.text().strip()
                for k, w in controls.items()
            }
            if not c.get("seller_assist", True):
                for key in ("low", "high", "days", "exclude"):
                    c[key] = self.cfg[key]
            if unlimited.isChecked():
                prev = page_edit.property("previous") or ""
                c["last_pages"] = (
                    prev
                    if re.fullmatch("[0-9]{1,6}", prev) and 0 < int(prev) <= 100000
                    else "1"
                )
                c["pages"] = "0"
            try:
                if (
                    any(
                        not int(
                            k not in ("days", "rest")
                            and not (k == "pages" and unlimited.isChecked())
                        )
                        <= int(c[k])
                        <= 100000
                        for k in ("pages", "wait", "interval", "rest", "days")
                    )
                    or not 0 <= float(c["low"]) <= float(c["high"]) < math.inf
                ):
                    raise ValueError
            except ValueError:
                return self.warn(
                    "请检查价格区间、天数、页数和间隔。页后休息可为 0，起始间隔与渲染等待须为正整数。"
                )
            self.cfg.update(c)
            self.persist()
            if self.lean_mode():
                self.change_mode(initial=True)
            else:
                self.summary()
            d.accept()

        line = row(form)
        line.addStretch()
        line.addWidget(btn("取消", d.reject))
        line.addWidget(btn("保存设置", apply, role="primary"))
        d.exec()

    def start(self):
        if self.busy:
            self.stop.set()
            self.go.setEnabled(False)
            self.status.setText("正在暂停")
            return
        if (
            not self.profile.currentData()
            or self.profile.currentData() not in chrome.profiles()
        ):
            return self.warn("请选择可用的 Chrome 环境")
        if len(self.zip.text()) != 5:
            return self.warn("请填写 5 位邮编")
        if self.lean_mode() and self.profile.currentData() not in chrome.ISOLATED:
            return self.warn("请使用 V7 独立工作区。")
        if self.edit.toPlainText().strip() and not self.add():
            return
        self.persist()
        cfg = self.cfg.copy()
        cfg["area"] = self.area()
        try:
            for k in ("limit", "wait", "interval", "rest", "days", "pages"):
                cfg[k] = int(cfg[k])
            for k in ("low", "high"):
                cfg[k] = float(cfg[k])
        except ValueError:
            return self.warn("请检查采集设置")
        cfg["exclude"] = [
            x.strip() for x in re.split("[,，]", cfg["exclude"]) if x.strip()
        ]
        guard = protection.Guard(self.guard_db, cfg["site"])
        if guard.row["manual"]:
            if self.blocked_check():
                return
            if (
                QMessageBox.question(
                    self,
                    "站点保护",
                    guard.row["reason"]
                    + "。请先人工检查站点，确认已恢复且允许访问后再继续。是否低速恢复当前任务？",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return
            guard.acknowledge()
        self.stop.clear()
        self.setbusy(True)
        self.attach_ip(cfg)

        def worker():
            try:
                msg = run(cfg, self.stop, self.q.put)
            except Exception as e:
                msg = "已停止 · " + str(e).split("\n")[0][:250]
                (DATA / "last_error.log").write_text(traceback.format_exc(), "utf8")
            self.q.put((cfg["area"], msg))

        threading.Thread(target=worker, daemon=True).start()

    def setbusy(self, b):
        self.busy = b
        self.ip_running = False
        self.ip_request.clear()
        self.ip_btn.setEnabled(not b and self.profile.currentData() in chrome.ISOLATED)
        if not b and self.tip.text().startswith(("出口 IP · 等待", "出口 IP · 下一次")):
            self.reset_ip()
        self.update_actions()
        self.go.setEnabled(True)
        self.go.setVisible(b or self.nav.checkedId() == 0)
        for w in [self.compose, self.retry, self.settings, self.pool_btn]:
            w.setEnabled(not b)
        self.go.setText(" 暂停采集" if b else " 开始采集")
        self.go.setIcon(icon("pause" if b else "play", "white"))
        self.status.setText("●   采集中" if b else "●   就绪")

    def poll(self):
        changed = False
        while not self.q.empty():
            msg = self.q.get()
            if isinstance(msg, dict) and "ip" in msg:
                self.display_ip(msg)
                continue
            if isinstance(msg, tuple):
                area, msg = msg
                self.setbusy(False)
                if msg.startswith(("已停止", "打开失败")):
                    self.status.setText("●   已停止")
                with self.db:
                    self.db.execute(
                        "INSERT INTO events VALUES(?,?,?)", (stamp(), area, msg)
                    )
            if self.busy and not self.stop.is_set():
                if msg.startswith("自动恢复 ·"):
                    self.status.setText("●   等待重试")
                elif msg.startswith(
                    ("已恢复 ·", "待复查  ", "正在打开 V7 独立 Chrome")
                ):
                    self.status.setText("●   采集中")
            if msg.startswith("等待查看 · "):
                self.status.setText("●   已停止，等待查看")
                self.go.setText(" 关闭工作区")
            self.log(msg)
            changed |= (
                not self.busy
                or msg.startswith(("已搜索", "无结果", "待复查", "合格", "商品池 ·"))
                or not self.lean_mode()
            )
        if changed:
            self.refresh(self.page)
        if changed or time.monotonic() >= self.stats_at:
            self.refresh_guard()

    def update_actions(self):
        n = len(self.table.selectionModel().selectedRows())
        self.remove_btn.setEnabled(bool(n) and not self.busy)
        self.remove_btn.setText(f" 删除所选 ({n})" if n else " 删除所选")
        self.undo_btn.setVisible(bool(self.deleted and self.deleted[0] == self.area()))
        self.undo_btn.setEnabled(not self.busy)

    def task_menu(self, pos):
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        if not self.table.selectionModel().isRowSelected(idx.row(), idx.parent()):
            self.table.selectRow(idx.row())
        menu = QMenu(self)
        details = menu.addAction("查看详情")
        again = menu.addAction("重新排队")
        menu.addSeparator()
        remove = menu.addAction(icon("trash", "#be3f30"), "删除所选任务\tDelete")
        remove.setEnabled(not self.busy)
        again.setEnabled(not self.busy)
        action = menu.exec(self.table.viewport().mapToGlobal(pos))
        if action == remove:
            self.delete_selected()
        elif action == again:
            self.requeue()
        elif action == details and self.table.item(idx.row(), 0):
            self.show_detail(idx.row(), 0)
        menu.deleteLater()

    def confirm_delete(self, area, rows):
        n = len(rows)
        products = sum(r["kind"] != "搜索" for r in rows)
        info = [f"{area}   ·   搜索页 {n - products} 条，商品 {products} 条"]
        if products:
            info.append("选中的商品及其详情将同时从商品库移除。")
        if products < n:
            info.append("只删除选中的搜索页，其他页及未选中的商品不受影响。")
        info.append("可在本次打开程序期间撤销最近一批删除。")
        box = QMessageBox(self)
        box.setWindowTitle("删除所选任务")
        box.setTextFormat(Qt.PlainText)
        box.setText(f"确认删除选中的 {n} 条记录？")
        box.setInformativeText("\n".join(info))
        box.setDetailedText(
            "\n".join(
                r["key"]
                + (f" · 第 {r['page']} 页" if r["kind"] == "搜索" else "")
                + " · "
                + r["state"]
                for r in rows
            )
        )
        cancel = box.addButton("取消", QMessageBox.RejectRole)
        confirm = box.addButton("确认删除", QMessageBox.DestructiveRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() == confirm

    def delete_selected(self):
        if self.busy:
            return
        ids = [
            self.table.item(x.row(), 0).data(Qt.UserRole)
            for x in self.table.selectionModel().selectedRows()
        ]
        if not ids:
            return
        area = self.area()
        params = ",".join("?" for _ in ids)
        clause = f"area=? AND rowid IN ({params})"
        rows = self.db.execute(
            "SELECT * FROM tasks WHERE " + clause, [area, *ids]
        ).fetchall()
        if not rows or not self.confirm_delete(area, rows):
            return
        try:
            with self.db:
                tags = self.db.execute(
                    "SELECT area,asin,kw FROM tags WHERE area=? AND asin IN (SELECT key FROM tasks WHERE kind='商品' AND "
                    + clause
                    + ")",
                    [area, area, *ids],
                ).fetchall()
                self.db.executemany(
                    "DELETE FROM tags WHERE area=? AND asin=? AND kw=?", tags
                )
                self.db.execute("DELETE FROM tasks WHERE " + clause, [area, *ids])
        except Exception as exc:
            return self.warn(exc)
        self.deleted = (area, rows, tags)
        self.refresh(self.page)
        self.log(f"已删除 {len(rows)} 条记录，可点击「撤销删除」恢复。")

    def undo_delete(self):
        if self.busy or not self.deleted or self.deleted[0] != self.area():
            return
        area, rows, tags = self.deleted
        try:
            with self.db:
                self.db.executemany(
                    "INSERT INTO tasks(area,kind,key,page,source,state,updated,payload) VALUES(?,?,?,?,?,?,?,?)",
                    rows,
                )
                self.db.executemany("INSERT OR IGNORE INTO tags VALUES(?,?,?)", tags)
        except Exception as exc:
            return self.warn(f"恢复失败，未覆盖现有记录。{exc}")
        self.deleted = None
        self.refresh(self.page)
        self.log(f"已恢复 {len(rows)} 条记录。")

    def requeue(self):
        if self.lean_mode() and any(
            self.table.item(x.row(), 0).text() in ("合格", "已收录")
            for x in self.table.selectionModel().selectedRows()
        ):
            return self.warn("本模式不访问商品详情，请选择关键词搜索页重新排队。")
        ids = [
            (self.table.item(x.row(), 0).data(Qt.UserRole),)
            for x in self.table.selectionModel().selectedRows()
        ]
        if not ids:
            return self.warn("请先选择要重新采集的记录。")
        if (
            QMessageBox.question(
                self, "重新排队", "重新采集完成后会覆盖所选记录，继续吗？"
            )
            == QMessageBox.Yes
        ):
            with self.db:
                self.db.executemany(
                    "UPDATE tasks SET state='待处理' WHERE rowid=?", ids
                )
            self.refresh()

    def output(self):
        path = QFileDialog.getSaveFileName(
            self,
            "导出直采 ASIN"
            if self.direct()
            else "仅导出合格 ASIN"
            if self.lean_mode()
            else "导出当前站点与邮编的全部记录",
            str(
                DATA
                / (
                    self.area()
                    + (
                        "_直采_ASIN_"
                        if self.direct()
                        else "_ASIN_"
                        if self.lean_mode()
                        else "_"
                    )
                    + stamp().replace(":", "").replace(" ", "_")
                    + ".xlsx"
                )
            ),
            "Excel (*.xlsx)",
        )[0]
        if path:
            try:
                if self.lean_mode():
                    lean.export_ids(
                        self.db, self.area(), path, assisted=not self.direct()
                    )
                else:
                    export(self.db, self.area(), path)
                self.log("已导出 " + path)
            except Exception as x:
                self.warn(x)

    def show_detail(self, i, j):
        t = self.db.execute(
            "SELECT * FROM tasks WHERE rowid=?",
            (self.table.item(i, 0).data(Qt.UserRole),),
        ).fetchone()
        data = json.loads(t["payload"] or "{}")
        d = QDialog(self)
        d.resize(660, 520)
        d.setWindowTitle("记录详情")
        v = layout(d, pad=24)
        v.addWidget(label(t["key"], "head"))
        v.addWidget(
            label(
                "   ·   ".join(
                    [t["area"], t["state"], t["updated"] or "", t["source"]]
                ),
                "sub",
            )
        )
        out = QPlainTextEdit()
        out.setReadOnly(True)
        v.addWidget(out)
        for k, title in zip(
            "title raw stock ship seller eta delivery brand rating ratings bullets description images".split(),
            "标题 价格 库存 发货方 卖家 预计送达 配送说明 品牌 评分 评分数 卖点 描述 图片链接".split(),
        ):
            if data.get(k):
                out.appendPlainText(title + "    " + str(data[k]) + "\n")
        if not out.toPlainText():
            out.setPlaceholderText(
                "本模式仅保留 ASIN，不采集详情。"
                if self.lean_mode()
                else "暂未采集详情"
            )
        out.verticalScrollBar().setValue(0)
        d.exec()

    def closeEvent(self, event):
        if self.busy:
            self.stop.set()
            self.status.setText("正在暂停")
            event.ignore()
            return
        if (
            any(t.strip() for t in self.inputs + [self.edit.toPlainText()])
            and QMessageBox.question(
                self, "有未加入队列的输入", "关闭将丢弃尚未加入队列的内容，继续吗？"
            )
            != QMessageBox.Yes
        ):
            event.ignore()
            return
        self.persist()
        self.guard_db.close()
        self.db.close()


if __name__ == "__main__":
    import msvcrt

    q = QApplication(sys.argv)
    q.setStyle("Fusion")
    q.setStyleSheet(theme())
    if "--self-test" in sys.argv:
        import diagnostics

        sys.exit(diagnostics.run(App, q))
    lock = open(DATA / "app.lock", "a+b")
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        QMessageBox.information(None, "V7", "采集工作台已打开")
        raise SystemExit
    a = App()
    a.show()
    if "--seller-store" in sys.argv and a.profile.currentData() in chrome.ISOLATED:
        QTimer.singleShot(350, lambda: a.open_user(extension="seller"))
    sys.exit(q.exec())
