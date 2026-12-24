# Bộ kiểm trang cho `dashboard_web/`

Kiểm bảy trang web mới bằng trình duyệt thật, trên dữ liệu tự tạo. Số đúng được tính lại bằng Python từ dữ liệu gốc, không dùng mã của trang.

## Chạy

Từ gốc repo:

```
python -B tests/web/chay.py
```

Lệnh này chạy `kiem.py` rồi `kiem_ba_trang.py` và thoát với mã 1 nếu có ca sai. Mất vài phút. Mỗi tệp mở tối đa ba trình duyệt cùng lúc; máy còn ít bộ nhớ thì chạy từng nhóm:

```
python -B tests/web/kiem.py so
python -B tests/web/kiem.py dieuhuong
python -B tests/web/kiem.py tinhtrang
python -B tests/web/kiem.py tieudiem
python -B tests/web/kiem_ba_trang.py
```

Chạy lại bộ này mỗi khi sửa bất cứ tệp nào trong `dashboard_web/`.

## Cần có

- Python 3.11 trở lên.
- Các gói trong `requirements.txt`: `pip install -r tests/web/requirements.txt`.
- Trình duyệt Microsoft Edge đã cài trên máy. Bộ kiểm gọi Edge qua Playwright (`channel="msedge"`), không tải trình duyệt riêng.
- Không cần Node để chạy. Node chỉ cần khi sinh lại dữ liệu giả, xem dưới.

## Các tệp

| Tệp | Việc |
|---|---|
| `chay.py` | Chạy cả bộ |
| `kiem.py` | Tổng quan, Tàu, Năng suất QC, Ngưng làm hàng: số liệu, điều hướng, tình trạng máy chủ, tiêu điểm bàn phím trên điện thoại |
| `kiem_ba_trang.py` | Hàng hóa, Kế hoạch cầu bến, Hệ thống |
| `may_chu.py` | Máy chủ thử. Phục vụ các trang trong repo và trả dữ liệu giả ở `/api/data`. Chỉ nghe trên `127.0.0.1` |
| `do_nen_toi.py` | Công cụ thăm dò, không thuộc bộ kiểm: đo màu mục đang chọn, dòng đang rê, viền tiêu điểm và chữ số ở nền sáng và nền tối. Đọc phần giới hạn ở đầu tệp trước khi dùng số của nó |
| `du_lieu/` | Dữ liệu giả |

Mở trang bằng tay với dữ liệu giả:

```
python -B tests/web/may_chu.py 8099 kho mo
```

## Dữ liệu

Tất cả là dữ liệu tự tạo. Không có tên tàu, hãng tàu hay số liệu thật.

| Tệp | Nội dung |
|---|---|
| `du_lieu/mau.json` | Bốn chuyến mẫu, tên `TÀU MẪU 1` đến `TÀU MẪU 4` |
| `du_lieu/lon.json.gz` | 397 chuyến giả, tên tàu `DEMO …`, hãng `LNA` đến `LND` |
| `du_lieu/kho.json.gz` | Như trên, thêm các ca khó: thiếu giờ, trùng báo cáo, ngày lệch |
| `du_lieu/du-lieu.js` | Mã sinh ra hai tệp `.gz`. Mốc thời gian cố định, nên sinh lại luôn ra cùng dữ liệu |
| `du_lieu/sinh_lai.py` | Sinh lại hai tệp `.gz` từ `du-lieu.js`. Cần Node. Chỉ chạy khi sửa `du-lieu.js` |

Mã cẩu `GC01` đến `GW05` và tên cảng trên trang là của chính các trang trong repo.

## Giới hạn

- Bộ kiểm chạy trên máy chủ thử với dữ liệu giả. Nó không kiểm máy chủ thật của ứng dụng (`dashboard_api.py`) và không kiểm EXE.
- Chỉ chạy với Edge trên Windows. Chưa thử trình duyệt hay hệ điều hành khác.
- Chưa nằm trong kiểm tra tự động của GitHub. Chạy tay.
- Một số ca phụ thuộc múi giờ `Asia/Ho_Chi_Minh` mà bộ kiểm tự đặt cho trình duyệt.
