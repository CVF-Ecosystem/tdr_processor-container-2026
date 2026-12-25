# TDR Processor: báo cáo khai thác tàu

Ứng dụng đọc các tệp Excel TDR và tự tính năng suất tàu, năng suất từng QC, giờ nằm cầu và giờ ngưng làm hàng. Dành cho nhân viên và người quản lý khai thác cảng.

**[Bắt đầu ở đây](#bắt-đầu)**

![Trang Tổng quan trên dữ liệu mẫu: lần nhập gần nhất, số chuyến tàu, sản lượng, năng suất trung bình, giờ nằm cầu, giờ ngưng làm hàng và danh sách tàu cập cầu gần đây](docs/images/tong-quan-du-lieu-mau.png)

*Giao diện web mới, chạy trên dữ liệu mẫu tự tạo (tàu DEMO), không phải số thật. Nút trong ứng dụng hiện vẫn mở giao diện cũ: xem [cách mở giao diện mới](#mở-giao-diện-mới).*

## Bắt đầu

Chọn đúng trường hợp của bạn.

### Đã được giao sẵn tệp `TDR_Processor.exe`

Ứng dụng dành cho máy Windows.

1. Để `TDR_Processor.exe` trong một thư mục riêng, rồi bấm đúp để mở. Ứng dụng tự tạo các thư mục nó cần ở cạnh tệp này.
2. Bấm **Chọn tệp** hoặc **Chọn thư mục**, chọn báo cáo TDR dạng `.xlsx`. Ứng dụng **nhập ngay**, không cần bấm thêm nút xử lý. Tệp `.xls` kiểu cũ phải lưu lại thành `.xlsx` trước.
3. Đọc khung thông báo và làm theo [bảng bên dưới](#ứng-dụng-báo-gì-bạn-làm-gì).
4. Xem kết quả bằng **Mở Excel kết quả** hoặc **Mở Web Dashboard**.

### Đang dùng bản cũ, chuyển sang bản mới

1. Thoát hẳn ứng dụng. Nếu nó còn chạy ở góc phải màn hình, chọn **Thoát** tại đó.
2. Sao lưu nguyên thư mục `outputs`, gồm cả tệp ẩn. Đây là kho số liệu của bạn.
3. Nếu bản mới nằm ở thư mục khác, chép nguyên `outputs` sang cạnh bản mới **trước lần nhập đầu tiên**. Muốn giữ giờ hẹn nhập và cài đặt email thì chép thêm `app_settings.json`.
4. Nếu ứng dụng báo có chuyến "tính theo cách cũ", chọn lại các tệp Excel gốc của những chuyến đó.

Chi tiết và cách xử lý khi mất kho: [Hướng dẫn sử dụng, mục 2](HUONG_DAN_SU_DUNG.md#2-chạy-nhanh-cho-người-dùng-cuối).

### Chưa có tệp `.exe`

Kho mã này không kèm sẵn tệp `.exe`. Nhờ người làm kỹ thuật tạo theo phần [dành cho người phát triển](#dành-cho-người-phát-triển-và-agent) ở cuối trang.

### Mở giao diện mới

1. Bấm **Mở Web Dashboard**. Trình duyệt mở `http://127.0.0.1:8503/` (giao diện cũ, **cần có Internet** mới hiện được).
2. Trên thanh địa chỉ, thêm `moi/` vào cuối thành `http://127.0.0.1:8503/moi/` rồi nhấn Enter.

Giao diện mới không cần Internet. Nếu địa chỉ này không mở được, bản `.exe` của bạn có thể cũ hơn mã nguồn hiện tại.

*Các bước trong phần Bắt đầu viết theo mã nguồn, chưa được làm thử trên bản `.exe` đang giao cho nhân viên.*

## Một lần nhập diễn ra thế nào

```mermaid
flowchart TD
    A["Chọn tệp TDR,<br/>ứng dụng đọc và tính"] --> B{"Nhập<br/>được?"}
    B -- "Được" --> D["Số liệu vào kho,<br/>xem trên Excel hoặc Web"]
    B -- "Chưa" --> C["Cần kiểm tra:<br/>sửa rồi nhập lại"]
    C --> A
```

Báo cáo nhập được nhưng còn số cần đối chiếu thì phần đã tính vẫn vào số liệu. Ứng dụng nhắc bạn mở **Cần kiểm tra** để xem phần còn lại.

## Ứng dụng báo gì, bạn làm gì

| Ứng dụng báo | Bạn làm gì |
|---|---|
| **Đã nhập …** | Xong. Xem kết quả. |
| **Không có báo cáo mới** | Các tệp này đã nhập rồi và không đổi. |
| **… chưa nhập được**, hoặc **có số liệu cần đối chiếu** | Bấm **Mở Cần kiểm tra**. |
| **Đóng Excel để ghi tiếp** | Lưu và đóng tệp kết quả đang mở trong Excel. |

Trong **Cần kiểm tra**, chọn một dòng để xem cái gì đã tính được, cái gì còn thiếu.

| Tình huống | Cách xử lý |
|---|---|
| Excel gốc ghi sai | Sửa Excel gốc, lưu, đóng Excel rồi nhập lại đúng tệp đó. Giữ nguyên tên tệp. |
| Đã đủ thông tin để sửa ngay | **Sửa trên ứng dụng**, nhập giá trị đúng, rồi **Lưu và tính lại**. |
| Excel mới khác bản bạn đã sửa | Đối chiếu, rồi chọn **Giữ bản đang dùng** hoặc **Dùng Excel mới**. |
| Cần giao người khác kiểm tra | **Xuất danh sách Excel**. |
| Lỡ sửa sai | **Lịch sử sửa**, rồi **Hoàn tác lần sửa**. |

Đừng tự điền số 0 khi thiếu giờ. Đối chiếu sổ làm hàng trước khi điền.

## Việc hay dùng

| Bạn muốn | Làm thế nào |
|---|---|
| Ứng dụng tự nhận báo cáo | Bật **Tự nhận báo cáo mới**, bỏ tệp vào thư mục `data_input` |
| Nhập theo giờ, gửi email | Mở **Cài đặt** |
| Xem các lần nhập trước | Bấm **Xem tất cả** |
| Xem bằng Power BI | Bấm **Mở Power BI** (máy cần có Power BI Desktop) |

Số liệu được lưu trong thư mục `outputs` cạnh ứng dụng. Các ô bạn đã sửa trong ứng dụng nằm ở tệp `outputs.ban-sua.json` cạnh đó: không xóa, không sửa tay tệp này. Web Dashboard mở từ ứng dụng chỉ xem được trên chính máy đó.

Hướng dẫn đầy đủ: [HUONG_DAN_SU_DUNG.md](HUONG_DAN_SU_DUNG.md). Một số tên nút trong đó đã cũ.

## Dành cho người phát triển và agent

<details>
<summary>Bản đồ mã, chạy từ mã nguồn, kiểm thử, đóng gói</summary>

### Bước nào nằm ở đâu

| Bước và quy tắc phải giữ | Tệp mã |
|---|---|
| **Cửa sổ ứng dụng:** màn hình chính không tự nhập, mọi lệnh đi qua `actions` | `main.py`<br>`desktop_ui/` |
| **Đọc và tính:** đổi cách tính số đã lưu thì tăng `FORMULA_VERSION` trong `config.py` | `report_processor.py`<br>`data_extractors.py`<br>`data_transformers.py`<br>`utils/qc_times.py`<br>`utils/vessel_breaks.py` |
| **Ghi kết quả:** ghi lần lượt, khôi phục được lần ghi dở | `utils/output_store.py` |
| **Cần kiểm tra:** Excel gốc chỉ đọc | `utils/review_window.py`<br>`utils/corrections.py`<br>`utils/saved_edits.py` |
| **Web Dashboard:** sửa `dashboard_web/` thì chạy lại bộ kiểm trang | `dashboard_api.py`<br>`dashboard_web/` (mới)<br>`dashboard.html` (cũ) |

### Chạy từ mã nguồn

Phiên bản ứng dụng 3.1.0. Cần Python 3.11 trở lên.

```bash
pip install -r requirements.txt
python main.py
```

Xem thử giao diện web mới với dữ liệu tự tạo, không đụng số thật, rồi mở `http://127.0.0.1:8099/moi/`:

```bash
python -B tests/web/may_chu.py 8099 lon
```

- Chạy riêng Web Dashboard (cần mã truy cập): [Hướng dẫn sử dụng, mục 5](HUONG_DAN_SU_DUNG.md#5-web-dashboard).
- REST API: đặt `TDR_API_TOKEN`, chạy `uvicorn api:app --host 127.0.0.1 --port 8000`, tài liệu ở `http://127.0.0.1:8000/docs`.
- Docker: `docker-compose up -d` chạy Dashboard (cổng 8503) và API (cổng 8000), cần đặt `TDR_API_TOKEN`.

### Kiểm thử và đóng gói

```bash
pytest tests/
python -B tests/web/chay.py
python -m PyInstaller TDR_Processor.spec --clean --noconfirm
```

Lệnh cuối tạo `dist/TDR_Processor.exe`. Bộ kiểm trang chạy trên dữ liệu giả và cần Microsoft Edge, xem [tests/web/README.md](tests/web/README.md).

### Tài liệu khác

- [Kiến trúc](ARCHITECTURE.md), [bảo mật](SECURITY.md), [đóng góp](CONTRIBUTING.md)
- [Lộ trình](ROADMAP.md), [ghi chú phiên bản 3.0](RELEASE_NOTES_v3.0.0.md)
- [Plugin đọc định dạng khác](plugins/README.md): có bộ nạp, nhưng luồng nhập hiện chưa gọi tới

</details>

Giấy phép MIT, © Tien - Tan Thuan Port. Xem [LICENSE](LICENSE).
