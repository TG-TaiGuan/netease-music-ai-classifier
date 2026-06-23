"""FastAPI 主程序 —— 所有 HTTP 路由 + SSE + 静态文件 + 登录态 + 错误处理。

路由与 Node 版 server.js 一一对齐,风控识别后返回 429 + isRisk 标记。
"""
import asyncio
import json
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.responses import FileResponse

from . import config
from . import log_bus
from . import classifier
from .netease import api as ncm
from .netease import client as nclient
from .netease.client import RiskControlError

app = FastAPI(title="网易云 AI 分类")

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
SESSION_PATH = Path(__file__).resolve().parent.parent / ".session.json"

# 内存登录态
SESSION: dict = {"cookie": "", "uid": "", "nickname": "", "status": "logout"}

# 分类任务取消标志 (进程级,单用户本地工具够用)
_classify_stop = {"flag": False}


def _classify_should_stop() -> bool:
    return _classify_stop["flag"]


# ===== 登录态持久化 (刷新/重启免重扫) =====

def _save_session() -> None:
    """把当前 SESSION 写盘 (不含 status 标记,启动时重新校验)。"""
    try:
        SESSION_PATH.write_text(
            json.dumps(
                {
                    "cookie": SESSION.get("cookie", ""),
                    "uid": SESSION.get("uid", ""),
                    "nickname": SESSION.get("nickname", ""),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    except Exception as e:
        log_bus.log(f"⚠️ 保存登录态失败: {e}")


def _load_session() -> None:
    """启动时从盘加载登录态 (status 先置 login,接口失败时会被前端感知)。"""
    global SESSION
    try:
        data = json.loads(SESSION_PATH.read_text(encoding="utf-8"))
        cookie = data.get("cookie", "")
        if cookie and "MUSIC_U" in cookie:
            SESSION = {
                "cookie": cookie,
                "uid": str(data.get("uid", "")),
                "nickname": data.get("nickname", "我"),
                "status": "login",
            }
            log_bus.log(f"已恢复登录态: {SESSION['nickname']} (uid={SESSION['uid'] or '未知'})")
        else:
            SESSION = {"cookie": "", "uid": "", "nickname": "", "status": "logout"}
    except Exception:
        SESSION = {"cookie": "", "uid": "", "nickname": "", "status": "logout"}


def _clear_session() -> None:
    global SESSION
    SESSION = {"cookie": "", "uid": "", "nickname": "", "status": "logout"}
    try:
        SESSION_PATH.unlink(missing_ok=True)
    except Exception:
        pass


# 启动时恢复登录态
_load_session()


# ===== 工具 =====

def _error_response(e: Exception, ctx: str = "") -> JSONResponse:
    """统一错误响应:识别风控 → 429 + isRisk。"""
    is_risk = isinstance(e, RiskControlError)
    prefix = f"{ctx}: " if ctx else ""
    if is_risk:
        log_bus.log(f"🚫 风控拦截 {ctx}: {e}")
    else:
        log_bus.log(f"{prefix}{e}")
    return JSONResponse(
        status_code=429 if is_risk else 500,
        content={"error": str(e), "isRisk": is_risk},
    )


def _require_login() -> JSONResponse | None:
    """未登录返回 401 响应,否则 None。"""
    if SESSION["status"] != "login":
        return JSONResponse(status_code=401, content={"error": "未登录"})
    return None


# ===== 扫码登录 =====

@app.get("/api/qr/start")
async def qr_start():
    try:
        cl = nclient.get_client()
        key = await ncm.qr_key(cl)
        qrcode_dataurl = ncm.qr_create(key)
        log_bus.log("已生成登录二维码,等待扫码...")
        return {"key": key, "qrcode": qrcode_dataurl}
    except Exception as e:
        return _error_response(e, "生成二维码失败")


@app.get("/api/qr/check")
async def qr_check(key: str):
    try:
        cl = nclient.get_client()
        r = await ncm.qr_check(cl, key)
        code = r["code"]
        # 诊断:非 801 状态都记日志,便于定位扫码后到底发生了什么
        if code != 801:
            cookie_len = len(r.get("cookie") or "")
            log_bus.log(f"qr_check code={code} cookie长度={cookie_len} msg={r.get('message')}")
        if code == 803:
            cookie = r["cookie"]
            has_music_u = "MUSIC_U" in cookie
            log_bus.log(f"扫码授权返回,cookie 长度={len(cookie)}, 含 MUSIC_U={has_music_u}")
            if not cookie or not has_music_u:
                log_bus.log("⚠️ 登录 cookie 不完整(缺 MUSIC_U),可能被风控或需重试")
                return {"code": 804, "message": "登录凭证不完整,请刷新二维码重新扫码"}
            # 拉用户信息 (容错)
            nickname = "我"
            uid = ""
            try:
                st = await ncm.login_status(cl, cookie, log=log_bus.log)
                # uid 可能在 account.id 或 profile.userId;nickname 在 profile.nickname
                account = st.get("account") or {}
                profile = st.get("profile") or {}
                uid = str(account.get("id") or profile.get("userId") or "")
                nickname = profile.get("nickname") or "我"
                log_bus.log(f"已拉取用户信息: uid={uid or '(空)'}, 昵称={nickname}")
            except Exception as e2:
                log_bus.log(f"⚠️ 拉取用户信息失败(不影响登录): {e2}")
            # 兜底:从 MUSIC_U cookie 的 JWT payload 里解 userId
            if not uid:
                uid = ncm.uid_from_cookie(cookie)
                if uid:
                    log_bus.log(f"从 MUSIC_U 解析出 uid={uid}")
            SESSION.update({"cookie": cookie, "uid": uid, "nickname": nickname, "status": "login"})
            _save_session()
            log_bus.log(f"✅ 登录成功: {nickname} (uid={uid or '未知'})")
            return {"code": code, "message": "授权成功", "nickname": nickname, "uid": uid}
        return {"code": code, "message": r["message"]}
    except Exception as e:
        return _error_response(e, "扫码状态查询失败")


@app.get("/api/session")
async def session():
    return {
        "status": SESSION["status"],
        "nickname": SESSION["nickname"],
        "uid": SESSION["uid"],
    }


@app.post("/api/logout")
async def logout():
    _clear_session()
    log_bus.log("已退出登录")
    return {"ok": True}


# ===== 歌单 / 歌曲 =====

@app.get("/api/playlists")
async def playlists():
    unauth = _require_login()
    if unauth:
        return unauth
    try:
        cl = nclient.get_client()
        pl = await ncm.user_playlist(cl, SESSION["uid"], SESSION["cookie"], 200)
        like_name = SESSION["nickname"] + "喜欢的音乐"
        first_id = pl[0]["id"] if pl else None
        list_ = [
            {
                "id": p.get("id"),
                "name": p.get("name"),
                "trackCount": p.get("trackCount"),
                "cover": p.get("coverImgUrl"),
                "isLikeList": p.get("name") == like_name or (first_id and p.get("id") == first_id),
            }
            for p in pl
        ]
        return {"playlists": list_}
    except Exception as e:
        return _error_response(e, "拉取歌单失败")


@app.get("/api/playlist/{pid}/songs")
async def playlist_songs(pid: str):
    unauth = _require_login()
    if unauth:
        return unauth
    try:
        cl = nclient.get_client()
        log_bus.log(f"开始拉取歌单 {pid} 的曲目...")
        songs = await ncm.playlist_detail_all(cl, pid, SESSION["cookie"], log=log_bus.log)
        log_bus.log(f"拉取完成,共 {len(songs)} 首")
        return {"songs": songs}
    except Exception as e:
        return _error_response(e, "拉取曲目失败")


# ===== AI 配置 =====

@app.get("/api/config")
async def get_config():
    return config.public_view()


@app.post("/api/config")
async def post_config(payload: dict):
    config.save(payload or {})
    log_bus.log("AI 配置已更新")
    return {"ok": True}


@app.post("/api/config/categories/reset")
async def reset_categories():
    """重置分类标签为默认(DEFAULT_CATEGORIES 单一数据源)。"""
    defaults = list(classifier.DEFAULT_CATEGORIES)
    config.save({"categories": defaults})
    log_bus.log(f"分类标签已重置为默认({len(defaults)} 个)")
    return {"ok": True, "categories": defaults}


@app.post("/api/config/test")
async def test_ai_config(payload: dict):
    try:
        cfg = dict(payload or {})
        if cfg.get("apiKey") == "***已设置***":
            cfg["apiKey"] = config.real_ai_config().get("apiKey", "")
        reply = await classifier.test_config(cfg)
        log_bus.log("AI 配置测试通过")
        return {"ok": True, "reply": reply}
    except Exception as e:
        return JSONResponse(status_code=400, content={"error": str(e)})


# ===== 分类 =====

@app.post("/api/classify")
async def classify(payload: dict):
    songs = (payload or {}).get("songs")
    if not isinstance(songs, list) or not songs:
        return JSONResponse(status_code=400, content={"error": "未选择歌曲"})
    try:
        ai_cfg = config.real_ai_config()
        categories = config.load().get("categories", [])
        log_bus.log(f"开始分类 {len(songs)} 首歌曲(模型 {ai_cfg.get('model')})...")
        # 启动新分类前重置停止标志
        _classify_stop["flag"] = False
        result, stopped = await classifier.classify_songs(
            ai_cfg, songs, categories, log=log_bus.log, should_stop=_classify_should_stop
        )
        if stopped:
            log_bus.log(f"⏹ 分类已停止,返回已分类的 {len(result)} 首")
            return {"songs": result, "stopped": True}
        log_bus.log("✅ 分类完成")
        return {"songs": result}
    except Exception as e:
        log_bus.log(f"分类失败: {e}")
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.post("/api/classify/stop")
async def classify_stop():
    """请求停止当前正在进行的分类。下一批开始前生效,已分类部分保留。"""
    _classify_stop["flag"] = True
    log_bus.log("收到停止分类请求,将在当前批次完成后终止...")
    return {"ok": True}


# ===== 建歌单 =====

@app.post("/api/build")
async def build(payload: dict):
    unauth = _require_login()
    if unauth:
        return unauth
    groups = (payload or {}).get("groups")
    if not isinstance(groups, list):
        return JSONResponse(status_code=400, content={"error": "参数错误"})
    report = []
    log_bus.log(f"开始创建 {len(groups)} 个分类歌单...")
    cl = nclient.get_client()
    cookie = SESSION["cookie"]
    for g in groups:
        ids = [s.get("id") for s in g.get("songs", []) if s.get("id")]
        if not ids:
            report.append({"name": g.get("name"), "status": "skipped", "reason": "空歌单"})
            continue
        try:
            # 幂等检查
            exist = await ncm.find_playlist_by_name(cl, SESSION["uid"], g["name"], cookie)
            if exist:
                log_bus.log(f"歌单「{g['name']}」已存在(id={exist.get('id')})")
                pid = exist.get("id")
            else:
                pid = await ncm.create_playlist(cl, g["name"], cookie)
                log_bus.log(f"✅ 已创建歌单「{g['name']}」(id={pid})")
                await asyncio.sleep(0.8)
            await ncm.playlist_tracks(cl, pid, ids, "add", cookie)
            log_bus.log(f"已向「{g['name']}」添加 {len(ids)} 首")
            report.append({"name": g["name"], "id": pid, "count": len(ids), "status": "ok"})
            await asyncio.sleep(0.6)
        except Exception as e:
            is_risk = isinstance(e, RiskControlError)
            log_bus.log(f"⚠️ 歌单「{g.get('name')}」处理失败: {e}")
            report.append({
                "name": g.get("name"), "status": "error",
                "reason": str(e), "isRisk": is_risk,
            })
    log_bus.log("🎉 全部完成")
    return {"report": report}


# ===== 日志流 SSE =====

@app.get("/api/logs/stream")
async def logs_stream():
    q = await log_bus.subscribe()

    async def event_gen():
        try:
            while True:
                line = await q.get()
                yield f"data: {json.dumps({'line': line})}\n\n"
        finally:
            log_bus.unsubscribe(q)

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


# ===== 静态前端 =====

@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


# 把静态资源挂到根 (前端以 /style.css /app.js 引用)
app.mount("/", StaticFiles(directory=STATIC_DIR), name="static")


@app.on_event("shutdown")
async def _shutdown():
    await nclient.close_client()
