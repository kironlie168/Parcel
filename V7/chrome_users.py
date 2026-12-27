"""Use the local Chrome profile picker and ordinary Chrome windows on Windows."""

import json
import os
import re
import secrets
import subprocess
import tempfile
import time
from html import unescape
from pathlib import Path
from urllib.parse import urlsplit

import win32api as api
import win32con as con
import win32gui as gui

USER = Path(os.environ["LOCALAPPDATA"]) / "Google/Chrome/User Data"
CHROME = next(
    (
        Path(os.environ[k]) / "Google/Chrome/Application/chrome.exe"
        for k in ("ProgramFiles", "LOCALAPPDATA", "ProgramFiles(x86)")
        if k in os.environ
        and (Path(os.environ[k]) / "Google/Chrome/Application/chrome.exe").is_file()
    ),
    None,
)
ISOLATED = ("默认", "工作区 2", "工作区 3")


def profiles():
    try:
        info = json.loads((USER / "Local State").read_text("utf-8-sig"))["profile"][
            "info_cache"
        ]
    except (OSError, ValueError, KeyError):
        info = {}
    result = {}
    for key, item in info.items():
        if (
            re.fullmatch(r"Default|Profile [0-9]+", key)
            and (USER / key / "Preferences").is_file()
        ):
            result[key] = f"{item.get('name') or 'Chrome'}  ·  {key}"
    return {**result, **{k: "V7 独立  ·  " + k for k in ISOLATED}}


def command(key, url):
    if not CHROME or key not in profiles() or key in ISOLATED:
        raise ValueError("该 Chrome 用户已不可用，请刷新列表")
    return [str(CHROME), "--profile-directory=" + key, "--new-window", url]


def wait(fn, seconds, reason):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        val = fn()
        if val:
            return val
        time.sleep(0.1)
    raise RuntimeError(reason)


def windows(parent=None):
    ids = []
    add = lambda h, _: ids.append(h) or True
    if parent:
        gui.EnumChildWindows(parent, add, None)
    else:
        gui.EnumWindows(add, None)
    return ids


def front(h):
    if gui.GetForegroundWindow() != h:
        raise RuntimeError("Chrome 窗口失去焦点，已停止")


def save_html(h, target):
    front(h)
    if any(api.GetAsyncKeyState(k) & 0x8000 for k in (16, 17, 18, 91, 92)):
        raise RuntimeError("请松开快捷键后再采集")
    for key, flag in ((17, 0), (83, 0), (83, 2), (17, 2)):
        api.keybd_event(key, 0, flag, 0)

    def dialog():
        w = gui.GetForegroundWindow()
        if (
            w
            and gui.GetClassName(w) == "#32770"
            and gui.GetWindow(w, con.GW_OWNER) == h
        ):
            return w

    dlg = wait(dialog, 10, "未识别本次另存为窗口")

    def fields():
        for win in windows(dlg):
            if gui.GetClassName(win) != "ComboBox":
                continue
            count = gui.SendMessage(win, con.CB_GETCOUNT, 0, 0)
            for i in range(min(count, 12)):
                buf = gui.PyMakeBuffer(4096)
                if gui.SendMessage(win, con.CB_GETLBTEXTLEN, i, 0) >= 2048:
                    continue
                n = gui.SendMessage(win, con.CB_GETLBTEXT, i, buf)
                if n > 0 and re.search(
                    r"仅.*HTML|HTML.*only|HTML.*seul|nur HTML|solo HTML|HTML uniquement",
                    bytes(buf[: 2 * n]).decode("utf-16-le"),
                    re.I,
                ):
                    return win, i

    combo, i = wait(fields, 5, "无法识别“仅 HTML”保存选项")
    front(dlg)
    gui.SendMessage(combo, con.CB_SETCURSEL, i, 0)
    gui.SendMessage(
        gui.GetParent(combo),
        con.WM_COMMAND,
        api.MAKELONG(gui.GetDlgCtrlID(combo), con.CBN_SELCHANGE),
        combo,
    )
    time.sleep(0.25)
    edits = [
        w
        for w in windows(dlg)
        if gui.GetClassName(w) == "Edit"
        and gui.IsWindowVisible(w)
        and gui.GetDlgCtrlID(w) == 1001
    ]
    if len(edits) != 1:
        raise RuntimeError("找不到文件名输入框")
    front(dlg)
    gui.SendMessage(edits[0], con.WM_SETTEXT, 0, str(target))
    front(dlg)
    gui.PostMessage(dlg, con.WM_COMMAND, 1, gui.GetDlgItem(dlg, 1))
    wait(
        lambda: (
            not gui.IsWindowVisible(dlg) and target.exists() and target.stat().st_size
        ),
        25,
        "Chrome 保存未完成",
    )
    time.sleep(0.8)
    return target.read_text("utf-8-sig", errors="replace")


def read(key, url, delay, *, launcher=command):
    with tempfile.TemporaryDirectory(prefix="v7_", ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        marker = "V7-" + secrets.token_hex(10)
        start = folder / "start.html"
        start.write_text(
            "<title>"
            + marker
            + "</title><script>setTimeout(()=>location.replace("
            + json.dumps(url)
            + "),2200)</script>",
            encoding="utf8",
        )
        before = set(windows())
        subprocess.Popen(launcher(key, start.as_uri()))
        h = wait(
            lambda: next(
                (
                    w
                    for w in windows()
                    if w not in before
                    and marker in gui.GetWindowText(w)
                    and gui.GetClassName(w) == "Chrome_WidgetWin_1"
                ),
                None,
            ),
            12,
            "无法识别新开 Chrome 窗口",
        )
        time.sleep(2.2 + delay)
        front(h)
        title = gui.GetWindowText(h)
        if marker in title or re.search(
            "captcha|robot check|désolé|sorry|toutes nos excuses", title, re.I
        ):
            raise RuntimeError("页面未加载或出现验证页，已停止")
        html = save_html(h, folder / "page.html")
        match = re.search(r"<!-- saved from url=\(\d+\)([^>]+?) -->", html[:4096], re.I)
        if not match:
            raise RuntimeError("未识别网页来源，已停止")
        actual = unescape(match[1])
        if urlsplit(actual).netloc != urlsplit(url).netloc:
            raise RuntimeError("网页跨站跳转，已停止")
        if gui.GetForegroundWindow() == h and gui.GetWindowText(h) == title:
            gui.PostMessage(h, con.WM_CLOSE, 0, 0)
        return html, actual
