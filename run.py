"""网易云「我喜欢的音乐」AI 分类工具 —— Python 版启动入口。

用法:
    python run.py            # 默认 0.0.0.0:3456
    python run.py --port 8000
"""
import argparse

import uvicorn


def main():
    # Windows 控制台默认 GBK,emoji 会崩;强制 stdout 用 utf-8
    try:
        import sys
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="网易云 AI 分类工具 (Python)")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址")
    parser.add_argument("--port", type=int, default=3456, help="监听端口")
    args = parser.parse_args()

    print("\n  [music] 网易云 AI 分类工具 (Python) 已启动")
    print(f"  -> 打开浏览器访问: http://localhost:{args.port}\n")

    uvicorn.run("app.main:app", host=args.host, port=args.port, reload=False)


if __name__ == "__main__":
    main()
