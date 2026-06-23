"""AI 分类模块 —— httpx 直调 OpenAI 兼容接口 (自定义 base_url / api_key / model)。

与 Node 版 lib/classifier.js 行为对齐:
- SYSTEM_PROMPT / user prompt 格式一致
- 批量分类 (默认 20 首/批) + 3 次重试 + 失败降级为「未分类」
- 健壮的 JSON 提取 (兼容 markdown 代码块)
"""
import asyncio
import json
import re

import httpx

# 默认分类体系 (用户可在前端改)
DEFAULT_CATEGORIES = [
    "治愈", "伤感", "热血", "放松", "深夜", "通勤", "运动", "欢快",
    "华语流行", "欧美", "日系", "韩流", "民谣", "电子", "说唱", "摇滚", "古典", "纯音乐",
]

SYSTEM_PROMPT = (
    "你是一个专业的音乐分类助手。用户会给你一批歌曲(歌名+歌手+专辑),请你判断每首歌最适合的单一分类。\n"
    "你只能从给定的【类别列表】中选择,不能自创类别。\n"
    "输出必须是合法 JSON 数组,不要包含任何 markdown 代码块标记或多余文字。\n"
    '每个元素格式: { "id": 歌曲id(数字或字符串原样返回), "category": "类别名", "reason": "一句话理由(不超过20字)" }\n'
    '如果某首歌信息不足无法判断,category 填 "未分类"。'
)


def _build_user_prompt(songs: list[dict], categories: list[str]) -> str:
    lines = [
        f"{s.get('id')}\t{s.get('name')} - {s.get('artists')}"
        + (f" ({s.get('album')})" if s.get("album") else "")
        for s in songs
    ]
    return (
        f"【类别列表】\n{'、'.join(categories)}\n\n"
        "【歌曲列表】(格式: id\\t歌名 - 歌手 (专辑))\n"
        f"{chr(10).join(lines)}\n\n"
        "请为每首歌输出分类,JSON 数组。"
    )


def _extract_json_array(text: str) -> list:
    """健壮地从模型输出里提取 JSON 数组。"""
    if not text:
        raise RuntimeError("空响应")
    # 去 markdown 代码块
    t = text.strip()
    t = re.sub(r"^```(?:json)?", "", t, flags=re.IGNORECASE).strip()
    t = re.sub(r"```$", "", t, flags=re.IGNORECASE).strip()
    try:
        return json.loads(t)
    except Exception:
        pass
    start = t.find("[")
    end = t.rfind("]")
    if start >= 0 and end > start:
        return json.loads(t[start : end + 1])
    raise RuntimeError("无法解析为 JSON 数组")


async def _classify_batch(client: httpx.AsyncClient, cfg: dict, songs: list[dict], categories: list[str]) -> dict:
    """分类一批,返回 {str(id): {category, reason}}。"""
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": _build_user_prompt(songs, categories)},
    ]
    url = cfg["baseUrl"].rstrip("/") + "/chat/completions"
    body = {"model": cfg["model"], "messages": messages, "temperature": 0.2}
    headers = {"Content-Type": "application/json"}
    if cfg.get("apiKey"):
        headers["Authorization"] = f"Bearer {cfg['apiKey']}"

    resp = await client.post(url, json=body, headers=headers)
    raw = resp.text
    if resp.status_code != 200:
        raise RuntimeError(f"AI 接口 {resp.status_code}: {raw[:300]}")
    data = json.loads(raw)
    content = (data.get("choices") or [{}])[0].get("message", {}).get("content")
    if not content:
        raise RuntimeError("AI 返回内容为空")
    arr = _extract_json_array(content)

    result: dict[str, dict] = {}
    for item in arr:
        result[str(item.get("id"))] = {
            "category": item.get("category") or "未分类",
            "reason": item.get("reason") or "",
        }
    return result


async def classify_songs(
    cfg: dict,
    songs: list[dict],
    categories: list[str],
    *,
    log=None,
    batch_size: int = 20,
    should_stop=None,
) -> tuple[list[dict], bool]:
    """对外:分类一批歌曲,带重试。

    返回 (results, stopped):
      - results: [{...song, category, reason}],已分类的部分
      - stopped: 是否因 should_stop() 提前终止

    should_stop: 可选的无参可调用对象,每批开始前检查;返回真值则停止后续批次,
                 已分类部分照样返回(不抛异常)。
    """
    if not cfg.get("baseUrl") or not cfg.get("model"):
        raise RuntimeError("未配置 AI 接口(base_url / model 必填)")

    results: list[dict] = []
    stopped = False
    timeout = httpx.Timeout(60.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        for i in range(0, len(songs), batch_size):
            # 停止检查 (在每批开始前)
            if should_stop is not None and should_stop():
                stopped = True
                if log:
                    log(f"⏹ 已手动停止:已分类 {len(results)}/{len(songs)} 首")
                break
            batch = songs[i : i + batch_size]
            if log:
                log(f"分类中 {i + 1}-{i + len(batch)} / {len(songs)} ...")
            last_err = None
            mapping = None
            for attempt in range(3):
                try:
                    mapping = await _classify_batch(client, cfg, batch, categories)
                    last_err = None
                    break
                except Exception as e:
                    last_err = e
                    if log:
                        log(f"第 {attempt + 1} 次尝试失败: {e},重试中...")
                    await asyncio.sleep(0.8 * (attempt + 1))

            if last_err is not None:
                if log:
                    log(f"⚠️ 本批分类失败,全部归入「未分类」: {last_err}")
                for s in batch:
                    results.append({**s, "category": "未分类", "reason": "分类失败"})
            else:
                for s in batch:
                    r = mapping.get(str(s.get("id"))) or {"category": "未分类", "reason": "未返回"}
                    results.append({**s, "category": r["category"], "reason": r["reason"]})
            # 批之间小间隔
            if i + batch_size < len(songs):
                await asyncio.sleep(0.4)
    return results, stopped


async def test_config(cfg: dict) -> str:
    """测试 AI 配置是否可用,返回模型回复。"""
    url = cfg["baseUrl"].rstrip("/") + "/chat/completions"
    body = {
        "model": cfg["model"],
        "messages": [{"role": "user", "content": "回复 ok"}],
        "max_tokens": 5,
    }
    headers = {"Content-Type": "application/json"}
    if cfg.get("apiKey"):
        headers["Authorization"] = f"Bearer {cfg['apiKey']}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, json=body, headers=headers)
        raw = resp.text
        if resp.status_code != 200:
            raise RuntimeError(f"{resp.status_code}: {raw[:200]}")
        data = json.loads(raw)
    return (data.get("choices") or [{}])[0].get("message", {}).get("content") or "(无内容)"
