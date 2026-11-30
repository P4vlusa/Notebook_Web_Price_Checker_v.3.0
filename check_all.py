"""Kiểm tra giá hàng loạt từ các file JSON trong thư mục data/.

Mỗi file JSON có dạng: {"agency": "Tên shop", "urls": [{"model", "url", "selector": [...]}]}

Cách dùng:
  python check_all.py check                      # kiểm tra tất cả
  python check_all.py check --agency Xgear       # chỉ một shop
  python check_all.py check --match "TUF"        # chỉ model có chứa chữ này
  python check_all.py check --limit 20           # thử 20 link đầu mỗi shop
  python check_all.py report                     # shop rẻ nhất cho từng model
  python check_all.py check --min-drop 3         # báo Telegram khi giảm từ 3%

Telegram: đặt biến môi trường TELEGRAM_BOT_TOKEN và TELEGRAM_CHAT_ID.
Kết quả lưu ở prices.json (lịch sử giá) và prices.csv.
"""
import argparse, csv, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE = Path(__file__).parent
DATA_DIR = BASE / "data"
STORE = BASE / "prices.json"
CSV_OUT = BASE / "prices.csv"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
}
MAX_HISTORY = 30


def parse_price(text):
    """'1.299.000đ' / '$1,299.50' -> số. Trả None nếu không có số."""
    m = re.search(r"\d[\d.,\s]*", text or "")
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


def load_items(agency=None, match=None, limit=None):
    items = []
    for f in sorted(DATA_DIR.glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        name = d.get("agency", f.stem)
        if agency and agency.lower() not in name.lower():
            continue
        rows = d.get("urls", [])
        if match:
            rows = [r for r in rows if match.lower() in r["model"].lower()]
        if limit:
            rows = rows[:limit]
        for r in rows:
            sels = list(dict.fromkeys(r.get("selector") or []))   # bỏ selector trùng
            items.append({"agency": name, "model": r["model"], "url": r["url"], "selectors": sels})
    return items


def fetch_one(it, session, retries=2):
    """Trả (giá, lỗi)."""
    last = "lỗi không rõ"
    for attempt in range(retries + 1):
        try:
            r = session.get(it["url"], headers=HEADERS, timeout=20)
            if r.status_code != 200:
                last = f"HTTP {r.status_code}"
                if r.status_code in (404, 410):
                    break
                time.sleep(1 + attempt)
                continue
            soup = BeautifulSoup(r.text, "html.parser")
            for sel in it["selectors"]:
                try:
                    el = soup.select_one(sel)
                except Exception:
                    continue
                if el:
                    p = parse_price(el.get_text(" ", strip=True))
                    if p and p > 0:
                        return p, None
            return None, "không tìm thấy giá (trang có thể cần trình duyệt hoặc đã đổi giao diện)"
        except requests.RequestException as e:
            last = type(e).__name__
            time.sleep(1 + attempt)
    return None, last


def load_store():
    return json.loads(STORE.read_text(encoding="utf-8")) if STORE.exists() else {}


def send_telegram(text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("Chưa đặt TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID, bỏ qua thông báo.")
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          data={"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"}, timeout=15)
        r.raise_for_status()
        return True
    except requests.RequestException as e:
        print(f"Gửi Telegram thất bại: {type(e).__name__}")
        return False


def send_chunks(lines, header):
    """Telegram giới hạn ~4096 ký tự/tin, nên chia nhỏ."""
    chunk, size = [header], len(header)
    for ln in lines:
        if size + len(ln) + 1 > 3800:
            send_telegram("\n".join(chunk))
            chunk, size = [header], len(header)
        chunk.append(ln)
        size += len(ln) + 1
    if len(chunk) > 1:
        send_telegram("\n".join(chunk))


def cmd_check(a):
    items = load_items(a.agency, a.match, a.limit)
    if not items:
        sys.exit("Không có link nào. Hãy bỏ các file JSON vào thư mục data/.")
    store = load_store()
    print(f"Kiểm tra {len(items)} link với {a.workers} luồng...")
    now = datetime.now().isoformat(timespec="seconds")
    drops, errors, ok = [], {}, 0

    def work(it):
        with requests.Session() as s:
            return it, fetch_one(it, s)

    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for n, (it, (price, err)) in enumerate(ex.map(work, items), 1):
            rec = store.setdefault(it["url"], {"agency": it["agency"], "model": it["model"], "history": []})
            if price is None:
                rec["last_error"] = err
                errors.setdefault(it["agency"], []).append(err)
            else:
                ok += 1
                rec.pop("last_error", None)
                prev = rec["history"][-1]["price"] if rec["history"] else None
                if prev and price < prev and (prev - price) / prev * 100 >= a.min_drop:
                    pct = (prev - price) / prev * 100
                    drops.append((pct, f"- [{it['agency']}] {it['model']}: {prev:,.0f} -> {price:,.0f} (-{pct:.1f}%)\n  {it['url']}"))
                rec["history"].append({"time": now, "price": price})
                rec["history"] = rec["history"][-MAX_HISTORY:]
            rec["price"] = price if price is not None else rec.get("price")
            if n % 200 == 0:
                print(f"  ...{n}/{len(items)}")
                STORE.write_text(json.dumps(store, ensure_ascii=False, indent=1), encoding="utf-8")
            time.sleep(a.delay)

    STORE.write_text(json.dumps(store, ensure_ascii=False, indent=1), encoding="utf-8")
    write_csv(store)
    print(f"Lấy được giá: {ok}/{len(items)}. Giá giảm: {len(drops)}.")
    for ag, errs in sorted(errors.items()):
        print(f"  Lỗi {ag}: {len(errs)} link (ví dụ: {errs[0]})")
    if drops:
        drops.sort(reverse=True)
        send_chunks([d[1] for d in drops], f"Giá giảm ({len(drops)} sản phẩm):")


def write_csv(store):
    with CSV_OUT.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Shop", "Model", "Giá", "Giá trước đó", "Link"])
        for url, r in store.items():
            h = r["history"]
            w.writerow([r["agency"], r["model"], r.get("price") or "", h[-2]["price"] if len(h) > 1 else "", url])


def norm(model):
    return re.sub(r"[^a-z0-9]", "", model.lower())


def cmd_report(_):
    store = load_store()
    by_model = {}
    for url, r in store.items():
        if r.get("price"):
            by_model.setdefault(norm(r["model"]), []).append((r["price"], r["agency"], r["model"], url))
    rows = [(min(v), len(v), v) for v in by_model.values() if len(v) > 1]
    rows.sort(key=lambda x: x[0][2])
    for best, n, v in rows:
        worst = max(v)
        print(f"{best[2]}: rẻ nhất {best[0]:,.0f} tại {best[1]} ({n} shop, chênh {worst[0]-best[0]:,.0f})")
    print(f"{len(rows)} model có từ 2 shop trở lên.")


def main():
    p = argparse.ArgumentParser(description="Kiểm tra giá laptop hàng loạt")
    s = p.add_subparsers(dest="cmd", required=True)
    c = s.add_parser("check")
    c.add_argument("--agency"); c.add_argument("--match"); c.add_argument("--limit", type=int)
    c.add_argument("--workers", type=int, default=6); c.add_argument("--delay", type=float, default=0.2)
    c.add_argument("--min-drop", type=float, default=1.0, help="chỉ báo khi giảm từ % này")
    c.set_defaults(f=cmd_check)
    s.add_parser("report").set_defaults(f=cmd_report)
    a = p.parse_args(); a.f(a)


if __name__ == "__main__":
    main()
