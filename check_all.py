"""Kiểm tra giá hàng loạt từ các file JSON trong thư mục data/.

Mỗi file JSON có dạng: {"agency": "Tên shop", "urls": [{"model", "url", "selector": [...]}]}

Cách dùng:
  python check_all.py check                      # kiểm tra tất cả
  python check_all.py check --agency Xgear       # chỉ một shop
  python check_all.py check --match "TUF"        # chỉ model có chứa chữ này
  python check_all.py check --limit 20           # thử 20 link đầu mỗi shop
  python check_all.py report                     # shop rẻ nhất cho từng model
  python check_all.py check --min-drop 3         # báo Telegram khi giảm từ 3%
  python check_all.py check --browser            # link lỗi sẽ thử lại bằng trình duyệt thật
  python check_all.py check --browser --show-browser   # hiện cửa sổ trình duyệt (Hacom)
  python check_all.py check --shops local        # chỉ các shop trong local_shops.json
  python check_all.py check --shops online       # các shop còn lại (chạy trên GitHub)

Chế độ --browser cần cài thêm: pip install playwright && playwright install chromium

Telegram: đặt biến môi trường TELEGRAM_BOT_TOKEN và TELEGRAM_CHAT_ID.
Kết quả lưu ở prices.json (lịch sử giá) và prices.csv.
"""
import argparse, csv, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE = Path(__file__).parent
DATA_DIR = BASE / "data"
STORE = BASE / "prices.json"
CSV_OUT = BASE / "prices.csv"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
}
MAX_HISTORY = 30
LOCAL_FILE = BASE / "local_shops.json"   # danh sách shop chặn IP GitHub -> chạy trên máy local
DEFAULT_LOCAL = ["FRT", "Mobile World", "An Khang", "Phuc Anh"]
# Mode chạy ghi vào kết quả: trên GitHub Actions là Online, còn lại là Local
RUN_MODE = "Local" if (os.environ.get("RUNNER_ENVIRONMENT") == "self-hosted" or os.environ.get("GITHUB_ACTIONS") != "true") else "Online"
MIN_PRICE = 2_000_000   # giá laptop dưới mức này coi là đọc nhầm (quà tặng, phụ kiện, trả góp...)
MAX_PRICE = 300_000_000 # trên mức này coi là đọc nhầm (dính số)


def parse_price(text):
    """'1.299.000đ' / '$1,299.50' -> số. Trả None nếu không có số.
    Chỉ lấy MỘT con số: '28.990.000₫ 17%' -> 28990000 (không dính số % phía sau)."""
    m = re.search(r"\d{1,3}(?:(?:[.,]|\s(?=\d{3}\b))\d{3})+(?:[.,]\d{1,2}(?!\d))?|\d+(?:[.,]\d{1,2}(?!\d))?", text or "")
    if not m:
        return None
    s = m.group().replace(" ", "")
    dec = re.search(r"[.,](\d{1,2})$", s)
    if dec:
        s = re.sub(r"[.,]", "", s[:dec.start()]) + "." + dec.group(1)
    else:
        s = re.sub(r"[.,]", "", s)
    try:
        return float(s)
    except ValueError:
        return None


def local_shops():
    """Đọc danh sách shop chạy local. Sửa file local_shops.json để thêm/bớt shop."""
    if LOCAL_FILE.exists():
        d = json.loads(LOCAL_FILE.read_text(encoding="utf-8-sig"))
        return [x.strip() for x in d.get("local", []) if x.strip()]
    return list(DEFAULT_LOCAL)


NOT_LAPTOP = re.compile(r"_dm\d|ram-laptop|ram-cho-laptop|ram-desktop|ram-ddr\d|o-cung-|/(new-100-)?(ram|ssd|o-cung|gia-do|de-tan-nhiet|sac|pin|adapter|balo|tui|chuot|ban-phim|tai-nghe|loa|webcam|hub|dock|cap|man-hinh|mieng-dan|lot-chuot|bo-nho|phu-kien|usb|the-nho|bao-da|op)[-./]")


def in_group(agency, shops):
    """shops: None/'all' = tất cả, 'local' = shop trong local_shops.json, 'online' = các shop còn lại."""
    if not shops or shops == "all":
        return True
    is_local = agency.strip().lower() in {x.lower() for x in local_shops()}
    return is_local if shops == "local" else not is_local


def load_items(agency=None, match=None, limit=None, shops=None):
    items = []
    for f in sorted(DATA_DIR.glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8-sig"))
        name = d.get("agency", f.stem)
        if agency and agency.lower() not in name.lower():
            continue
        if not in_group(name, shops):
            continue
        rows = d.get("urls", [])
        if match:
            rows = [r for r in rows if match.lower() in r["model"].lower()]
        if limit:
            rows = rows[:limit]
        for r in rows:
            if NOT_LAPTOP.search(r["url"].lower()):   # bỏ RAM/SSD/phụ kiện, trang danh mục An Phát (_dm)
                continue
            sels = list(dict.fromkeys(r.get("selector") or []))   # bỏ selector trùng
            items.append({"agency": name, "model": r["model"], "url": r["url"], "selectors": sels})
    return items


NO_PRICE_MARKERS = ["ngưng kinh doanh", "ngừng kinh doanh", "hết hàng", "tạm hết", "liên hệ để biết giá", "giá liên hệ"]


# Selector chung, thử sau selector riêng của từng link (vd. Hacom: p.price-sale span[itemprop=price])
GENERIC_SELECTORS = [
    'p.price-sale [itemprop="price"]',
    '.price-sale',
    '[itemprop="price"]',
]


# Dòng có nhãn này là số tiền tiết kiệm/quà tặng/trả góp, không phải giá bán (vd. An Phat)
SAVING_LABEL = re.compile(r"tiết kiệm|tiet kiem|trả góp|tra gop|quà tặng|qua tang|trị giá|tri gia|giảm thêm|được giảm|góp", re.I)


def is_saving_label(el):
    row = el.find_parent("tr") or el.parent
    txt = row.get_text(" ", strip=True) if row else ""
    return len(txt) < 120 and bool(SAVING_LABEL.search(txt))


def price_from_selectors(soup, selectors):
    """Trả (giá, trạng_thái). trạng_thái: None | 'lien_he' | 'matched' (có ô giá nhưng không đọc được)."""
    state = None
    for i, sel in enumerate(list(selectors) + GENERIC_SELECTORS):
        try:
            el = soup.select_one(sel)
        except Exception:
            continue
        if el:
            txt = el.get_text(" ", strip=True)
            if "liên hệ" in txt.lower():
                return None, "lien_he"
            if is_saving_label(el):
                continue
            p = parse_price(txt)
            if p and MIN_PRICE <= p <= MAX_PRICE:
                return p, None
            if i < len(selectors):
                state = "matched"
    if state is None:
        # Selector không khớp (vd. An Phát khi "Giá khuyến mại: Liên hệ" thì bảng giá đổi cấu trúc):
        # lùi dần lên khung chứa giá, thấy "liên hệ" thì không lấy giá khác trên trang.
        for sel in selectors:
            parts = sel.split(" > ")
            for k in range(len(parts) - 1, 1, -1):
                try:
                    box = soup.select_one(" > ".join(parts[:k]))
                except Exception:
                    box = None
                if box is None:
                    continue
                txt = box.get_text(" ", strip=True).lower()
                if len(txt) <= 600 and "liên hệ" in txt:
                    return None, "lien_he"
                break
    return None, state


BAD_CLASS = re.compile(r"old|origin|gach|strike|through|del|before|compare|regular|tra-?gop|installment|month", re.I)


def price_from_classes(soup):
    """Dự phòng cuối: phần tử có class/id chứa 'price' (bỏ giá gốc gạch ngang, trả góp)."""
    for el in soup.select('[class*="price" i], [id*="price" i]'):
        if el.find_parent(["del", "s", "strike"]) or el.name in ("del", "s", "strike"):
            continue
        tag = " ".join(el.get("class", [])) + " " + (el.get("id") or "")
        if BAD_CLASS.search(tag):
            continue
        txt = el.get_text(" ", strip=True)
        if len(txt) > 40 or not re.search(r"\d{1,3}([.,]\d{3}){2}", txt):
            continue
        p = parse_price(txt)
        if p and MIN_PRICE <= p <= MAX_PRICE:
            return p
    return None


def price_from_structured(soup, html):
    """Dự phòng: tìm giá trong JSON-LD, thẻ meta, hoặc dữ liệu Next.js của trang."""
    def walk(o):
        if isinstance(o, dict):
            for k in ("price", "lowPrice"):
                if k in o and not isinstance(o[k], (dict, list)):
                    p = parse_price(str(o[k]))
                    if p and MIN_PRICE <= p <= MAX_PRICE:
                        return p
            for v in o.values():
                r = walk(v)
                if r:
                    return r
        elif isinstance(o, list):
            for v in o:
                r = walk(v)
                if r:
                    return r
        return None

    for tag in soup.find_all("script", {"type": "application/ld+json"}):
        try:
            r = walk(json.loads(tag.string or ""))
        except Exception:
            continue
        if r:
            return r
    for m in soup.find_all("meta"):
        key = m.get("property") or m.get("itemprop") or m.get("name") or ""
        if key in ("product:price:amount", "og:price:amount", "price") and m.get("content"):
            p = parse_price(m["content"])
            if p and MIN_PRICE <= p <= MAX_PRICE:
                return p
    tag = soup.find("script", {"id": "__NEXT_DATA__"})
    if tag and tag.string:
        try:
            return walk(json.loads(tag.string))
        except Exception:
            pass
    return None


def explain_no_price(html):
    low = html.lower()
    for mk in NO_PRICE_MARKERS:
        if mk in low:
            return f"không có giá trên trang ({mk})"
    return None


# Sản phẩm ngừng kinh doanh / hết hàng: web vẫn để giá cũ nhưng không bán -> không tính là có giá
STOP_TEXT = re.compile(r"ng[ừư]ng kinh doanh|ng[ừư]ng s[ảa]n xu[ấa]t|kh[ôo]ng c[òo]n kinh doanh|ng[ừư]ng b[áa]n", re.I)
OOS_TEXT = re.compile(r"h[ếe]t h[àa]ng|t[ạa]m h[ếe]t|kh[ôo]ng c[òo]n h[àa]ng", re.I)


def stock_status(soup, selectors):
    """Trả 'ngừng kinh doanh' / 'hết hàng' / None, chỉ xét vùng sản phẩm chính."""
    # 1) Dữ liệu cấu trúc schema.org
    for tag in soup.find_all("script", {"type": "application/ld+json"}):
        t = (tag.string or "")
        if re.search(r'"@type"\s*:\s*"Product"', t):
            if re.search(r"schema\.org/Discontinued", t, re.I):
                return "ngừng kinh doanh"
            if re.search(r"schema\.org/(OutOfStock|SoldOut)", t, re.I):
                return "hết hàng"
    for m in soup.select('[itemprop="availability"]'):
        v = (m.get("href") or m.get("content") or "")
        if "Discontinued" in v:
            return "ngừng kinh doanh"
        if "OutOfStock" in v or "SoldOut" in v:
            return "hết hàng"
    # 2) Chữ quanh ô giá / tên sản phẩm (không quét cả trang để tránh dính sản phẩm liên quan, bộ lọc)
    anchors = []
    for sel in list(selectors) + GENERIC_SELECTORS + ["h1"]:
        try:
            el = soup.select_one(sel)
        except Exception:
            el = None
        if el:
            anchors.append(el)
    for el in anchors:
        box = el
        for _ in range(5):
            if box.parent is None or len(box.parent.get_text(" ", strip=True)) > 1500:
                break
            box = box.parent
        txt = box.get_text(" ", strip=True)
        if STOP_TEXT.search(txt):
            return "ngừng kinh doanh"
        if OOS_TEXT.search(txt):
            return "hết hàng"
    # 3) Thông báo rõ ràng trên trang (bỏ script/style)
    for b in soup.select(".out-of-stock, .outofstock, .product-stop, .stop-business, .ngung-kinh-doanh"):
        if STOP_TEXT.search(b.get_text(" ", strip=True)):
            return "ngừng kinh doanh"
    return None


def extract_price(html, selectors):
    """Trả (giá, ghi chú)."""
    soup = BeautifulSoup(html, "html.parser")
    st = stock_status(soup, selectors)
    if st:
        return None, f"không có giá trên trang ({st})"
    p, state = price_from_selectors(soup, selectors)
    if p:
        return p, None
    if state == "lien_he":
        return None, "không có giá trên trang (giá liên hệ)"
    if state == "matched":
        # Ô giá có nhưng trống -> không đoán bằng giá khác trên trang (sản phẩm liên quan...)
        return None, explain_no_price(html) or "không có giá trên trang (ô giá trống)"
    p = price_from_structured(soup, html)
    if p:
        return p, None
    p = price_from_classes(soup)
    if p:
        return p, None
    why = explain_no_price(html)
    if why:
        return None, why
    return None, "không tìm thấy giá (trang cần trình duyệt hoặc đã đổi giao diện)"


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
            enc = r.encoding if r.encoding and r.encoding.lower() != "iso-8859-1" else "utf-8"
            return extract_price(r.content.decode(enc, errors="replace"), it["selectors"])
        except requests.RequestException as e:
            last = type(e).__name__
            time.sleep(1 + attempt)
    return None, last


CF_MARKERS = ("just a moment", "chờ một chút", "xác minh bảo mật", "challenge-platform", "cf-turnstile")
# lưu cookie, chỉ cần xác minh Cloudflare một lần. Trên self-hosted runner đặt BROWSER_PROFILE ra ngoài repo
PROFILE_DIR = Path(os.environ.get("BROWSER_PROFILE") or BASE / ".browser_profile")


def is_challenge(page):
    try:
        t = (page.title() or "").lower()
        return any(m in t for m in CF_MARKERS) or "challenges.cloudflare.com" in page.content()
    except Exception:
        return False


def retry_with_browser(failed, show=False):
    """Thử lại các link lỗi bằng Chromium thật (cho trang tải giá bằng JavaScript).

    Dùng hồ sơ trình duyệt riêng (.browser_profile) để giữ cookie. Shop có Cloudflare (Hacom):
    chạy với --show-browser, tự tick "Xác minh bạn là con người" một lần, các lần sau không phải tick nữa.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Chưa cài playwright: pip install playwright && playwright install chromium")
        return {}
    results = {}
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            str(PROFILE_DIR), headless=not show, locale="vi-VN",
            viewport={"width": 1366, "height": 900},
            args=["--disable-blink-features=AutomationControlled"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        for n, it in enumerate(failed, 1):
            try:
                page.goto(it["url"], wait_until="domcontentloaded", timeout=30000)
                if is_challenge(page):
                    if show:
                        print("  Trang yêu cầu xác minh: hãy tick 'Xác minh bạn là con người' trong cửa sổ (chờ tối đa 90 giây)...")
                        for _ in range(90):
                            page.wait_for_timeout(1000)
                            if not is_challenge(page):
                                break
                    else:
                        page.wait_for_timeout(6000)   # đôi khi Cloudflare tự qua
                    if is_challenge(page):
                        results[it["url"]] = (None, "bị Cloudflare chặn (chạy lại với --show-browser và tick xác minh)")
                        continue
                try:
                    page.wait_for_selector(", ".join(list(it["selectors"][:3]) + GENERIC_SELECTORS), timeout=15000)
                except Exception:
                    page.wait_for_timeout(2500)
                results[it["url"]] = extract_price(page.content(), it["selectors"])
            except Exception as e:
                results[it["url"]] = (None, f"trình duyệt lỗi: {type(e).__name__}")
            if n % 25 == 0:
                print(f"  ...trình duyệt {n}/{len(failed)}")
        ctx.close()
    return results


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
        if r.status_code != 200:
            # in lý do Telegram trả về (vd: chat not found, Unauthorized), không in token
            print(f"Gửi Telegram thất bại: HTTP {r.status_code} - {r.text[:300]}")
            return False
        print("Đã gửi Telegram.")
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
    items = load_items(a.agency, a.match, a.limit, a.shops)
    if not items:
        sys.exit("Không có link nào. Hãy bỏ các file JSON vào thư mục data/.")
    store = load_store()
    print(f"Kiểm tra {len(items)} link với {a.workers} luồng (mode: {RUN_MODE})...")
    now = datetime.now(timezone(timedelta(hours=7))).isoformat(timespec="seconds")  # GMT+7

    def work(it):
        with requests.Session() as s:
            res = fetch_one(it, s)
        time.sleep(a.delay)
        return it, res

    results = []
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for n, r in enumerate(ex.map(work, items), 1):
            results.append(r)
            if n % 200 == 0:
                print(f"  ...{n}/{len(items)}")

    if a.browser:
        # thử lại cả link "không có giá": nhiều trang (Phong Vu...) chỉ hiện giá sau khi chạy JavaScript
        failed = [it for it, (p, e) in results if p is None and not (e or "").startswith("HTTP 404")]
        if failed:
            print(f"Thử lại {len(failed)} link bằng trình duyệt...")
            redo = retry_with_browser(failed, a.show_browser)
            results = [(it, redo.get(it["url"], res) if res[0] is None else res) for it, res in results]

    drops, errors, nopr, ok = [], {}, {}, 0
    for it, (price, err) in results:
        rec = store.setdefault(it["url"], {"agency": it["agency"], "model": it["model"], "history": []})
        rec["mode"] = RUN_MODE
        if price is None:
            rec["last_error"] = err
            bucket = nopr if (err or "").startswith("không có giá trên trang") else errors
            bucket.setdefault(it["agency"], []).append(err)
            continue
        ok += 1
        rec.pop("last_error", None)
        prev = rec["history"][-1]["price"] if rec["history"] else None
        if prev and price < prev and (prev - price) / prev * 100 >= a.min_drop:
            pct = (prev - price) / prev * 100
            drops.append((pct, f"- [{it['agency']}] {it['model']}: {prev:,.0f} -> {price:,.0f} (-{pct:.1f}%)\n  {it['url']}"))
        rec["history"].append({"time": now, "price": price, "mode": RUN_MODE})
        rec["history"] = rec["history"][-MAX_HISTORY:]
        rec["price"] = price

    STORE.write_text(json.dumps(store, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.run_out:
        # kết quả lần chạy này (để merge_report.py gộp Online + Local)
        run = [{"agency": it["agency"], "model": it["model"], "url": it["url"], "price": price,
                "error": err, "mode": RUN_MODE, "time": now} for it, (price, err) in results]
        Path(a.run_out).write_text(json.dumps(run, ensure_ascii=False), encoding="utf-8")
        print("Đã ghi", a.run_out)
    write_csv(store)
    print(f"Lấy được giá: {ok}/{len(items)}. Giá giảm: {len(drops)}.")
    for ag, errs in sorted(nopr.items()):
        print(f"  {ag}: {len(errs)} link không có giá (ngừng bán / liên hệ / hết hàng), không phải lỗi")
    for ag, errs in sorted(errors.items()):
        print(f"  LỖI {ag}: {len(errs)} link (ví dụ: {errs[0]})")
    if errors and not a.browser:
        print("  Gợi ý: chạy lại với --browser để thử các link lỗi bằng trình duyệt thật.")
    if drops and not a.no_telegram:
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
    c.add_argument("--shops", choices=["all", "local", "online"], default="all",
                   help="local = shop trong local_shops.json, online = các shop còn lại")
    c.add_argument("--workers", type=int, default=6); c.add_argument("--delay", type=float, default=0.2)
    c.add_argument("--browser", action="store_true", help="thử lại link lỗi bằng trình duyệt thật")
    c.add_argument("--show-browser", action="store_true", help="hiện cửa sổ trình duyệt (cho shop chặn chạy ẩn, vd. Hacom)")
    c.add_argument("--min-drop", type=float, default=1.0, help="chỉ báo khi giảm từ số %% này")
    c.add_argument("--run-out", help="ghi kết quả lần chạy ra file JSON (dùng cho merge_report.py)")
    c.add_argument("--no-telegram", action="store_true", help="không gửi Telegram từ bước này")
    c.set_defaults(f=cmd_check)
    s.add_parser("report").set_defaults(f=cmd_report)
    a = p.parse_args(); a.f(a)


if __name__ == "__main__":
    main()
