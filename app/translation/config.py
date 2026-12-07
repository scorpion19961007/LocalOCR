"""Translation language choices and explicit API endpoint validation."""
import ipaddress
from urllib.parse import urlsplit, urlunsplit

SOURCES = {"auto": "自动检测", "en": "英语", "zh": "中文", "ja": "日语", "ko": "韩语",
           "fr": "法语", "de": "德语", "es": "西班牙语", "ru": "俄语"}
TARGETS = {"zh-Hans": "简体中文", "zh-Hant": "繁体中文", **{
    key: label for key, label in SOURCES.items() if key not in {"auto", "zh"}
}}
OFFLINE_SOURCES = {key: SOURCES[key] for key in ("auto", "en", "zh")}
OPPOSITE = {"auto": "auto", "en": "zh-Hans", "zh": "en"}


def endpoint(value):
    if not isinstance(value, str) or len(value) > 500 or any(c.isspace() or c == "\\" for c in value):
        raise ValueError("接口地址格式错误。")
    try:
        p = urlsplit(value)
        port = p.port
        host = p.hostname
    except ValueError:
        raise ValueError("接口地址或端口错误。") from None
    if not host or p.username is not None or p.password is not None or p.query or p.fragment:
        raise ValueError("接口地址不得包含用户凭据、查询参数或片段。")
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if p.scheme != "https" and not (p.scheme == "http" and loopback):
        raise ValueError("公网接口必须使用 HTTPS；HTTP 仅允许本机数字回环地址。")
    path = p.path.rstrip("/")
    if not path.endswith("/chat/completions"):
        path += "/chat/completions"
    return urlunsplit((p.scheme, p.netloc.lower(), path, "", "")), loopback
