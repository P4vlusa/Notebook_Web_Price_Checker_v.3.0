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
MIN_PRICE = 2_000_000   # giá laptop dưới mức này coi là đọc nhầm (quà tặng, phụ kiện, trả góp...)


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
        d = json.loads(f.read_text(encoding="utf-8-sig"))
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


NO_PRICE_MARKERS = ["ngưng kinh doanh", "ngừng kinh doanh", "hết hàng", "tạm hết", "liên hệ để biết giá", "giá liên hệ"]


# Selector chung, thử sau selector riêng của từng link (vd. Hacom: p.price-sale span[itemprop=price])
GENERIC_SELECTORS = [
    'p.price-sale [itemprop="price"]',
    '.price-sale',
    '[itemprop="price"]',
]


def price_from_selectors(soup, selectors):
    for sel in list(selectors) + GENERIC_SELECTORS:
        try:
            el = soup.select_one(sel)
        except Exception:
            continue
        if el:
            p = parse_price(el.get_text(" ", strip=True))
            if p and p >= MIN_PRICE:
                return p
    return None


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
        if p and p >= MIN_PRICE:
            return p
    return None


def price_from_structured(soup, html):
    """Dự phòng: tìm giá trong JSON-LD, thẻ meta, hoặc dữ liệu Next.js của trang."""
    def walk(o):
        if isinstance(o, dict):
            for k in ("price", "lowPrice"):
                if k in o and not isinstance(o[k], (dict, list)):
                    p = parse_price(str(o[k]))
                    if p and p >= MIN_PRICE:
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
            if p and p >= MIN_PRICE:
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


def extract_price(html, selectors):
    """Trả (giá, ghi chú)."""
    soup = BeautifulSoup(html, "html.parser")
    p = price_from_selectors(soup, selectors)
    if p:
        return p, None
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
PROFILE_DIR = BASE / ".browser_profile"   # lưu cookie, chỉ cần xác minh Cloudflare một lần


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


