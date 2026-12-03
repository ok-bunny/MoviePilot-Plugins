"""向指定的 Jellyfin 服务报告新入库的宿主机路径。"""

from __future__ import annotations

from collections.abc import Iterable
import http.client
import json
from pathlib import PurePosixPath, PureWindowsPath
from urllib.parse import quote, urlsplit


class JellyfinNotifyError(RuntimeError):
    """Jellyfin 未确认接收通知，异常信息不包含密钥或路径。"""


def notify_paths(host: str, apikey: str, paths: Iterable[str], timeout: float = 10) -> None:
    """发送一批 Created 通知。任何 2xx 都只表示受理，不等待入库或重试。"""
    if not isinstance(host, str) or not host.strip() or any(ord(c) < 32 for c in host):
        raise ValueError("Jellyfin 服务地址无效")
    host = host.strip()
    try:
        base = urlsplit(host if "://" in host else "http://" + host)
        hostname, port = base.hostname, base.port
    except ValueError:
        raise ValueError("Jellyfin 服务地址无效") from None
    if (base.scheme not in ("http", "https") or not hostname or port == 0
            or any(c.isspace() or ord(c) == 127 for c in hostname)
            or base.username is not None or base.password is not None or base.query or base.fragment):
        raise ValueError("Jellyfin 服务地址须为 HTTP(S) 根地址，可带服务前缀")

    if (not isinstance(apikey, str) or not apikey
            or any(not 33 <= ord(c) <= 126 or c in '\\",' for c in apikey)):
        raise ValueError("Jellyfin API Key 无效")
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not 0 < timeout <= 60):
        raise ValueError("Jellyfin 通知超时须大于 0 且不超过 60 秒")
    if isinstance(paths, (str, bytes)) or not isinstance(paths, Iterable):
        raise ValueError("Jellyfin 通知需要一组绝对路径")
    updates = []
    seen = set()
    for path in paths:
        if (not isinstance(path, str) or not path or "\x00" in path
                or not (PurePosixPath(path).is_absolute() or PureWindowsPath(path).is_absolute())):
            raise ValueError("Jellyfin 通知需要有效的宿主机绝对路径")
        if path not in seen:
            seen.add(path)
            updates.append({"Path": path, "UpdateType": "Created"})
    if not updates:
        raise ValueError("Jellyfin 通知路径为空")

    route = quote(base.path.rstrip("/"), safe="/%:@!$&'()*+,;=-._~") + "/Library/Media/Updated"
    authorization = (
        'MediaBrowser Client="MoviePilot", Device="MoviePilot", '
        f'DeviceId="MoviePilot-JellyfinPathNotify", Version="1", Token="{apikey}"'
    )
    headers = {"Authorization": authorization, "Content-Type": "application/json"}
    payload = json.dumps({"Updates": updates}, ensure_ascii=False).encode("utf-8")
    connection_type = http.client.HTTPSConnection if base.scheme == "https" else http.client.HTTPConnection
    # 直接连接指定服务。http.client 不跟随重定向，不会向新地址转发密钥。
    connection = connection_type(hostname, port, timeout=timeout)
    try:
        connection.request("POST", route, body=payload, headers=headers)
        with connection.getresponse() as response:
            if not 200 <= response.status < 300:
                raise JellyfinNotifyError(f"Jellyfin 未接受通知（HTTP {response.status}）")
    except TimeoutError:
        raise JellyfinNotifyError("Jellyfin 通知超时") from None
    except (OSError, http.client.HTTPException, UnicodeError):
        raise JellyfinNotifyError("无法连接 Jellyfin 或读取其响应") from None
    finally:
        connection.close()
