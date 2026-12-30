"""Read-only Chrome egress diagnostic. No account data or API keys are sent."""

import io
import ipaddress
import json
import os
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
    out = {h: set() for h in hosts}
    for row in routes.get("connections") or []:
        meta = row.get("metadata", {})
        host = (meta.get("host") or meta.get("sniffHost") or "").lower().rstrip(".")
        if host not in out or (meta.get("process") or "").lower() not in (
            "",
            "chrome",
            "chrome.exe",
        ):
            continue
        chain = tuple(row.get("chains") or [])
        if chain and all(isinstance(s, str) and s.strip() for s in chain):
            out[host].add(chain)
    return out


def _read_pipe(hosts):
    import win32file, win32pipe

    prefix = "\\\\.\\pipe\\"
    pipes = [x for x in os.listdir(prefix) if x.startswith("verge-mihomo-sidecar-")]
    if len(pipes) != 1:
        return {}
    handle = win32file.CreateFile(
        prefix + pipes[0], 0xC0000000, 0, None, 3, 0x100000, None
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
            return filtered(json.loads(response.read()), hosts)
    return {}


def routes(hosts):
    # The controller is optional. Never delay collection on a broken local pipe.
    if not _LOCK.acquire(False):
        return {}
    out = {}

    def worker():
        try:
            out.update(_read_pipe(hosts))
        except Exception:
            pass
        finally:
            _LOCK.release()

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    th.join(1.1)
    return out.copy() if not th.is_alive() else {}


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
    amazon = set()
    page = None
    try:
        page = tab.context.new_page()
        if standalone:
            with suppress(Exception):
                page.goto(
                    "https://" + host + "/robots.txt", wait_until="commit", timeout=5000
                )
        amazon.update(routes(hosts).get(host, set()))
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
                info = routes(hosts)
                amazon.update(info.get(host, set()))
                state = assessment(amazon, info.get(source, set()))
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
        if page is not None:
            with suppress(Exception):
                page.close()
    if len(amazon) > 1 and result["ip"]:
        result["state"] = "线路未核实"
    result["node"] = node_name(amazon)
    result["chains"] = [" → ".join(reversed(c)) for c in sorted(amazon)]
    return result
