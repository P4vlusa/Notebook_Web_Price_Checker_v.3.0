#!/usr/bin/env python3
"""Chạy check giá cho các shop chặn IP GitHub, ngay trên máy local.

Danh sách shop chạy local nằm trong local_shops.json (thêm/bớt tùy ý).
Các shop còn lại vẫn chạy online trên GitHub như bình thường.

Quy trình:
  1. git pull   (lấy kết quả Online mới nhất + link mới)
  2. (--weekly) tìm link mới cho shop local -> tự thêm vào data/*.json
  3. check giá shop local (link lỗi thử lại bằng trình duyệt)
  4. ghi vào results/YYYY_MM_DD.csv, GIỮ NGUYÊN dòng Online đã có, cột Mode = Local
  5. git commit + push lên GitHub

Cách dùng:
  python run_local.py                  # check giá hằng ngày
  python run_local.py --weekly         # tìm link mới + check giá
  python run_local.py --show-browser   # hiện cửa sổ trình duyệt (khi shop bắt xác minh)
  python run_local.py --no-push        # chỉ chạy, không đẩy lên GitHub
  python run_local.py --list           # xem shop nào đang chạy local / online
"""
import argparse, subprocess, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import check_all as C

BASE = Path(__file__).parent
TZ = timezone(timedelta(hours=7))  # GMT+7


def run(cmd, check=False):
    print("\n>>>", " ".join(cmd), flush=True)
    rc = subprocess.run(cmd, cwd=BASE).returncode
    if check and rc != 0:
        sys.exit(f"Lệnh lỗi (mã {rc}): {' '.join(cmd)}")
    return rc


def py(*args):
    return run([sys.executable, *args])


def main():
    ap = argparse.ArgumentParser(description="Check giá các shop chạy local")
    ap.add_argument("--weekly", action="store_true", help="tìm link mới trước khi check giá")
    ap.add_argument("--pages", type=int, default=10, help="số trang danh mục khi tìm link mới")
    ap.add_argument("--show-browser", action="store_true", help="hiện cửa sổ trình duyệt")
    ap.add_argument("--no-browser", action="store_true", help="không thử lại link lỗi bằng trình duyệt")
    ap.add_argument("--no-push", action="store_true", help="không commit/push lên GitHub")
    ap.add_argument("--list", action="store_true", help="in danh sách shop local / online rồi thoát")
    a = ap.parse_args()

    local = C.local_shops()
    agencies = sorted({p.stem for p in C.DATA_DIR.glob("*.json")})
    if a.list:
        print("Chạy LOCAL :", ", ".join(local) or "(trống)")
        print("Chạy ONLINE:", ", ".join(x for x in agencies if x.lower() not in {s.lower() for s in local}))
        return
    if not local:
        sys.exit("local_shops.json chưa có shop nào.")
    print("Shop chạy local:", ", ".join(local))

    use_git = (BASE / ".git").exists() and not a.no_push
    if use_git:
        run(["git", "pull", "--rebase", "--autostash"])
    elif not a.no_push:
        print("Thư mục này chưa phải git clone của repo -> chỉ chạy và lưu kết quả tại máy, không push.")

    if a.weekly:
        py("discover.py", "--shops", "local", "--pages", str(a.pages))

    chk = ["check_all.py", "check", "--shops", "local"]
    if not a.no_browser:
        chk.append("--browser")
    if a.show_browser:
        chk.append("--show-browser")
    py(*chk)

    out = f"results/{datetime.now(TZ).strftime('%Y_%m_%d')}.csv"
    py("export_prices.py", "--shops", "local", "--merge", "--out", out)

    if use_git:
        run(["git", "add", "-f", "data", "results"])
        if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=BASE).returncode != 0:
            run(["git", "commit", "-m", f"Local price check {datetime.now(TZ):%Y-%m-%d %H:%M} (GMT+7)"])
            run(["git", "pull", "--rebase", "--autostash"])
            if run(["git", "push"]) != 0:
                print("Push lỗi. Kiểm tra đăng nhập GitHub rồi chạy: git push")
        else:
            print("Không có thay đổi để đẩy lên.")
    print("\nXong. Kết quả:", out)


if __name__ == "__main__":
    main()
