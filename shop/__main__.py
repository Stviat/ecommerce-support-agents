import argparse
from pathlib import Path
import threading
import webbrowser

import uvicorn
from shop.app import create_app


def main():
    parser = argparse.ArgumentParser(description="声屿 · 本地模拟商城")
    parser.add_argument("--port", default=8765, type=int)
    parser.add_argument("--db", type=Path, default=Path(__file__).with_name("shop-demo.db"))
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--live", action="store_true", help="使用 DeepSeek Flash，按实际调用计费")
    args = parser.parse_args()
    planner = None
    if args.live:
        from shop.credentials import get_key
        from shop.planner import DeepSeekPlanner
        key = get_key()
        if not key:
            parser.error("在线模式需要 DEEPSEEK_API_KEY。移除 --live 即可离线体验。")
        planner = DeepSeekPlanner(key)
        del key
    app = create_app(args.db, planner)
    if args.open:
        threading.Timer(1.2, webbrowser.open, args=[f"http://127.0.0.1:{args.port}"]).start()
    try:
        uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)
    finally:
        if planner is not None:
            planner.close()


if __name__ == "__main__":
    main()
