# Price Checker

Công cụ dòng lệnh bằng Python để theo dõi giá sản phẩm trên web và báo khi giá đạt mức mong muốn.

## Cài đặt

```
pip install -r requirements.txt
```

## Sử dụng

```
python price_checker.py add "https://example.com/san-pham" 500000
python price_checker.py add "https://example.com/sp" 99 --selector ".product-price"
python price_checker.py check
python price_checker.py list
python price_checker.py remove 1
```

Dữ liệu lưu trong `products.json` (kèm lịch sử giá).
