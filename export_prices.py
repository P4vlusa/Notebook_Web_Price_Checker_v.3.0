#!/usr/bin/env python3
"""Xuất giá đã check ra file CSV (giờ GMT+7).

Cột: Ngày check | Giờ check | Đại lý | Tên sản phẩm | Giá | Link check

  python export_prices.py                  # lần check mới nhất của mỗi link -> gia_check.csv
  python export_prices.py --history        # toàn bộ lịch sử các lần check
  python export_prices.py --agency Xgear   # chỉ 1 đại lý
  python export_prices.py --out ketqua.csv # đặt tên file
"""
import argparse, csv, sys
from datetime import datetime, timedelta, timezone

import check_all as C

TZ = timezone(timedelta(hours=7))  # GMT+7
HEADER = ["Ngày check", "Giờ check", "Đại lý", "Tên sản phẩm", "Giá", "Link check"]


def to_local(s):
    """Đổi chuỗi thời gian về GMT+7. Chuỗi không ghi múi giờ coi như đã là GMT+7."""
    dt = datetime.fromisoformat(s)
    return dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt.astimezone(TZ)


def build_rows(store, agency=None, history=False):
    rows = []
    for url, r in store.items():
        if agency and agency.lower() not in r["agency"].lower():
            continue
        entries = r.get("history", [])
        if not history:
            entries = entries[-1:]
        for e in entries:
            if not e.get("price"):
                continue
            t = to_local(e["time"])
            rows.append([t.strftime("%d/%m/%Y"), t.strftime("%H:%M:%S"), r["agency"],
                         r["model"], int(round(e["price"])), url, t])
    rows.sort(key=lambda x: (x[2].lower(), x[3].lower(), x[6]))
    return [x[:6] for x in rows]


def main():
    ap = argparse.ArgumentParser(description="Xuất giá đã check ra CSV (GMT+7)")
    ap.add_argument("--agency")
    ap.add_argument("--history", action="store_true", help="xuất mọi lần check, không chỉ lần mới nhất")
    ap.add_argument("--out", default="gia_check.csv")
    a = ap.parse_args()

    store = C.load_store()
    if not store:
        sys.exit("Chưa có dữ liệu giá. Hãy chạy: python check_all.py check")
    rows = build_rows(store, a.agency, a.history)
    out = C.BASE / a.out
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
