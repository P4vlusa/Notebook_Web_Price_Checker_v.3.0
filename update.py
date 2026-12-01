#!/usr/bin/env python3
"""Chạy trọn quy trình: tìm link mới -> check giá -> xuất CSV.

  python update.py                  # chạy đủ 3 bước, tất cả đại lý
  python update.py --agency Xgear   # chỉ 1 đại lý
  python update.py --skip-discover  # bỏ bước tìm link mới
  python update.py --browser        # check giá thử lại link lỗi bằng trình duyệt
  python update.py --pages 10       # số trang danh mục tối đa khi tìm link mới
  python update.py --shops online   # chỉ shop chạy online (bỏ shop trong local_shops.json)
"""
import argparse, subprocess, sys
from pathlib import Path

BASE = Path(__file__).parent


def run(args):
    print("\n>>>", "python", " ".join(args), flush=True)
    return subprocess.run([sys.executable] + args, cwd=BASE).returncode


def main():
    ap = argparse.ArgumentParser(description="Tìm link mới, check giá, xuất CSV")
    ap.add_argument("--agency")
    ap.add_argument("--skip-discover", action="store_true")
    ap.add_argument("--browser", action="store_true")
    ap.add_argument("--pages", type=int, default=10)
    ap.add_argument("--shops", choices=["all", "local", "online"], default="all",
                    help="local = shop trong local_shops.json, online = các shop còn lại")
    a = ap.parse_args()
    ag = (["--agency", a.agency] if a.agency else []) + ["--shops", a.shops]

    if not a.skip_discover:
        if run(["discover.py", "--pages", str(a.pages)] + ag) != 0:
            print("Bước tìm link mới bị lỗi, vẫn tiếp tục check giá với danh sách hiện có.")
    if run(["check_all.py", "check"] + ag + (["--browser"] if a.browser else [])) != 0:
        sys.exit("Bước check giá bị lỗi.")
    run(["export_prices.py"] + ag)


if __name__ == "__main__":
    main()
