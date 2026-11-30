"""Price Checker - theo dõi giá sản phẩm từ link web.

Cách dùng:
  python price_checker.py add <url> <giá_mục_tiêu> [--selector "CSS selector"]
  python price_checker.py check
  python price_checker.py list
  python price_checker.py remove <số_thứ_tự>
  python price_checker.py test-telegram

Telegram: đặt biến môi trường TELEGRAM_BOT_TOKEN và TELEGRAM_CHAT_ID.
"""
import argparse, json, os, re, sys
from datetime import datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup

DATA = Path(__file__).with_name("products.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (PriceChecker/1.0)"}


def load():
    return json.loads(DATA.read_text(encoding="utf-8")) if DATA.exists() else []


def save(items):
    DATA.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_price(text):
    """Chuyển '1.299.000đ' hoặc '$1,299.50' thành số."""
    m = re.search(r"\d[\d.,\s]*", text)
    if not m:
        return None
    s = m.group().strip().replace(" ", "")
    dec = re.search(r"[.,](\d{1,2})$", s)
    if dec and s.count(dec.group()[0]) == 1 and (dec.group()[0] == "." and "," in s or len(dec.group(1)) == 2 or s.count(",") + s.count(".") == 1 and len(dec.group(1)) != 3):
        s = re.sub(r"[.,]", "", s[:dec.start()]) + "." + dec.group(1)
    else:
        s = re.sub(r"[.,]", "", s)
    try:
        return float(s)
    except ValueError:
        return None


def fetch_price(url, selector=None):
    html = requests.get(url, headers=HEADERS, timeout=15).text
    soup = BeautifulSoup(html, "html.parser")
    if selector:
        el = soup.select_one(selector)
        return parse_price(el.get_text()) if el else None
    # Thử các thẻ giá phổ biến
    meta = soup.find("meta", {"property": "product:price:amount"}) or soup.find("meta", {"itemprop": "price"})
    if meta and meta.get("content"):
        return parse_price(meta["content"])
    el = soup.select_one('[itemprop="price"], .price, #price')
    return parse_price(el.get_text()) if el else None


def send_telegram(text):
    """Gửi tin nhắn Telegram. Trả về True nếu thành công."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("Chưa đặt TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID, bỏ qua thông báo.")
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data={"chat_id": chat_id, "text": text},
            timeout=15,
        )
        r.raise_for_status()
        return True
    except requests.RequestException as e:
        print(f"Gửi Telegram thất bại: {type(e).__name__}")
        return False


def cmd_test_telegram(_):
    ok = send_telegram("Price Checker: tin nhắn thử nghiệm thành công!")
    print("Đã gửi." if ok else "Chưa gửi được.")


def cmd_add(a):
    items = load()
    items.append({"url": a.url, "target": a.target, "selector": a.selector, "history": []})
    save(items)
    print("Đã thêm sản phẩm.")


def cmd_check(_):
    items = load()
    for i, it in enumerate(items, 1):
        try:
            price = fetch_price(it["url"], it.get("selector"))
        except requests.RequestException as e:
            print(f"[{i}] Lỗi tải trang: {e}")
            continue
        if price is None:
            print(f"[{i}] Không tìm thấy giá. Hãy thêm --selector.")
            continue
        it["history"].append({"time": datetime.now().isoformat(timespec="seconds"), "price": price})
        flag = "  >>> GIÁ ĐÃ ĐẠT MỤC TIÊU!" if price <= it["target"] else ""
        print(f"[{i}] {price:,.0f} (mục tiêu {it['target']:,.0f}){flag}\n    {it['url']}")
        if price <= it["target"] and it.get("notified_price") != price:
            msg = f"Giá đã đạt mục tiêu!\nGiá hiện tại: {price:,.0f} (mục tiêu {it['target']:,.0f})\n{it['url']}"
            if send_telegram(msg):
                it["notified_price"] = price
    save(items)


def cmd_list(_):
    for i, it in enumerate(load(), 1):
        last = it["history"][-1]["price"] if it["history"] else "chưa kiểm tra"
        print(f"[{i}] mục tiêu {it['target']} | gần nhất: {last} | {it['url']}")


def cmd_remove(a):
    items = load()
    if 1 <= a.index <= len(items):
        items.pop(a.index - 1)
        save(items)
        print("Đã xoá.")
    else:
        sys.exit("Số thứ tự không hợp lệ.")


def main():
    p = argparse.ArgumentParser(description="Theo dõi giá sản phẩm")
    s = p.add_subparsers(dest="cmd", required=True)
    add = s.add_parser("add"); add.add_argument("url"); add.add_argument("target", type=float)
    add.add_argument("--selector"); add.set_defaults(f=cmd_add)
    s.add_parser("check").set_defaults(f=cmd_check)
    s.add_parser("test-telegram").set_defaults(f=cmd_test_telegram)
    s.add_parser("list").set_defaults(f=cmd_list)
    rm = s.add_parser("remove"); rm.add_argument("index", type=int); rm.set_defaults(f=cmd_remove)
    a = p.parse_args(); a.f(a)


if __name__ == "__main__":
    main()
