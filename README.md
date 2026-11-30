# Price Checker

Bộ công cụ Python theo dõi giá laptop (và sản phẩm khác) trên các shop ở Việt Nam, báo về Telegram khi giá giảm.

## Các file

| File | Dùng để |
|---|---|
| `check_all.py` | Kiểm giá hàng loạt từ `data/*.json`, lưu lịch sử, báo giảm giá qua Telegram |
| `discover.py` | Tự tìm link sản phẩm mới của từng shop và thêm vào `data/*.json` |
| `price_checker.py` | Theo dõi từng sản phẩm lẻ theo mức giá mong muốn |
| `data/` | Mỗi shop một file JSON: `{"agency": ..., "urls": [{"model", "url", "selector"}]}` |
| `sources.json` | (tuỳ chọn) trang danh mục/sitemap riêng cho `discover.py` |

## Cài đặt

```
pip install -r requirements.txt
```

Tùy chọn: `pip install playwright` rồi `playwright install chromium` nếu muốn dùng `--browser` cho các trang hiện giá bằng JavaScript.

## Telegram

1. Chat với @BotFather, gõ `/newbot` để lấy token.
2. Nhắn bot một tin bất kỳ, mở `https://api.telegram.org/bot<TOKEN>/getUpdates` để lấy `chat.id`.
3. Đặt biến môi trường (KHÔNG ghi token vào code, chat hay GitHub):

Windows PowerShell:
```
$env:TELEGRAM_BOT_TOKEN = "token-cua-ban"
$env:TELEGRAM_CHAT_ID = "chat-id-cua-ban"
```

Linux / macOS:
```
export TELEGRAM_BOT_TOKEN="token-cua-ban"
export TELEGRAM_CHAT_ID="chat-id-cua-ban"
```

Thử: `python price_checker.py test-telegram`

Nếu lỡ lộ token, vào @BotFather gõ `/revoke` để đổi token mới.

## Kiểm giá hàng loạt (`check_all.py`)

Bỏ các file JSON của shop vào thư mục `data/`, rồi:

```
python check_all.py check --agency Xgear --limit 10   # chạy thử
python check_all.py check                              # chạy tất cả
python check_all.py check --browser                    # thử lại link lỗi bằng trình duyệt
python check_all.py check --min-drop 3                 # chỉ báo khi giảm từ 3% trở lên
python check_all.py report                             # shop rẻ nhất cho từng mã máy
```

Options khác: `--match`, `--workers`, `--delay`.

Kết quả lưu trong `prices.json` (lịch sử) và `prices.csv`. Cuối mỗi lần chạy có bảng tổng kết từng shop; link ngưng kinh doanh, "Liên hệ" hay hết hàng được đếm riêng, không tính là lỗi.

## Tự tìm link sản phẩm mới (`discover.py`)

Tìm link mới từ sitemap của shop (và các trang danh mục trong `sources.json`), bỏ link đã có, kiểm tra đọc được giá rồi mới thêm vào `data/<shop>.json` (có sao lưu `.json.bak`).

```
python discover.py --agency Xgear --dry-run   # xem thử, chưa ghi
python discover.py                             # chạy hết và ghi file
python discover.py --max-new 50 --keyword laptop,macbook
```

`sources.json` ví dụ (có `{page}` thì đọc trang 1 đến `--pages`):

```
{"Xgear": ["https://xgear.net/collections/laptop?page={page}"]}
```

## Theo dõi sản phẩm lẻ (`price_checker.py`)

```
python price_checker.py add "https://example.com/san-pham" 500000
python price_checker.py add "https://example.com/sp" 99 --selector ".product-price"
python price_checker.py check
python price_checker.py list
python price_checker.py remove 1
```

Dữ liệu lưu trong `products.json` (kèm lịch sử giá). Mỗi mức giá chỉ báo Telegram một lần.

## Lưu ý

- Tool chỉ đọc giá hiển thị công khai; hãy tôn trọng điều khoản của từng shop và đừng đặt `--workers` quá cao.
- Giá một số shop (ví dụ Mobile World) có thể khác theo khu vực.
