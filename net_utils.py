import ipaddress
import os
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# Prefer common HTTP / mixed-proxy ports before SOCKS-typical ports
COMMON_LOCAL_PROXY_PORTS = (10809, 7890, 2080, 10808, 1080)
_SMART_IPV4_ENABLED = True
_ORIG_GETADDRINFO = socket.getaddrinfo
_LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1", "0.0.0.0", "ip6-localhost", "ip6-loopback"}

_PROXY_CACHE_LOCK = threading.Lock()
_PROXY_CACHE_VALUE = ""
_PROXY_CACHE_TS = 0.0
_PROXY_CACHE_TTL = 25.0


def _smart_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    h_norm = (host.decode("utf-8", "ignore") if isinstance(host, bytes) else str(host or "")).strip().lower()
    is_local = h_norm in _LOCAL_HOSTS
    if _SMART_IPV4_ENABLED and not is_local and family in (0, socket.AF_UNSPEC):
        try:
            return _ORIG_GETADDRINFO(host, port, socket.AF_INET, type, proto, flags)
        except socket.gaierror:
            return _ORIG_GETADDRINFO(host, port, family, type, proto, flags)
    return _ORIG_GETADDRINFO(host, port, family, type, proto, flags)


socket.getaddrinfo = _smart_getaddrinfo


def set_smart_ipv4(enabled: bool) -> None:
    global _SMART_IPV4_ENABLED
    _SMART_IPV4_ENABLED = bool(enabled)


def invalidate_proxy_cache() -> None:
    global _PROXY_CACHE_VALUE, _PROXY_CACHE_TS
    with _PROXY_CACHE_LOCK:
        _PROXY_CACHE_VALUE = ""
        _PROXY_CACHE_TS = 0.0


def enable_dpi_awareness() -> None:
    """Enable Per-Monitor V2 DPI awareness on Windows so Win32 coordinates match physical pixels."""
    if os.name != "nt":
        return
    try:
        import ctypes
        user32 = ctypes.windll.user32
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                return
    except Exception:
        pass
    try:
        import ctypes
        shcore = ctypes.windll.shcore
        if hasattr(shcore, "SetProcessDpiAwareness"):
            shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
            return
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _probe_http_proxy(host: str, port: int, timeout: float = 0.12) -> bool:
    """Verify the local port actually speaks HTTP proxy protocol (skip SOCKS-only ports)."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(b"OPTIONS * HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
            head = sock.recv(16)
            return head.startswith(b"HTTP/")
    except OSError:
        return False


def detect_local_proxy(timeout: float = 0.12, force_refresh: bool = False) -> str:
    global _PROXY_CACHE_VALUE, _PROXY_CACHE_TS
    now = time.monotonic()
    if not force_refresh:
        with _PROXY_CACHE_LOCK:
            if _PROXY_CACHE_TS > 0.0 and (now - _PROXY_CACHE_TS) < _PROXY_CACHE_TTL:
                return _PROXY_CACHE_VALUE

    found = ""
    for port in COMMON_LOCAL_PROXY_PORTS:
        if _probe_http_proxy("127.0.0.1", port, timeout=timeout):
            found = f"http://127.0.0.1:{port}"
            break

    with _PROXY_CACHE_LOCK:
        _PROXY_CACHE_VALUE = found
        _PROXY_CACHE_TS = time.monotonic()
    return found


def _is_forbidden_ip(ip_obj) -> bool:
    if getattr(ip_obj, "ipv4_mapped", None):
        ip_obj = ip_obj.ipv4_mapped
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    )


def is_public_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(str(url or "").strip())
    except Exception:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.strip().lower().rstrip(".")
    if host in ("", "localhost", "ip6-localhost", "ip6-loopback") or host.endswith(".local"):
        return False
    try:
        return not _is_forbidden_ip(ipaddress.ip_address(host))
    except ValueError:
        pass

    try:
        infos = _ORIG_GETADDRINFO(host, None)
        if not infos:
            return False
        for info in infos:
            ip_str = info[4][0].split("%")[0]
            if _is_forbidden_ip(ipaddress.ip_address(ip_str)):
                return False
        return True
    except OSError:
        return False


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validates every redirect target BEFORE urllib follows it (prevents SSRF via 30x)."""

    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        abs_url = urllib.parse.urljoin(req.full_url, newurl)
        if not is_public_url(abs_url):
            raise urllib.error.URLError("Редирект на локальный/приватный адрес заблокирован")
        return super().redirect_request(req, fp, code, msg, headers, abs_url)


def open_smart_request(
    url: str,
    data: bytes | None,
    headers: dict,
    method: str,
    timeout: int = 180,
    settings: dict | None = None,
    enforce_public: bool = False,
):
    if enforce_public and not is_public_url(url):
        raise urllib.error.URLError("Доступ к локальным, приватным или зарезервированным адресам запрещён")

    cfg = settings or {}
    handlers: list = [_SafeRedirectHandler()] if enforce_public else []

    if not cfg.get("enable_smart_bypass", True):
        opener = urllib.request.build_opener(*handlers)
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        return opener.open(req, timeout=timeout)

    explicit_px = str(cfg.get("proxy_url", "")).strip()
    px = explicit_px or detect_local_proxy()
    if px:
        if "://" not in px:
            px = "http://" + px
        try:
            px_handlers = [urllib.request.ProxyHandler({"http": px, "https": px}), *handlers]
            opener = urllib.request.build_opener(*px_handlers)
            req_px = urllib.request.Request(url, data=data, headers=headers, method=method)
            return opener.open(req_px, timeout=timeout)
        except urllib.error.HTTPError as px_http:
            if px_http.code not in (403, 451, 502, 503, 504):
                raise
        except Exception:
            if not explicit_px:
                invalidate_proxy_cache()
            if enforce_public and not is_public_url(url):
                raise

    relay = str(cfg.get("nim_relay_url", "")).strip().rstrip("/")
    if not enforce_public and relay and "integrate.api.nvidia.com/v1" in url:
        if not relay.startswith(("http://", "https://")):
            relay = "https://" + relay
        if not relay.endswith("/v1"):
            relay += "/v1"
        relay_url = url.replace("https://integrate.api.nvidia.com/v1", relay)
        opener = urllib.request.build_opener(*handlers)
        req_relay = urllib.request.Request(relay_url, data=data, headers=headers, method=method)
        return opener.open(req_relay, timeout=timeout)

    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    return opener.open(req, timeout=timeout)
