from PySide6.QtCore import Qt, QSize, QRectF
from PySide6.QtWidgets import *
from PySide6.QtGui import QIcon, QPainter, QPixmap, QColor
from PySide6.QtSvg import QSvgRenderer
from pathlib import Path

base = Path(__file__).parent
paths = {
    "trash": "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7",
    "grid": "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
    "box": "M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10 M7.5 4.5l9 5",
    "log": "M5 3h14v18H5z M9 8h6 M9 12h6 M9 16h4",
    "folder": "M2 6q0-2 2-2h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2z M2 10h20",
    "arrow": "M6 9l6 6 6-6",
    "open": "M14 4h6v6 M20 4L10 14 M10 5H5q-1 0-1 1v13q0 1 1 1h13q1 0 1-1v-5",
    "refresh": "M20 4v6h-6 M4 20v-6h6 M20 10a8.3 8.3 0 0 0-15-3 M4 14a8.3 8.3 0 0 0 15 3",
    "upload": "M12 16V3 M7 8l5-5 5 5 M4 15v4q0 2 2 2h12q2 0 2-2v-4",
    "down": "M12 3v12 M7 10l5 5 5-5 M4 15v4q0 2 2 2h12q2 0 2-2v-4",
    "play": "M6 4l13 8-13 8z",
    "pause": "M8 5v14 M16 5v14",
    "plus": "M5 12h14M12 5v14",
    "filters": "M3 7h5m4 0h9M3 17h10m4 0h4M8 4h4v6H8zM13 14h4v6h-4z",
    "clock": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v6l4 2",
    "search": "M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0M16 16l5 5",
    "monitor": "M3 3h18v14H3z M12 17v4 M8 21h8",
    "list": "M8 6h13M8 12h13M8 18h13M3 6h1M3 12h1M3 18h1",
    "user": "M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21v-2q0-5 8-5t8 5v2",
    "back": "M15 6l-6 6 6 6",
    "next": "M9 6l6 6-6 6",
    "pin": "M12 22S4 14 4 9a8 8 0 1 1 16 0c0 5-8 13-8 13 M15 9a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
}


def svg(body, w, h, view="0 0 24 24"):
    pix = QPixmap(w * 2, h * 2)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    QSvgRenderer(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view}">{body}</svg>'.encode()
    ).render(p)
    p.end()
    pix.setDevicePixelRatio(2)
    return pix


def icon(name, color="#465266"):
    art = f'<path d="{paths[name]}" fill="{color if name == "play" else "none"}" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>'
    return QIcon(svg(art, 20, 20))


def mark():
    return svg(
        '<rect width="36" height="36" rx="10" fill="#ff6335"/><path d="M6 12l12-6 12 6-12 6zM6 16l10 5v10L6 25zM30 16l-10 5v10l10-6z" fill="white"/><path d="M18 18l12-6-7-3-12 6z" fill="#ffdbc0"/>',
        36,
        36,
        "0 0 36 36",
    )


def parcel():
    return svg(
        """<ellipse cx="74" cy="80" rx="61" ry="7" fill="#edeff4"/>
<path d="M3 59q20 10 27-6t-8-9q-13 10 26 19M95 51q27-2 36-22" stroke="#aab4c3" stroke-width="1.7" fill="none" stroke-dasharray="4 3"/>
<path d="M48 32l29-13 30 13-29 15z" fill="#ffc591"/>
<path d="M48 32v35l30 15V47z" fill="#ff985b"/><path d="M78 47l29-15v35L78 82z" fill="#f36635"/>
<path d="M60 26l29 15v13l7-4V38L67 23" fill="#ffead0"/>
<path d="M53 49l16 8v11l-16-8z" fill="white"/>
<path d="M56 54l10 5m-10-2l5 2.5" stroke="#acb5bf" stroke-width="1.4"/>
<path d="M120 31s-11-11-11-18a11 11 0 0 1 22 0q0 7-11 18" fill="#223452"/><circle cx="120" cy="13" r="4" fill="white"/>
<path d="M34 14v11m-5-5h10m91 36v9m-4-5h8" stroke="#ff9d57" stroke-width="2.5" stroke-linecap="round"/><circle cx="13" cy="34" r="2" fill="#bcc8dc"/>""",
        130,
        78,
        "0 0 146 90",
    )


def flags(site):
    colors = {
        "fr": ["#2555af", "#fff", "#e4444e"],
        "it": ["#138e64", "#fff", "#df3b3e"],
        "de": ["#21242b", "#dd373a", "#ffca3c"],
        "es": ["#de3039", "#ffcf37", "#de3039"],
    }[site]
    vertical = site in ["fr", "it"]
    return QIcon(
        svg(
            "".join(
                f'<rect x="{i * 8 if vertical else 0}" y="{0 if vertical else i * 5}" width="{8 if vertical else 24}" height="{15 if vertical else 5}" fill="{c}"/>'
                for i, c in enumerate(colors)
            ),
            24,
            15,
            "0 0 24 15",
        )
    )


def layout(host=None, h=False, pad=0, gap=10):
    lay = (QHBoxLayout if h else QVBoxLayout)(host)
    lay.setContentsMargins(*((pad,) * 4 if type(pad) == int else pad))
    lay.setSpacing(gap)
    return lay


def row(parent, gap=10):
    l = layout(h=True, gap=gap)
    parent.addLayout(l)
    return l


def label(s, role=""):
    w = QLabel(s)
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(role)
    return w


def card(parent, weight=0, pad=22, gap=12):
    w = QFrame()
    w.setObjectName("card")
    parent.addWidget(w, weight)
    return layout(w, pad=pad, gap=gap)


def btn(s, fn, ic="", role="plain", tip=""):
    b = QPushButton(s)
    b.setObjectName(role)
    b.setCursor(Qt.PointingHandCursor)
    if ic:
        b.setIcon(icon(ic, "white" if role in ["primary", "dark"] else "#49556b"))
    if tip:
        b.setToolTip(tip)
    if fn:
        b.clicked.connect(fn)
    b.setAutoDefault(False)
    return b


def field(l, title, w, n=1):
    v = layout(gap=6)
    l.addLayout(v, n)
    v.addWidget(label(title, "field"))
    v.addWidget(w)


def theme():
    return """
*{font-family:"Microsoft YaHei UI";font-size:13px;color:#202c40}
QWidget#root,QDialog{background:#f5f6f9}
QFrame#card{background:white;border-radius:15px;border:1px solid #e1e5ed}
QFrame#top{background:white;border-bottom:1px solid #e2e6ec}
QLabel#brand{font-family:"Segoe UI";font-size:21px;font-weight:750;letter-spacing:-.4px}
QLabel#version{font:bold 11px "Segoe UI";color:#d14b1c;background:#fff0e7;border-radius:5px;padding:3px 6px}
QLabel#title{font-size:23px;font-weight:bold}
QLabel#head{font-size:16px;font-weight:bold}
QLabel#field{font-size:12px;color:#58667b;font-weight:550}
QLabel#sub{font-size:12px;color:#6d7a90}
QLabel#count{font:bold 20px "Segoe UI"}
QLabel#status{background:#e1f5ec;color:#177357;font-size:12px;font-weight:600;border-radius:12px;padding:5px 12px}
QLabel#note{color:#c14b20;font-size:12px}
QPushButton{padding:7px 13px;min-height:18px;background:white;border:1px solid #dce1e9;border-radius:8px;font-weight:550}
QPushButton:hover{background:#f2f5fa;border-color:#adb8c8}
QPushButton:pressed{background:#e7ebf3}
QPushButton#primary,QPushButton#dark{color:white;background:#ef572a;border:0;padding:10px 21px;font-weight:bold;font-size:14px}
QPushButton#primary:hover{background:#da4214}
QPushButton#dark{background:#233049}
QPushButton#dark:hover{background:#354768}
QPushButton#tool,QPushButton#nav{border:none;background:transparent;color:#53637b;padding:6px 10px}
QPushButton#nav{padding:9px 16px;font-size:14px}
QPushButton#nav:checked{color:#d44619;background:#fff1eb;font-weight:bold}
QPushButton#tool:hover,QPushButton#nav:hover{background:#f1f3f7}
QPushButton#square{padding:8px}
QPushButton#small{padding:4px 7px}
QFrame#switch{background:#eef1f6;border-radius:9px}
QPushButton#seg{border:0;padding:5px 16px;color:#647187;background:transparent;border-radius:7px}
QPushButton#seg:checked{background:white;color:#222f47;font-weight:bold}
QPushButton:disabled,QPushButton#tool:disabled{color:#afb6c3;background:#f4f6fa;border-color:#eef0f4}
QComboBox,QLineEdit,QPlainTextEdit,QTextBrowser{background:#fff;border:1px solid #dce1ea;border-radius:8px;padding:8px 10px;min-height:19px;selection-background-color:#ffdecf;selection-color:#222e44}
QComboBox{padding-right:24px;combobox-popup:0}
QComboBox::drop-down{width:26px;border:0}
QComboBox::down-arrow{image:url(ARROW);width:15px;height:15px}
QComboBox QAbstractItemView{background:white;selection-background-color:#fff0e8;selection-color:#d24416;outline:none;padding:0px;border:1px solid #dce1ea}
QComboBox QListView::item{padding:0px 9px;border:0;}
QPlainTextEdit{background:#fafbfd;padding:12px;font-size:14px}
QComboBox:focus,QLineEdit:focus,QPlainTextEdit:focus{border-color:#f58358}
QTableWidget{border:none;background:#fff;selection-background-color:#ffefe6;selection-color:#ad411a;outline:none}
QHeaderView::section{background:#f5f7fa;color:#59677c;border:0;padding:9px 4px;font-size:12px;font-weight:bold}
QScrollBar:vertical{background:transparent;width:9px}
QScrollBar::handle:vertical{background:#cad2de;border-radius:4px;min-height:30px}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0}
QCheckBox{spacing:7px}
""".replace("ARROW", (base / "arrow.svg").as_posix())
