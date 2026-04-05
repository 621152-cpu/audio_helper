"""外呼第三方 HTTP 前清理代理环境变量，避免本地代理劫持。"""

import os

PROXY_ENV_KEYS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "NO_PROXY",
    "no_proxy",
)


def clear_proxy_env() -> None:
    for k in PROXY_ENV_KEYS:
        os.environ.pop(k, None)
