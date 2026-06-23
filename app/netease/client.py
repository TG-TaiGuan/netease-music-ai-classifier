"""网易云 httpx 异步请求客户端 + 防风控。

职责:
- 把明文 (uri, data, cookie) 通过 crypto.weapi_encrypt 加密,POST 到 music.163.com/weapi/<uri>
- 注入设备 cookie (os/appver/_ntes_nuid/WNMCID 等) + 防风控请求头
  → 服务端据此把请求认作「真实 PC 网页客户端」,避免扫码登录被拒(code 8821)
- 请求间轻量随机延时 (降低高频被风控概率)
- 解析 Set-Cookie 合并、检测风控拦截文案、抛出带 isRisk 标记的异常

只依赖 httpx + crypto,不依赖任何网易云第三方库。
"""
import asyncio
import random
import re
import time
from typing import Any

import httpx

from . import crypto

# ===== 防风控配置 =====
# PC 网页端 Chrome UA (与网易云网页端一致,扫码登录需要 PC 身份)
SAFE_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
# 伪造一个国内常见 IP 经 X-Real-IP / X-Forwarded-For 透传
# (社区已知最有效的反风控手段:网易云按 IP 判定"环境异常")
FAKE_IP = "116.25.83.12"

# 模拟真实网页端访问的请求头
BASE_HEADERS = {
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Content-Type": "application/x-www-form-urlencoded",
    "Referer": "https://music.163.com",
    "Origin": "https://music.163.com",
    "User-Agent": SAFE_UA,
}

DOMAIN = "https://music.163.com"

# 风控拦截文案特征
_RISK_RE = re.compile(r"检测到当前设备环境异常|本次操作已拦截|环境异常|频繁操作")

# 设备 cookie 模板:服务端据此判定「合法 PC 网页客户端」,缺这些会被拒(code 8821)
# os/appver 对齐网易云网页端真实版本号
_APPVER = "3.0.18.203152"  # PC 客户端版本 (服务端校验客户端身份)
# 进程级缓存的匿名设备指纹 (整个进程复用,模拟同一台设备)
_DEVICE_COOKIE: dict[str, str] = {}


def _device_cookie() -> dict[str, str]:
    """生成/复用匿名设备 cookie (PC 网页端身份)。"""
    global _DEVICE_COOKIE
    if not _DEVICE_COOKIE:
        nuid = "".join(
            "0123456789abcdef"[b & 15] for b in random.randbytes(16)
        )
        nnid = f"{nuid},{int(time.time() * 1000)}"
        wnmcid = f"{''.join(random.choice('abcdefghijklmnopqrstuvwxyz') for _ in range(6))}.{int(time.time() * 1000)}.01.0"
        _DEVICE_COOKIE = {
            "os": "pc",
            "appver": _APPVER,
            "channel": "netease",
            "osver": "Microsoft-Windows-10-Professional-build-19045-64bit",
            "__remember_me": "true",
            "_ntes_nuid": nuid,
            "_ntes_nnid": nnid,
            "WNMCID": wnmcid,
            "WEVNSM": "1.0.0",
            "ntes_kaola_ad": "1",
        }
    return dict(_DEVICE_COOKIE)


class RiskControlError(Exception):
    """网易云风控拦截异常。isRisk=True,前端据此弹「等待冷却」提示。"""

    def __init__(self, message: str):
        super().__init__(message)
        self.isRisk = True


def _random_delay(min_ms: int = 120, max_ms: int = 320) -> float:
    """返回随机延时秒数 (调用方用 asyncio.sleep)。"""
    return random.uniform(min_ms, max_ms) / 1000.0


def parse_cookie_string(cookie: str) -> dict[str, str]:
    """把 'k1=v1; k2=v2' 解析成 dict (忽略 cookie 属性)。"""
    result: dict[str, str] = {}
    if not cookie:
        return result
    for pair in cookie.split(";"):
        pair = pair.strip()
        if not pair or "=" not in pair:
            continue
        key, _, value = pair.partition("=")
        key = key.strip()
        if key and key not in ("Path", "Domain", "Expires", "Max-Age", "HttpOnly", "Secure", "SameSite"):
            result[key.strip()] = value.strip()
    return result


def get_cookie_value(cookie: str, name: str) -> str:
    """从 cookie 字符串取某个字段值 (如 MUSIC_U / __csrf)。"""
    return parse_cookie_string(cookie).get(name, "")


def merge_cookie(old: str, set_cookie_list: list[str]) -> str:
    """把响应 Set-Cookie 合并进旧 cookie,返回新 cookie 字符串。"""
    if not set_cookie_list:
        return old or ""
    merged = parse_cookie_string(old)
    for sc in set_cookie_list:
        # Set-Cookie 形如 "MUSIC_U=xxx; Path=/; Domain=.music.163.com; ..."
        first = sc.split(";", 1)[0].strip()
        if "=" in first:
            key, _, value = first.partition("=")
            merged[key.strip()] = value.strip()
    return "; ".join(f"{k}={v}" for k, v in merged.items())


def detect_risk(body: Any) -> bool:
    """检测响应体是否命中风控拦截 (文案或 code=803)。"""
    try:
        text = body if isinstance(body, str) else str(body)
    except Exception:
        return False
    if _RISK_RE.search(text):
        return True
    # code 803 在登录上下文是"成功",但在业务接口可能代表拦截,这里只看文案
    return False


class NetEaseClient:
    """异步网易云客户端 (复用 httpx.AsyncClient 连接池)。"""

    def __init__(self, timeout: float = 15.0):
        self._client = httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def weapi(
        self,
        uri: str,
        data: dict[str, Any] | None = None,
        cookie: str = "",
        *,
        fast: bool = False,
    ) -> dict[str, Any]:
        """发起一次 weapi 请求。

        Args:
            uri: 业务路径,如 "/api/login/qrcode/unikey" (会自动转成 /weapi/...)
            data: 明文 payload (会注入 csrf_token)
            cookie: cookie 字符串
            fast: True 时跳过随机延时 (登录/轮询等速度敏感接口)

        Returns:
            {"body": dict, "cookie": str}  cookie 为合并后的新 cookie

        Raises:
            RiskControlError: 命中风控
            httpx.HTTPError / RuntimeError: 其他请求异常
        """
        if not fast:
            await asyncio.sleep(random.uniform(0.12, 0.32))

        data = dict(data or {})
        csrf = get_cookie_value(cookie, "__csrf") or ""
        data["csrf_token"] = csrf

        encrypted = crypto.weapi_encrypt(data)
        # uri 形如 /api/xxx → 去掉前 5 字符 /api/ 拼成 /weapi/xxx
        path = uri[5:] if uri.startswith("/api/") else uri.lstrip("/")
        if not path.startswith("weapi/"):
            path = "weapi/" + path
        url = f"{DOMAIN}/{path}"

        # 合并 Cookie: 设备标识(底层) + 登录态(MUSIC_U/__csrf,优先覆盖)
        # 缺设备标识会被服务端判为「非法客户端」→ 扫码登录返回 code 8821
        cookie_map = _device_cookie()
        if cookie:
            for k, v in parse_cookie_string(cookie).items():
                cookie_map[k] = v
        cookie_header = "; ".join(f"{k}={v}" for k, v in cookie_map.items())

        headers = dict(BASE_HEADERS)
        headers["Cookie"] = cookie_header
        if FAKE_IP:
            headers["X-Real-IP"] = FAKE_IP
            headers["X-Forwarded-For"] = FAKE_IP

        resp = await self._client.post(url, headers=headers, data=encrypted)
        if resp.status_code != 200:
            raise RuntimeError(f"网易云接口 {uri} 返回异常 status={resp.status_code}")

        try:
            body = resp.json()
        except Exception:
            body = {}

        # 风控检测 (先看原始响应文本,因为拦截页可能是非 JSON HTML)
        if _RISK_RE.search(resp.text):
            raise RiskControlError(
                "检测到网易云风控拦截(设备环境异常)。建议:"
                "1) 等待 1~24 小时后重试;2) 切换网络/VPN 后重试;"
                "3) 同账号先暂停手机 App 上的操作。"
            )

        new_cookie = merge_cookie(cookie, resp.headers.get_list("set-cookie"))
        return {"body": body, "cookie": new_cookie}


# 模块级单例 (FastAPI 应用生命周期内复用)
_client: NetEaseClient | None = None


def get_client() -> NetEaseClient:
    global _client
    if _client is None:
        _client = NetEaseClient()
    return _client


async def close_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
