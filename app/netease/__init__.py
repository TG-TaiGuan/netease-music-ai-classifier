"""网易云 weapi 接口自研封装。

三层:
- crypto.py  纯加密函数 (输入明文 dict → 输出加密 payload)
- client.py  httpx 异步请求 + 防风控
- api.py     业务语义 (登录/歌单/曲目/建歌单)
"""
