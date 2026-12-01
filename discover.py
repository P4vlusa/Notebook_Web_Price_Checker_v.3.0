#!/usr/bin/env python3
"""Tự tìm link sản phẩm MỚI của từng shop và thêm vào data/<shop>.json.

Cách làm:
  1. Với mỗi shop, lấy danh sách link từ sitemap (robots.txt, /sitemap.xml...)
     và từ các trang danh mục khai báo trong sources.json (nếu có).
  2. Lọc ra link giống link sản phẩm đang có (cùng dạng đường dẫn, .html, từ khoá).
  3. Bỏ link đã có trong file JSON.
  4. Mở thử từng link mới, lấy tên sản phẩm, kiểm tra đọc được giá bằng selector
     mà shop đang dùng. Đọc được giá mới thêm vào.

Chạy:
  python discover.py                      # tất cả shop
  python discover.py --agency Xgear       # 1 shop
  python discover.py --dry-run            # chỉ xem, không ghi file
  python discover.py --max-new 50         # tối đa 50 link mới / shop
  python discover.py --keyword laptop,macbook
  python discover.py --no-verify          # thêm luôn, không kiểm tra giá

sources.json (tuỳ chọn) - thêm trang danh mục/sitemap riêng cho shop:
  {"Xgear": ["https://xgear.net/collections/laptop?page={page}"]}
  Có {page} thì tool đọc trang 1..--pages; không có thì đọc đúng 1 trang.
"""
import argparse, gzip, json, re, shutil, sys, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

import check_all as C

SOURCES = C.BASE / "sources.json"
DEFAULT_KW = ["laptop", "macbook"]
EXCL = ["dich-vu", "ve-sinh", "cai-dat", "lap-rap", "sua-chua", "nang-cap", "phan-mem", "balo", "tui-", "chuot", "ban-phim", "tai-nghe", "de-tan-nhiet", "phu-kien"]


LOG = []


def get(session, url, timeout=25):
    try:
        r = session.get(url, headers=C.HEADERS, timeout=timeout)
        if r.status_code != 200:
            LOG.append(f"HTTP {r.status_code}: {url}")
            return None
        data = r.content
        if url.endswith(".gz") or data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        enc = r.encoding if r.encoding and r.encoding.lower() != "iso-8859-1" else "utf-8"
        return data.decode(enc, errors="replace")
    except Exception as e:
        LOG.append(f"{type(e).__name__}: {url}")
        return None


def clean(url):
    p = urlparse(url.strip())
    return f"{p.scheme}://{p.netloc.lower()}{p.path.rstrip('/')}"


def learn_shape(urls, kw_arg):
    """Học dạng link sản phẩm từ các link đang có."""
    paths = [urlparse(u).path for u in urls]
    n = max(len(paths), 1)
    first = Counter(p.strip("/").split("/")[0] for p in paths if p.strip("/"))
    prefix = None
    if first:
        seg, cnt = first.most_common(1)[0]
        # chỉ coi là tiền tố khi đó là từ chung (vd 'products'), không phải slug riêng
        if cnt / n >= 0.6 and len(paths) > 1 and "/" in paths[0].strip("/"):
            prefix = seg
    ext = ".html" if sum(p.endswith(".html") for p in paths) / n >= 0.6 else None
    if kw_arg:
        kws = [k.strip().lower() for k in kw_arg.split(",") if k.strip()]
    else:
        has = sum(any(k in p.lower() for k in DEFAULT_KW) for p in paths) / n
        kws = DEFAULT_KW if has >= 0.5 else []
    return prefix, ext, kws


def looks_like_product(url, domain, prefix, ext, kws):
    p = urlparse(url)
    if p.netloc.lower().removeprefix("www.") != domain:
        return False
    path = p.path
    if prefix and not path.strip("/").startswith(prefix + "/"):
        return False
    if ext and not path.endswith(ext):
        return False
    low = path.lower()
    if any(x in low for x in EXCL):
        return False
    if re.search(r"_dm\d|ram-laptop|ram-cho-laptop|ram-desktop|ram-ddr\d|o-cung-|/(new-100-)?(ram|ssd|o-cung|gia-do|de-tan-nhiet|sac|pin|adapter|balo|tui|chuot|ban-phim|tai-nghe|loa|webcam|hub|dock|cap|man-hinh|mieng-dan|lot-chuot|bo-nho|phu-kien|usb|the-nho|bao-da|op)[-./]", low):
        return False   # RAM/SSD/phụ kiện, trang danh mục An Phát
    if kws and not any(k in low for k in kws):
        return False
    if re.search(r"/(collections?|category|danh-muc|tag|blog|tin-tuc|page)/?($|/)", low) and not ext:
        return False
    return len(path.strip("/")) > 8


def sitemap_urls(session, start, depth=0, seen=None, cap=200000):
    seen = seen if seen is not None else set()
    if start in seen or depth > 3:
        return []
    seen.add(start)
    text = get(session, start)
    if not text:
        return []
    locs = re.findall(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)", text)
    out = []
    for loc in locs:
        if re.search(r"\.xml(\.gz)?(\?|$)", loc) or "sitemap" in loc.lower() and "<sitemapindex" in text:
            out += sitemap_urls(session, loc, depth + 1, seen, cap)
        else:
            out.append(loc)
        if len(out) > cap:
            break
    return out


def site_sitemaps(session, base):
    found = []
    robots = get(session, base + "/robots.txt") or ""
    found += re.findall(r"(?im)^sitemap:\s*(\S+)", robots)
    for guess in ("/sitemap.xml", "/sitemap_index.xml", "/sitemap_products_1.xml"):
        if base + guess not in found:
            found.append(base + guess)
    return found


def listing_links(session, url_tpl, pages, base):
    out = []
    plist = range(1, pages + 1) if "{page}" in url_tpl else [None]
    for pg in plist:
        u = url_tpl.format(page=pg) if pg else url_tpl
        html = get(session, u)
        if not html:
            break
        found = [urljoin(u, a["href"]) for a in BeautifulSoup(html, "html.parser").find_all("a", href=True)]
        LOG.append(f"trang danh mục {u}: {len(found)} link <a>")
        if not found:
            break
        out += found
        time.sleep(0.3)
    return out


def page_title(html):
    soup = BeautifulSoup(html, "html.parser")
    t = soup.find("meta", property="og:title")
    title = t["content"].strip() if t and t.get("content") else ""
    if not title:
        h = soup.find("h1")
        title = h.get_text(" ", strip=True) if h else (soup.title.get_text(strip=True) if soup.title else "")
    title = re.sub(r"\s*[\|\-–]\s*[^|\-–]*$", "", title) if len(title) > 60 else title
    return re.sub(r"\s+", " ", title).strip()


def check_new(session, url, selectors, verify):
    html = get(session, url)
    if not html:
        return None, "không mở được trang"
    title = page_title(html)
    if not title:
        return None, "không lấy được tên"
    if verify:
        price, why = C.extract_price(html, selectors)
        if not price:
            return None, why or "không đọc được giá"
    return title, None


def discover_agency(path, extra_sources, a, session):
    d = json.loads(path.read_text(encoding="utf-8-sig"))
    agency, items = d["agency"], d["urls"]
    if not items:
        return agency, 0, ["file rỗng"]
    existing = {clean(i["url"]) for i in items}
    base_p = urlparse(items[0]["url"])
    base = f"{base_p.scheme}://{base_p.netloc}"
    domain = base_p.netloc.lower().removeprefix("www.")
    prefix, ext, kws = learn_shape([i["url"] for i in items], a.keyword)
    sel = Counter(json.dumps(i["selector"]) for i in items).most_common(1)[0][0]
    selectors = json.loads(sel)

    LOG.clear()
    if not extra_sources:
        LOG.append("CHƯA có mục cho shop này trong sources.json (file phải nằm cạnh check_all.py: %s)" % SOURCES)
    cands = []
    for sm in site_sitemaps(session, base):
        cands += sitemap_urls(session, sm)
    for src in extra_sources:
        if re.search(r"\.xml(\.gz)?$", src):
            cands += sitemap_urls(session, src)
        else:
            cands += listing_links(session, src, a.pages, base)
    new, seen = [], set()
    for u in cands:
        c = clean(u)
        if c in existing or c in seen or not looks_like_product(c, domain, prefix, ext, kws):
            continue
        seen.add(c)
        new.append(c)
    notes = list(LOG[:8])
    notes += [f"{len(cands)} link tìm thấy, {len(new)} link mới trông như sản phẩm"]
    new = new[: a.max_new]

    added = []
    def work(u):
        time.sleep(a.delay)
        return u, check_new(session, u, selectors, not a.no_verify)
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for u, (title, why) in ex.map(work, new):
            if title:
                added.append({"model": title, "url": u, "selector": selectors})
            else:
                notes.append(f"bỏ qua {u}: {why}")
    if added and not a.dry_run:
        bak = C.BASE / ".backup"          # bản sao lưu, để ngoài data/ cho khỏi bị đẩy lên GitHub
        bak.mkdir(exist_ok=True)
        shutil.copy(path, bak / (path.name + ".bak"))
        d["urls"] = items + added
        path.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    return agency, added, notes


def main():
    ap = argparse.ArgumentParser(description="Tự tìm link sản phẩm mới và thêm vào data/*.json")
    ap.add_argument("--agency")
    ap.add_argument("--shops", choices=["all", "local", "online"], default="all",
                    help="local = shop trong local_shops.json, online = các shop còn lại")
    ap.add_argument("--keyword", help="từ khoá bắt buộc trong link, vd laptop,macbook")
    ap.add_argument("--max-new", type=int, default=200)
    ap.add_argument("--pages", type=int, default=5)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--delay", type=float, default=0.5)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--no-telegram", action="store_true")
    ap.add_argument("--exclude", help="từ khoá LOẠI BỎ trong link (mặc định bỏ dịch vụ, phụ kiện), vd: dich-vu,balo")
    a = ap.parse_args()

    extra = json.loads(SOURCES.read_text(encoding="utf-8-sig")) if SOURCES.exists() else {}
    if a.exclude is not None:
        EXCL[:] = [x.strip().lower() for x in a.exclude.split(",") if x.strip()]
    session = requests.Session()
    files = sorted(C.DATA_DIR.glob("*.json"))
    if a.agency:
        files = [f for f in files if a.agency.lower() in f.stem.lower()]
    files = [f for f in files if C.in_group(json.loads(f.read_text(encoding="utf-8-sig")).get("agency", f.stem), a.shops)]
    if not files:
        sys.exit("Không có file trong data/")

    report, total = [], 0
    for f in files:
        agency, added, notes = discover_agency(f, extra.get(json.loads(f.read_text(encoding="utf-8-sig"))["agency"], []), a, session)
        n = len(added) if isinstance(added, list) else 0
        total += n
        print(f"[{agency}] +{n} link mới" + (" (chạy thử, chưa ghi)" if a.dry_run and n else ""))
        for note in notes[:10]:
            print("    ", note)
        for it in (added if isinstance(added, list) else [])[:10]:
            print("     +", it["model"], "-", it["url"])
        if n:
            report.append(f"{agency}: +{n}")
    print(f"\nTỔNG: {total} link mới")
    if total and not a.dry_run and not a.no_telegram:
        try:
            C.send_telegram("🆕 Đã thêm " + str(total) + " link sản phẩm mới:\n" + "\n".join(report))
        except Exception as e:
            print("Không gửi được Telegram:", e)


if __name__ == "__main__":
    main()
