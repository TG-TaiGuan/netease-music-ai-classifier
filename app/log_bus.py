"""SSE 日志总线。

任何模块调 log(line) 即可广播一条带时间戳的日志,
所有 /api/logs/stream 的 SSE 订阅者都会收到。
"""
import asyncio
from datetime import datetime

# 订阅者:每个是一个 asyncio.Queue
_subscribers: set[asyncio.Queue] = set()


def log(line: str) -> None:
    """广播一条日志 (同步函数,安全在异步上下文调用)。"""
    time = datetime.now().strftime("%H:%M:%S")
    msg = f"[{time}] {line}"
    print(msg, flush=True)
    for q in list(_subscribers):
        try:
            q.put_nowait(msg)
        except asyncio.QueueFull:
            pass  # 慢消费者丢弃,不阻塞


async def subscribe() -> asyncio.Queue:
    """订阅日志流,返回一个 queue。用完必须 unsubscribe。"""
    q: asyncio.Queue = asyncio.Queue(maxsize=500)
    _subscribers.add(q)
    await q.put("[终端已连接]")
    return q


def unsubscribe(q: asyncio.Queue) -> None:
    _subscribers.discard(q)
