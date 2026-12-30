"""Read-only Chrome egress diagnostic. No account data or API keys are sent."""

import io
import ipaddress
import json
import ntpath
import clash_local
import threading
import time
from contextlib import suppress
from http.client import HTTPResponse
from urllib.parse import urlsplit
from uuid import uuid4

PROBES = ("api.ipify.org", "checkip.amazonaws.com")
_LOCK = threading.Lock()


def parse_ip(value):
    addr = ipaddress.ip_address(value.strip())
    if not addr.is_global or addr.is_multicast:
        raise ValueError("not a public IP")
    return str(addr)


def filtered(routes, hosts):
    if not isinstance(routes, dict) or "connections" not in routes:
        raise ValueError()
    out = {h: set() for h in hosts}
    for row in routes.get("connections") or []:
        meta = row.get("metadata", {})
        host = next(
            (
                h
                for key in ("host", "sniffHost")
                if (h := str(meta.get(key) or "").lower().split(":")[0].rstrip("."))
                in out
            ),
            None,
        )
        if host not in out or ntpath.basename(
            meta.get("process") or ""
        ).lower() not in (
            "",
            "chrome",
            "chrome.exe",
        ):
            continue
        chain = tuple(row.get("chains") or [])
        if (
            isinstance(row.get("chains"), list)
            and chain
            and all(isinstance(s, str) and s.strip() for s in chain)
        ):
            out[host].add(chain)
    return out


def _read_pipe(name):
    import win32file, win32pipe

    handle = win32file.CreateFile(
        clash_local.PREFIX + name, 0xC0000000, 0, None, 3, 0x100000, None
    )
    try:
        win32file.WriteFile(
            handle,
            b"GET /connections HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n",
        )
        buf = bytearray()
        end = time.monotonic() + 0.85
        while time.monotonic() < end and len(buf) < 4 * 1024 * 1024:
            try:
                n = win32pipe.PeekNamedPipe(handle, 0)[1]
                if not n:
                    time.sleep(0.012)
                    continue
                buf.extend(win32file.ReadFile(handle, min(n, 65536))[1])
            except win32file.error as err:
                if err.winerror not in (109, 232, 233):
                    raise
                break
    finally:
        handle.Close()

    class Stream:
        def makefile(self, *args):
            return io.BytesIO(buf)

    with HTTPResponse(Stream()) as response:
        response.begin()
        if response.status == 200:
            return json.loads(response.read())
        raise ValueError()


class Snapshot(dict):
    reason = ""
    via = ""


def routes(hosts):
    out = Snapshot()
    if not _LOCK.acquire(False):
        out.reason = "Clash 接口忙"
        return out

    def worker():
        try:
            names, ports = clash_local.controllers()
            errors = []
            candidates = [("命名管道", _read_pipe, (name,)) for name in names[:4]]
            candidates.extend(
                ("本机 HTTP", clash_local.read_http, item) for item in ports.items()
            )
            for via, read, args in candidates:
                try:
                    data = filtered(read(*args), hosts)
                    out.via = via
                    for host, chains in data.items():
                        out.setdefault(host, set()).update(chains)
                    if data.get(hosts[0]):
                        break
                except PermissionError as exc:
                    errors.append(
                        "控制接口认证失败"
                        if str(exc) == "auth"
                        else "无法确认控制进程或权限不足"
                    )
                except Exception as exc:
                    errors.append(
                        "接口拒绝访问"
                        if getattr(exc, "winerror", 0) == 5
                        else "控制接口无响应或格式不兼容"
                    )
            if not out.via:
                out.reason = errors[0] if errors else "未发现 Clash 控制接口"
        except Exception:
            out.reason = "读取 Clash 接口配置失败"
        finally:
            _LOCK.release()

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    th.join(1.5)
    if th.is_alive():
        timeout = Snapshot()
        timeout.reason = "读取 Clash 超时"
        return timeout
    return out


def watch(hosts, done, samples):
    # Observe short-lived connections during navigation without reloading Amazon.
    for _ in range(24):
        if done.is_set():
            break
        samples.append(routes(hosts))
        if done.wait(0.22):
            break


def assessment(amazon, probe):
    if len(amazon) != 1 or len(probe) != 1:
        return "线路未核实"
    return "同线路参考" if amazon == probe else "分流不同"


def node_name(chains):
    # Mihomo Chain.Last() returns chains[0]. Later entries are policy groups.
    nodes = {chain[0] for chain in chains}
    if not nodes:
        return "未获取"
    if len(nodes) > 1:
        return "多个节点"
    node = nodes.pop()
    return "直连 (DIRECT)" if node == "DIRECT" else node


def measure(tab, site, standalone=False, stop=None):
    host = "www.amazon." + site
    hosts = (host, *PROBES)
    result = {
        "ip": "",
        "state": "检测失败",
        "source": "",
        "time": time.strftime("%H:%M:%S"),
        "host": host,
    }
    samples = []
    done = threading.Event()
    watcher = None
    navigation = ""
    amazon = set()

    def observe():
        info = routes(hosts)
        samples.append(info)
        for sample in samples:
            amazon.update(sample.get(host, set()))
        return info

    page = None
    try:
        page = tab.context.new_page()
        if standalone:
            watcher = threading.Thread(
                target=watch, args=(hosts, done, samples), daemon=True
            )
            watcher.start()
            # A repeated robots.txt navigation can come entirely from Chrome's disk cache.
            # Only the temporary diagnostic tab should bypass it.
            url = "https://" + host + "/robots.txt"
            try:
                session = tab.context.new_cdp_session(page)
                session.send("Network.enable")
                session.send("Network.setCacheDisabled", {"cacheDisabled": True})
            except Exception:
                url += "?parcel=" + uuid4().hex
            try:
                response = page.goto(url, wait_until="commit", timeout=8000)
                if not response:
                    navigation = "亚马逊检测页无响应"
                elif urlsplit(response.url).hostname != host:
                    navigation = "亚马逊检测页已重定向"
                else:
                    navigation = f"亚马逊检测页 HTTP {response.status}"
            except Exception as exc:
                navigation = (
                    "亚马逊检测页超时"
                    if "timeout" in type(exc).__name__.lower()
                    else "亚马逊检测页访问失败"
                )
        observe()
        if not standalone and not amazon:
            watcher = threading.Thread(
                target=watch, args=(hosts, done, samples), daemon=True
            )
            watcher.start()
        for source in PROBES:
            if stop is not None and stop.is_set():
                break
            try:
                resp = page.goto(
                    "https://" + source + "/?parcel=" + uuid4().hex,
                    wait_until="domcontentloaded",
                    timeout=5500,
                )
                if (
                    not resp
                    or resp.status != 200
                    or urlsplit(resp.url).hostname != source
                    or urlsplit(resp.url).scheme != "https"
                ):
                    continue
                ip = parse_ip(resp.text())
                observe()
                if watcher and (not amazon or not any(x.get(source) for x in samples)):
                    if stop is None:
                        time.sleep(0.28)
                    else:
                        stop.wait(0.28)
                    observe()
                state = assessment(
                    amazon, set().union(*(x.get(source, set()) for x in samples))
                )
                if (
                    not result["ip"]
                    or state == "同线路参考"
                    or (result["state"] == "线路未核实" and state == "分流不同")
                ):
                    result.update(
                        ip=ip,
                        state=state,
                        source=source,
                        time=time.strftime("%H:%M:%S"),
                    )
                if state == "同线路参考" or not amazon:
                    break
            except Exception:
                continue
    except Exception:
        pass
    finally:
        done.set()
        if watcher:
            watcher.join(0.35)
        if page is not None:
            with suppress(Exception):
                page.close()
    records = list(samples)
    for sample in records:
        amazon.update(sample.get(host, set()))
    probes = set().union(*(x.get(result["source"], set()) for x in records))
    if result["ip"]:
        result["state"] = assessment(amazon, probes)
    if not any(records):
        result["reason"] = next(
            (
                x.reason
                for x in records
                if getattr(x, "reason", "") and x.reason != "Clash 接口忙"
            ),
            "未读取到 Clash 连接",
        )
    elif not amazon:
        result["reason"] = (navigation or "已连接 Clash") + "，未捕获亚马逊连接"
    elif len(amazon) > 1 or len(probes) > 1:
        result["reason"] = "检测期间出现多条链路"
    elif not probes:
        result["reason"] = "未捕获检测站连接"
    else:
        result["reason"] = ""
    result["node"] = node_name(amazon)
    result["chains"] = [" → ".join(reversed(c)) for c in sorted(amazon)]
    return result
