"""网易云业务接口层。

把 client.weapi 封装成有业务语义的函数,对齐 Node 版 lib/netease.js 的行为:
QR 登录链、歌单列表、歌单曲目、喜欢列表、创建歌单、加歌、按名查歌单。

每个函数都是 async,返回纯数据 (不抛 RiskControlError 之外的语义)。
"""
import io
import json
import base64

import qrcode

from . import client as _client
from .client import NetEaseClient, RiskControlError


def _make_qr_dataurl(url: str) -> str:
    """把 url 编码成 base64 PNG dataURL (网易云 App 扫码用)。"""
    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


# ===== QR 登录链 =====

async def qr_key(cl: NetEaseClient) -> str:
    """获取二维码 unikey。"""
    r = await cl.weapi("/api/login/qrcode/unikey", {"type": 3}, fast=True)
    unikey = r["body"].get("unikey")
    if not unikey:
        raise RuntimeError(f"获取二维码 key 失败: {r['body']}")
    return unikey


def qr_create(key: str) -> str:
    """生成二维码图片 (base64 dataURL)。纯本地,不联网。"""
    url = f"https://music.163.com/login?codekey={key}"
    return _make_qr_dataurl(url)


async def qr_check(cl: NetEaseClient, key: str) -> dict:
    """检查扫码状态。

    返回 {"code": int, "message": str, "cookie": str}
    code: 800=过期 801=等待 802=待确认 803=成功(成功时 cookie 含 MUSIC_U)
    cookie 由 client 把响应 Set-Cookie 合并而来 (未登录前为旧 cookie/空)。
    """
    r = await cl.weapi("/api/login/qrcode/client/login", {"key": key, "type": 3}, fast=True)
    body = r["body"]
    return {
        "code": body.get("code"),
        "message": body.get("message", ""),
        "cookie": r["cookie"],
    }


async def login_status(cl: NetEaseClient, cookie: str, log=None) -> dict:
    """登录状态查询。返回账号信息 dict (含 account/profile)。"""
    r = await cl.weapi("/api/w/nuser/account/get", {}, cookie, fast=True)
    body = r["body"]
    if log:
        import json as _json
        log(f"login_status 原始返回: {_json.dumps(body, ensure_ascii=False)[:400]}")
    if body.get("code") == 200:
        return body.get("data") or body  # data 里含 account/profile
    return {}


# ===== 歌单 / 曲目 =====

async def user_playlist(cl: NetEaseClient, uid: str, cookie: str, limit: int = 200, offset: int = 0) -> list[dict]:
    """用户歌单列表。"""
    r = await cl.weapi("/api/user/playlist", {"uid": uid, "limit": limit, "offset": offset, "includeVideo": True}, cookie)
    return r["body"].get("playlist") or []


async def playlist_detail_all(cl: NetEaseClient, pid: str, cookie: str, log=None) -> list[dict]:
    """拉取歌单全部曲目并规范化。playlist_detail 一次返回全部 tracks。"""
    r = await cl.weapi("/api/v6/playlist/detail", {"id": pid, "n": 100000, "s": 8}, cookie)
    playlist = r["body"].get("playlist") or {}
    tracks = playlist.get("tracks") or []
    total = playlist.get("trackCount") or len(tracks)
    if log:
        log(f"拉取歌单曲目: 已 {len(tracks)} / 共 {total}")
    return [_normalize_track(t) for t in tracks]


async def fetch_likelist(cl: NetEaseClient, uid: str, cookie: str, log=None) -> list[dict]:
    """用 likelist + song_detail 拉喜欢歌曲详情(分批)。"""
    r = await cl.weapi("/api/song/like/get", {"uid": uid}, cookie)
    ids = r["body"].get("ids") or []
    if log:
        log(f"「喜欢列表」共 {len(ids)} 首,开始拉取详情...")
    songs: list[dict] = []
    batch = 1000
    for i in range(0, len(ids), batch):
        chunk = ids[i : i + batch]
        # song_detail 的 c 字段是 [{id:...}] 的 JSON
        c_param = json.dumps([{"id": x} for x in chunk], separators=(",", ":"))
        detail = await cl.weapi("/api/v3/song/detail", {"c": c_param, "n": 0}, cookie)
        for s in detail["body"].get("songs") or []:
            songs.append(_normalize_track(s))
        if log:
            log(f"拉取详情: 已 {len(songs)} / {len(ids)}")
    return songs


async def create_playlist(cl: NetEaseClient, name: str, cookie: str) -> int:
    """创建歌单,返回新歌单 id。"""
    r = await cl.weapi("/api/playlist/create", {"name": name}, cookie)
    body = r["body"]
    pid = body.get("id") or (body.get("playlist") or {}).get("id")
    if not pid:
        raise RuntimeError(f"创建歌单「{name}」失败: {json.dumps(body, ensure_ascii=False)}")
    return int(pid)


async def playlist_tracks(cl: NetEaseClient, pid: int, track_ids: list, op: str, cookie: str) -> dict:
    """往歌单加/删歌。trackIds 为 JSON 字符串数组。"""
    data = {
        "op": op,
        "pid": pid,
        "trackIds": json.dumps([str(t) for t in track_ids]),
        "imme": "true",
    }
    r = await cl.weapi("/api/playlist/manipulate/tracks", data, cookie)
    return r["body"]


async def find_playlist_by_name(cl: NetEaseClient, uid: str, name: str, cookie: str) -> dict | None:
    """按名查用户已有歌单 (幂等用)。"""
    pl = await user_playlist(cl, uid, cookie, 200)
    for p in pl:
        if p.get("name") == name:
            return p
    return None


# ===== 工具 =====

def uid_from_cookie(cookie: str) -> str:
    """从 MUSIC_U cookie 的 JWT payload 里解出 userId (兜底,不依赖额外接口)。

    MUSIC_U 形如 header.payload.signature,payload 是 base64url 编码的 JSON,
    里面包含 userId 字段。
    """
    from .client import get_cookie_value
    music_u = get_cookie_value(cookie, "MUSIC_U")
    if not music_u or "." not in music_u:
        return ""
    try:
        payload_b64 = music_u.split(".")[1]
        # base64url 补 padding
        payload_b64 += "=" * (-len(payload_b64) % 4)
        import base64 as _b64
        import json as _json
        payload = _json.loads(_b64.urlsafe_b64decode(payload_b64))
        return str(payload.get("userId") or payload.get("UserId") or "")
    except Exception:
        return ""

def _normalize_track(t: dict) -> dict:
    """把网易云曲目字段规范化成前端统一格式。"""
    return {
        "id": t.get("id"),
        "name": t.get("name") or "",
        "artists": " / ".join((a.get("name") or "") for a in (t.get("ar") or [])),
        "album": (t.get("al") or {}).get("name") or "",
        "duration": t.get("dt") or 0,
    }
