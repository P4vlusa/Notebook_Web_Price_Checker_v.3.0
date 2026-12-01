#!/usr/bin/env python3
"""Gộp kết quả Online (GitHub) + Local (self-hosted runner) -> 1 file CSV + 1 tin Telegram.

  python merge_report.py --online art/online --local art/local --local-status online
  python merge_report.py --online art/online --local-status offline   # self-host không bật

Mỗi thư mục artifact có: run.json (kết quả check) và data/*.json (link mới nếu có).
- CSV: results/YYYY_MM_DD.csv, cột: Ngày check | Giờ check | Đại lý | Tên sản phẩm | Giá | Link check | Mode | Kết quả
  Self-host offline: vẫn liệt kê đủ sản phẩm của shop local, Kết quả = "self-host offline".
- Lịch sử giá gần nhất mỗi link: history/last_prices.json (để so với lần trước).
  Shop local khi offline không bị ghi đè -> lần sau so với lần self-host online gần nhất.
"""
import argparse, csv, json, shutil, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import check_all as C

TZ = timezone(timedelta(hours=7))  # GMT+7
HEADER = ["Ngày check", "Giờ check", "Đại lý", "Tên sản phẩm", "Giá", "Link check", "Mode", "Kết quả"]
HIST = C.BASE / "history" / "last_prices.json"


def load_json(p, default):
    p = Path(p)
    return json.loads(p.read_text(encoding="utf-8-sig")) if p.exists() else default


def copy_data(art_dir, group):
    """Chép data/*.json (đã thêm link mới) của nhóm shop tương ứng từ artifact vào repo. Trả số link mới."""
    added = {}
    src = Path(art_dir) / "data"
    if not src.exists():
        return added
    for f in src.glob("*.json"):
        d = load_json(f, {})
        ag = d.get("agency", f.stem)
        if not C.in_group(ag, group):
            continue
        dst = C.DATA_DIR / f.name
        old = len(load_json(dst, {}).get("urls", []))
        new = len(d.get("urls", []))
        if new > old:
            added[ag] = new - old
            shutil.copy(f, dst)
    return added


def fmt(v):
    return f"{v:,.0f}".replace(",", ".")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--online", help="thư mục artifact của job online")
    ap.add_argument("--local", help="thư mục artifact của job self-hosted")
    ap.add_argument("--local-status", choices=["online", "offline"], default="offline")
    ap.add_argument("--out")
    ap.add_argument("--no-telegram", action="store_true")
    a = ap.parse_args()

    now = datetime.now(TZ)
    out = C.BASE / (a.out or f"results/{now:%Y_%m_%d_%H%M}.csv")
    out.parent.mkdir(parents=True, exist_ok=True)
    hist = load_json(HIST, {})
    meta = hist.setdefault("_meta", {})

    runs = []
    new_links = {}
    if a.online:
        runs += load_json(Path(a.online) / "run.json", [])
        new_links.update(copy_data(a.online, "online"))
    local_ok = a.local_status == "online" and a.local and (Path(a.local) / "run.json").exists()
    if local_ok:
        runs += load_json(Path(a.local) / "run.json", [])
        new_links.update(copy_data(a.local, "local"))

    rows, changes = [], []
    for r in runs:
        t = datetime.fromisoformat(r["time"]).astimezone(TZ)
        price = r.get("price")
        res = "OK" if price else (r.get("error") or "không có giá")
        rows.append([t.strftime("%d/%m/%Y"), t.strftime("%H:%M:%S"), r["agency"], r["model"],
                     int(round(price)) if price else "", r["url"], r.get("mode", ""), res])
        if price:
            prev = hist.get(r["url"], {}).get("price")
                # bỏ qua thay đổi bất thường (giá cũ đọc nhầm, lệch > 3 lần)
            if prev and abs(price - prev) >= 1 and prev <= C.MAX_PRICE and 1/3 <= price / prev <= 3:
                changes.append((r["agency"], r["model"], prev, price, r["url"]))
            hist[r["url"]] = {"agency": r["agency"], "model": r["model"], "price": price,
                              "time": r["time"], "mode": r.get("mode", "")}

    offline_shops = []
    if not local_ok:
        # self-host offline: vẫn liệt kê đủ sản phẩm shop local
        for it in C.load_items(shops="local"):
            rows.append([now.strftime("%d/%m/%Y"), now.strftime("%H:%M:%S"), it["agency"], it["model"],
                         "", it["url"], "Local", "self-host offline"])
        offline_shops = sorted(C.local_shops())
    else:
        meta["last_local_online"] = now.isoformat(timespec="seconds")
    meta["last_run"] = now.isoformat(timespec="seconds")

    rows.sort(key=lambda x: (x[2].lower(), x[3].lower()))
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerows(rows)
    HIST.parent.mkdir(exist_ok=True)
    HIST.write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Đã ghi {len(rows)} dòng -> {out}")

    # ---------- Tin nhắn Telegram ----------
    by_shop = {}
    for x in rows:
        s = by_shop.setdefault(x[2], [0, 0, x[6], x[7]])
        s[0] += 1
        s[1] += x[7] == "OK"
    total = len(rows)
    ok = sum(1 for x in rows if x[7] == "OK")
    off = sum(1 for x in rows if x[7] == "self-host offline")
    lines = [f"📊 Check giá {now:%d/%m/%Y %H:%M} (GMT+7)",
             f"Tổng: {total} link | Có giá: {ok} | Lỗi/không giá: {total - ok - off} | Self-host offline: {off}",
             "", "Theo shop (có giá/tổng):"]
    for ag in sorted(by_shop, key=str.lower):
        n, k, mode, res = by_shop[ag]
        tag = " - self-host offline" if res == "self-host offline" else ""
        lines.append(f"• {ag} [{mode}]: {k}/{n}{tag}")
    if new_links:
        lines += ["", "🆕 Link mới: " + ", ".join(f"{k} +{v}" for k, v in sorted(new_links.items()))]
    if offline_shops:
        last = meta.get("last_local_online")
        lines += ["", f"⚠️ Self-host offline, chưa check: {', '.join(offline_shops)}.",
                  f"Lần self-host online gần nhất: {datetime.fromisoformat(last):%d/%m/%Y %H:%M}" if last
                  else "Chưa có lần self-host online nào.",
                  "Lần tới các shop này sẽ so giá với lần online gần nhất đó."]
    down = sorted([c for c in changes if c[3] < c[2]], key=lambda c: (c[3] - c[2]) / c[2])
    up = sorted([c for c in changes if c[3] > c[2]], key=lambda c: -(c[3] - c[2]) / c[2])
    lines += ["", f"💱 Thay đổi giá so với lần trước: {len(changes)} (giảm {len(down)}, tăng {len(up)})"]
    detail = []
    for ag, model, p0, p1, url in down + up:
        pct = (p1 - p0) / p0 * 100
        arrow = "🔻" if p1 < p0 else "🔺"
        detail.append(f"{arrow} [{ag}] {model}: {fmt(p0)} → {fmt(p1)} ({pct:+.1f}%)\n{url}")
    print("\n".join(lines))
    if a.no_telegram:
        return
    C.send_telegram("\n".join(lines))
    if detail:
        C.send_chunks(detail, "Chi tiết thay đổi giá:")


if __name__ == "__main__":
    main()
