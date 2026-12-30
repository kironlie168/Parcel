"""Read-only discovery of local Clash Verge controllers."""

import os
from pathlib import Path
import re
from http.client import HTTPConnection
import json
import psutil
import yaml

PREFIX = "\\\\.\\pipe\\"
MAX = 4 * 1024 * 1024


def configs():
    for folder in (
        "io.github.clash-verge-rev.clash-verge-rev",
        "io.github.zzzgydi.clash-verge",
        "clash-verge",
    ):
        base = Path(os.environ["APPDATA"]) / folder
        for name in ("clash-verge.yaml", "config.yaml"):
            try:
                with (base / name).open(encoding="utf-8-sig") as f:
                    lines = [
                        x
                        for x in f
                        if x.startswith(
                            (
                                "external-controller:",
                                "external-controller-pipe:",
                                "secret:",
                            )
                        )
                    ]
                cfg = yaml.safe_load("".join(lines))
                if isinstance(cfg, dict):
                    yield cfg
            except (OSError, UnicodeError, yaml.YAMLError):
                continue


def controllers():
    try:
        live = {p.lower(): p for p in os.listdir(PREFIX)}
    except OSError:
        live = {}
    names = []
    ports = {}
    for cfg in configs():
        path = str(cfg.get("external-controller-pipe", "")).lower()
        if path.startswith(PREFIX) and path[len(PREFIX) :] in live:
            names.append(live[path[len(PREFIX) :]])
        address = str(cfg.get("external-controller", ""))
        m = re.fullmatch(
            r"(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]|\[::\]|):(\d{1,5})", address
        )
        if m and 0 < int(m[2]) <= 65535:
            key = ("::1" if m[1].startswith("[") else "127.0.0.1", int(m[2]))
            ports.setdefault(key, str(cfg.get("secret") or ""))
    for key, name in live.items():
        if key in {"mihomo", "clash", "verge-mihomo", "clash-verge"} or key.startswith(
            ("verge-mihomo-", "clash-verge-sidecar-")
        ):
            names.append(name)
    return list(dict.fromkeys(names)), ports


def verified(sock):
    # Check the server end of this specific local connection before sending authorization.
    local, remote = sock.getsockname()[:2], sock.getpeername()[:2]
    for row in psutil.net_connections(kind="tcp"):
        if row.laddr == remote and row.raddr == local and row.pid:
            return psutil.Process(row.pid).name().lower() in {
                "verge-mihomo.exe",
                "verge-mihomo-alpha.exe",
                "mihomo.exe",
                "clash.exe",
                "clash-meta.exe",
                "clash-verge.exe",
                "clash-win64.exe",
            }
    return False


def read_http(address, secret):
    conn = HTTPConnection(*address, timeout=0.65)
    try:
        conn.connect()
        if not verified(conn.sock):
            raise PermissionError("owner")
        headers = {"Authorization": "Bearer " + secret} if secret else {}
        conn.request("GET", "/connections", headers=headers)
        resp = conn.getresponse()
        if resp.status in (401, 403):
            raise PermissionError("auth")
        if resp.status != 200:
            raise ValueError()
        return json.loads(resp.read(MAX))
    finally:
        conn.close()
