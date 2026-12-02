"""確定結果照合＆戦績JSON更新スクリプト（`uv run keiba-settle` のラッパー）。"""

from keiba_lab.cli import settle_main

if __name__ == "__main__":
    settle_main()
