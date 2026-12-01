#!/usr/bin/env python3
"""Xuất giá đã check ra file CSV (giờ GMT+7).

Cột: Ngày check | Giờ check | Đại lý | Tên sản phẩm | Giá | Link check | Mode

  python export_prices.py                  # lần check mới nhất của mỗi link -> gia_check.csv
  python export_prices.py --history        # toàn bộ lịch sử các lần check
  python export_prices.py --agency Xgear   # chỉ 1 đại lý
  python export_prices.py --out ketqua.csv # đặt tên file
  python export_prices.py --shops local --merge --out results/2026_12_01.csv
      # chỉ xuất shop local, GIỮ NGUYÊN dòng của các shop khác đã có trong file
      # (để file kết quả trong ngày có cả shop Online lẫn Local)

Mode: Online = check trên GitHub, Local = check trên máy local.
"""
import argparse, csv, sys
from datetime import datetime, timedelta, timezone

import check_all as C

TZ = timezone(timedelta(hours=7))  # GMT+7
HEADER = ["Ngày check", "Giờ check", "Đại lý", "Tên sản phẩm", "Giá", "Link check", "Mode"]


def to_local(s):
    """Đổi chuỗi thời gian về GMT+7. Chuỗi không ghi múi giờ coi như đã là GMT+7."""
    dt = datetime.fromisoformat(s)
    return dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt.astimezone(TZ)


def build_rows(store, agency=None, history=False, shops=None):
    rows = []
    for url, r in store.items():
        if agency and agency.lower() not in r["agency"].lower():
            continue
        if not C.in_group(r["agency"], shops):
            continue
        entries = r.get("history", [])
        if not history:
            entries = entries[-1:]
        for e in entries:
            if not e.get("price"):
                continue
            t = to_local(e["time"])
            mode = e.get("mode") or r.get("mode") or ""
            rows.append([t.strftime("%d/%m/%Y"), t.strftime("%H:%M:%S"), r["agency"],
                         r["model"], int(round(e["price"])), url, mode, t])
    rows.sort(key=lambda x: (x[2].lower(), x[3].lower(), x[7]))
    return [x[:7] for x in rows]


def read_existing(out, drop_agencies):
    """Đọc file CSV cũ, bỏ các dòng thuộc đại lý sắp ghi lại."""
    if not out.exists():
        return []
    keep = []
    with out.open(newline="", encoding="utf-8-sig") as f:
        rd = csv.reader(f)
        next(rd, None)  # bỏ dòng tiêu đề
        for row in rd:
            if len(row) < 6:
                continue
            row = (row + [""])[:7]          # file cũ chưa có cột Mode
            if not row[6]:
                row[6] = "Local" if C.in_group(row[2], "local") else "Online"
            if row[2].strip().lower() not in drop_agencies:
                keep.append(row)
    return keep


def main():
    ap = argparse.ArgumentParser(description="Xuất giá đã check ra CSV (GMT+7)")
    ap.add_argument("--agency")
    ap.add_argument("--history", action="store_true", help="xuất mọi lần check, không chỉ lần mới nhất")
    ap.add_argument("--shops", choices=["all", "local", "online"], default="all",
                    help="local = shop trong local_shops.json, online = các shop còn lại")
    ap.add_argument("--merge", action="store_true",
                    help="giữ lại dòng của các đại lý khác đã có trong file --out")
    ap.add_argument("--out", default="gia_check.csv")
    a = ap.parse_args()

    store = C.load_store()
    if not store and not a.merge:
        sys.exit("Chưa có dữ liệu giá. Hãy chạy: python check_all.py check")
    rows = build_rows(store, a.agency, a.history, a.shops)
    out = C.BASE / a.out
    out.parent.mkdir(parents=True, exist_ok=True)

    if a.merge:
        # các đại lý thuộc nhóm đang xuất -> thay dòng cũ bằng dòng mới
        mine = {r["agency"].strip().lower() for r in store.values()
                if C.in_group(r["agency"], a.shops) and (not a.agency or a.agency.lower() in r["agency"].lower())}
        old = read_existing(out, mine)
        rows = sorted(old + rows, key=lambda x: (x[2].lower(), x[3].lower(), x[0], x[1]))

    try:
        f = out.open("w", newline="", encoding="utf-8-sig")
    except PermissionError:
        out = out.with_name(out.stem + "_" + datetime.now(TZ).strftime("%H%M%S") + out.suffix)
        print("File đang mở trong Excel, ghi sang file mới:", out.name)
        f = out.open("w", newline="", encoding="utf-8-sig")
    with f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerows(rows)
    print(f"Đã xuất {len(rows)} dòng -> {out}")


if __name__ == "__main__":
    main()
