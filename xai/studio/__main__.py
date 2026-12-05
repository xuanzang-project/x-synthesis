from __future__ import annotations

import argparse


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the local XAI Studio web application")
    parser.add_argument("--host", default="127.0.0.1", choices=("127.0.0.1", "localhost", "::1"))
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    try:
        import uvicorn
    except ImportError as error:
        parser.error("Install the Studio dependencies with: python3 -m pip install -r requirements-xai-studio.txt")
        raise error
    uvicorn.run("xai.studio.app:app", host=args.host, port=args.port, reload=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
