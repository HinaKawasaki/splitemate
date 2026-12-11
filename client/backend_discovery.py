"""后端地址的规范化、探测与自动发现。

为什么需要这个模块
------------------
Flet 网页版（`SPLITEMATE_WEB=1`）的 Python 代码跑在**服务端**，所以「连哪个后端」
是服务端视角；而标签图片是**浏览器**去取的，是浏览器视角。两边不一致时，
自动猜出来的地址就会失效。常见踩坑场景：

  * 机器上有 docker0 / virbr0 / tailscale 网卡，`hostname -I` 的第一个 IP
    并不是手机能访问的那个局域网 IP；
  * 用户通过域名、反向代理、端口转发访问网页，浏览器里的地址和服务器
    自己的网卡 IP 没有关系；
  * 后端换了端口、或临时跑在另一台机器上。

本模块把这些情况统一成「候选列表 + 逐个探测」：探测得到就直接用，
探测不到就返回空列表，由界面交给用户手填（见 main.py 的「后端连接」对话框）。

可靠性约定
----------
* 每次探测都有硬超时，`discover()` 的总耗时约为 `ceil(n/并发数) × timeout`；
* 只认 `GET /api/health` 返回 200 且带 `version` 字段的服务，
  避免把同一端口上的别的服务误判成后端；
* 全程不抛异常，探测失败一律返回「没有」。
"""
from __future__ import annotations

import os
import re
import socket
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import requests

__all__ = [
    "DEFAULT_API_PORT",
    "build_candidates",
    "discover",
    "local_ipv4_addresses",
    "normalize_base_url",
    "probe",
]

DEFAULT_API_PORT = 8010

# 请求健康检查时带的 UA，方便后端日志里认出来源
_PROBE_HEADERS = {"User-Agent": "SplitMate-client-discovery/1.0"}

# 「协议://」前缀；用来判断用户输入的是裸主机名还是完整 URL
_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://")


def normalize_base_url(text: str, default_port: int = DEFAULT_API_PORT) -> str:
    """把用户随手输入的地址补成可用的 base_url。

    规则（都是为了让「手填」尽量宽容）：
        ``192.168.1.5``        -> ``http://192.168.1.5:8010``
        ``192.168.1.5:9000``   -> ``http://192.168.1.5:9000``
        ``http://host/api``    -> 原样（像是走了反向代理，不要擅自补端口）
        ``https://host``       -> 原样（https 的默认端口是 443，不能补成 8010）
        ``http://host/``       -> ``http://host:8010``（去掉尾部斜杠）

    空输入返回 ``""``；协议不是 http/https 时抛 ``ValueError``。
    """
    raw = str(text or "").strip()
    if not raw:
        return ""

    if not _SCHEME_RE.match(raw):
        raw = "http://" + raw

    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"只支持 http/https 地址，收到的是 {parsed.scheme}://")

    netloc = parsed.netloc
    if not netloc:
        raise ValueError("地址里缺少主机名")

    path = parsed.path.rstrip("/")
    has_userinfo = "@" in netloc
    host_part = netloc.rsplit("@", 1)[-1]
    # IPv6 用 [::1]:8010 这种写法；先看有没有 ]: 再判断裸冒号
    has_port = ("]:" in host_part) if host_part.startswith("[") else (":" in host_part)

    if scheme == "http" and not has_port and not path and not has_userinfo:
        # 只给「裸裸的 http + 主机名」补默认端口：这是手填最常见的写法
        netloc = f"{netloc}:{default_port}"

    return f"{scheme}://{netloc}{path}"


def local_ipv4_addresses() -> list[str]:
    """枚举本机的 IPv4 地址（不含 127.0.0.1），默认路由出口排最前。"""
    found: list[str] = []

    # 1) 默认路由出口：connect 一个 UDP 地址并不会真的发包，只是让内核选源地址。
    #    这个地址通常就是局域网里其它设备能访问到的那一个。
    for target in ("10.255.255.255", "8.8.8.8"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(0.2)
                sock.connect((target, 9))
                found.append(sock.getsockname()[0])
        except OSError:
            continue

    # 2) 主机名解析：多网卡时能多拿到几个，顺序不如上面可靠
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(str(info[4][0]))
    except OSError:
        pass

    # 3) 环境变量兜底：部署脚本可以写死一个"用户肯定能从浏览器访问到"的地址
    for item in str(os.environ.get("SPLITEMATE_LAN_IP") or "").replace(",", " ").split():
        found.append(item.strip())

    result: list[str] = []
    for ip in found:
        if not ip or ip.startswith("127.") or ip in result:
            continue
        result.append(ip)
    return result


def _scan_ports() -> list[int]:
    """探测时用哪些端口。默认只探 8010，可用 SPLITEMATE_API_PORTS 加几个。"""
    raw = str(os.environ.get("SPLITEMATE_API_PORTS") or "").strip()
    ports: list[int] = [DEFAULT_API_PORT]
    for item in raw.replace(",", " ").split():
        try:
            port = int(item)
        except ValueError:
            continue
        if 0 < port < 65536 and port not in ports:
            ports.append(port)
    return ports


def build_candidates(
    extra: tuple[str, ...] | list[str] = (),
    *,
    ports: list[int] | None = None,
    include_loopback: bool = True,
) -> list[str]:
    """按「越可能命中越靠前」的顺序生成候选地址（已去重）。"""
    ports = list(ports or _scan_ports())
    urls: list[str] = []

    def add(url: str) -> None:
        url = str(url or "").strip().rstrip("/")
        if url and url not in urls:
            urls.append(url)

    # 显式来源优先：环境变量 / 上次用过的地址 / URL 参数
    for item in extra:
        try:
            add(normalize_base_url(item, default_port=ports[0]))
        except ValueError:
            continue

    if include_loopback:
        # 服务端自己和后端通常在同一台机器，loopback 最稳
        for host in ("127.0.0.1", "localhost"):
            for port in ports:
                add(f"http://{host}:{port}")

    for ip in local_ipv4_addresses():
        for port in ports:
            add(f"http://{ip}:{port}")

    return urls


def probe(base_url: str, timeout: float = 0.8) -> dict | None:
    """探测一个地址；能连上且确实是 SplitMate 后端就返回 health 内容。"""
    if not base_url:
        return None
    url = f"{base_url.rstrip('/')}/api/health"
    try:
        response = requests.get(url, timeout=timeout, headers=_PROBE_HEADERS)
    except requests.RequestException:
        return None
    if response.status_code != 200:
        return None
    try:
        data = response.json()
    except ValueError:
        return None
    if not isinstance(data, dict) or not data.get("version"):
        return None
    return data


def discover(
    candidates: list[str] | None = None,
    *,
    timeout: float = 0.8,
    max_workers: int = 8,
) -> list[tuple[str, dict]]:
    """并发探测候选地址，返回所有可用的 (地址, health) —— 按候选顺序排列。"""
    urls = list(candidates) if candidates is not None else build_candidates()
    # 去重且保持顺序
    seen: list[str] = []
    for url in urls:
        if url and url not in seen:
            seen.append(url)
    if not seen:
        return []

    workers = max(1, min(max_workers, len(seen)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda url: probe(url, timeout), seen))

    return [(url, data) for url, data in zip(seen, results) if data]
