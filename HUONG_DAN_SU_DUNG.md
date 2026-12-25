# Hướng Dẫn Sử Dụng TDR Processor

**Phiên bản ứng dụng:** v3.2.2  
**Cập nhật:** 25/12/2026  
**Đối tượng:** Người dùng cuối vận hành xử lý file TDR

---

## 1. Mục Đích Ứng Dụng

TDR Processor dùng để đọc file Excel TDR, trích xuất dữ liệu tàu/cẩu/container/delay, rồi xuất dữ liệu chuẩn để xem trên Dashboard Web, Excel, CSV hoặc Power BI.

Ứng dụng hiện có 3 phần chính:

| Thành phần | Dùng để làm gì |
|---|---|
| GUI desktop | Chọn file TDR, xử lý dữ liệu, theo dõi log, cấu hình email |
| Web Dashboard | Xem KPI, năng suất, delay, timeline, chi tiết container |
| Output data | CSV, Excel và SQLite database trong thư mục `outputs/` |

---

## 2. Chạy Nhanh Cho Người Dùng Cuối

### Cách khuyến nghị: dùng file exe

1. Mở thư mục chứa `TDR_Processor.exe`.
2. Double-click `TDR_Processor.exe`.
3. Nhấn **Chọn tệp** để chọn file TDR Excel.
4. Ứng dụng nhập ngay sau khi chọn. Đọc thẻ kết quả ở giữa cửa sổ.
5. Nhấn **Mở Excel kết quả** hoặc **Mở Web Dashboard** để xem. Kết quả nằm trong thư mục `outputs/`.

Ứng dụng sẽ tự tạo các thư mục cần thiết nếu chưa có:

```text
data_input/
backup/
outputs/
templates/
```

### Khi ứng dụng báo có tệp cần kiểm tra

Mở **Cần kiểm tra** sau khi nhập tệp, chọn thư mục hoặc để ứng dụng tự nhận tệp mới. Số trên nút là số tệp. Một tệp có thể có nhiều dòng cần xử lý. Tìm theo tên tệp, tàu, chuyến hoặc lý do. Chọn dòng để xem gì đã được tính và mục nào còn thiếu.

- **Sửa trên ứng dụng** nếu đã có đủ thông tin để đối chiếu. Chọn trường cần sửa, nhập giá trị mới, kiểm tra các thay đổi rồi chọn **Lưu và tính lại**. Có thể sửa nhiều ô trong một lượt. Dùng ngày giờ theo mẫu `25/06/2026 14:30`. Ứng dụng lưu vào kho, tính lại báo cáo Excel và CSV. Làm mới Dashboard để xem kết quả. Không cần nhập lại tệp.
- **Xuất danh sách Excel** để phân công kiểm tra. Tệp này ghi các vấn đề tại thời điểm xuất và đường dẫn nội bộ. Dùng **Mở Excel gốc** để sửa báo cáo nguồn, lưu và đóng Excel rồi chọn lại báo cáo đó. Nếu thư mục đang được theo dõi, ứng dụng sẽ nhận bản đã lưu. Không nhập bảng danh sách lỗi như một báo cáo TDR.

Khi một mốc ngưng thiếu giờ kết thúc, đối chiếu sổ làm hàng trước khi điền. Không tự gán số 0. Nếu chỉ sai mã cẩu, xác minh đúng cẩu trước khi sửa. Chuyến chỉ dùng cẩu GS thuê ngoài không cần kiểm tra QC, nên không nằm trong danh sách này.

**Khi ứng dụng báo sai**, cách nhanh nhất là mở Excel gốc, sửa, lưu, đóng Excel rồi nhập lại đúng tệp đó. Giữ nguyên tên tệp thì số mới thay số cũ, kể cả khi sửa ATB. Bản cũ nằm trong **Lịch sử sửa** và lấy lại được. Có hai trường hợp ứng dụng hỏi trước:

- **Sửa tên tàu hoặc số chuyến.** Ứng dụng hỏi đây là sửa lại chuyến cũ hay là chuyến khác. Chọn **Sửa lại** để thay chuyến cũ, **Là chuyến khác** để giữ cả hai, **Để sau** để chưa nhập.
- **Chuyến đã sửa trong ứng dụng.** Xem mục dưới.

Nếu hai tệp khác tên cùng ghi một chuyến, ứng dụng dùng tệp lưu sau. Khi không rõ tệp nào mới hơn, báo cáo nằm trong **Cần kiểm tra** để bạn chọn.

**Khi Excel mới khác bản đã sửa**, mở **Cần kiểm tra** và chọn báo cáo của chuyến đó. So sánh tệp, tàu và số chuyến trước khi chọn **Giữ bản đang dùng** hoặc **Dùng Excel mới**. Xác nhận thay thế chỉ khi đã kiểm tra các ô của bản mới. Nếu cả hai bản đều thiếu thông tin, giữ nguyên trạng thái chờ để đối chiếu.

**Xem lại thay đổi** trong **Cần kiểm tra → Lịch sử sửa**. Chọn dòng để xem các ô đã sửa và thời điểm lưu. Chỉ dùng **Hoàn tác lần sửa** khi có bản hợp lệ trước đó. Giữ tệp Excel nguồn để có thể đối chiếu và tính lại khi cách tính thay đổi. Với ô công thức mà ứng dụng không tính lại an toàn, hãy sửa và lưu bằng Excel rồi nhập lại.

**Khi có bản mới**, làm ba bước. Kết quả và cài đặt được giữ nguyên.

1. Thoát hẳn ứng dụng: bấm chuột phải vào biểu tượng TDR ở góc phải dưới màn hình, chọn **Thoát**.
2. Chép `TDR_Processor.exe` mới đè lên tệp cũ, **trong đúng thư mục đang dùng**.
3. Mở lại ứng dụng.

Các bản trước 22/12/2026 ghi kết quả ngay cạnh tệp exe. Lần mở đầu, ứng dụng tự đưa kho đó vào thư mục `outputs` và báo số chuyến đã đưa. Từ đó lấy kết quả trong `outputs`. Thư mục `data_excel`, `data_csv` và tệp `tdr_master.db` cũ nằm cạnh exe vẫn còn nguyên nhưng không được cập nhật nữa. Nếu có tệp Excel hoặc Power BI đang lấy số từ `data_csv` cũ, đổi đường dẫn sang `outputs/data_csv`.

Nếu sau đó bạn lại nhập bằng bản cũ, bản mới báo số chuyến còn nằm ở kho cũ mỗi lần mở. Chọn lại các tệp Excel gốc của những chuyến đó để nhập.

**Khi chuyển sang máy hoặc thư mục khác**, thoát hẳn ứng dụng và sao lưu nguyên thư mục `outputs`, gồm cả tệp ẩn. Chép nguyên bộ vào nơi mới trước lần nhập đầu tiên. Nếu ứng dụng báo không thấy kho đã dùng, dừng nhập và kiểm tra thư mục đó. Không ghép lẻ tệp giữa hai kho. Chỉ cần chép `outputs`. Tệp `outputs.ban-sua.json` nằm bên cạnh sẽ được ứng dụng tự tạo lại ở lần nhập kế tiếp.

**Nếu lỡ mất thư mục `outputs`**, chọn lại các tệp Excel gốc. Ứng dụng lấy lại các ô đã sửa từ tệp `outputs.ban-sua.json`, với điều kiện Excel gốc không đổi nội dung kể từ lần sửa. Nút **Hoàn tác lần sửa** không dùng được cho các lần sửa lấy lại theo cách này. Nếu giá trị lấy lại bị sai, sửa đúng ô đó trong Excel gốc, lưu và nhập lại, rồi vào **Cần kiểm tra** chọn **Dùng Excel mới**. Nếu chuyến có thêm một Excel khác mới hơn, ứng dụng để chuyến đó trong **Cần kiểm tra** cho bạn chọn. Không xóa hoặc sửa tay tệp `outputs.ban-sua.json`.

Giờ ngưng của tàu và cẩu phải nằm trong khoảng từ lúc cập cầu đến lúc rời cầu. Khi chuyến qua đêm, nhập cả ngày cho từng mốc. Nếu một dòng chỉ có tổng giờ ngưng, ứng dụng giữ số giờ đó khi sửa dòng khác. Đối chiếu sổ làm hàng để bổ sung giờ bắt đầu và kết thúc.

### Chạy từ mã nguồn cho kỹ thuật/dev

```powershell
python -m pip install -r requirements.txt
python main.py
```

---

## 3. Quy Trình Xử Lý File TDR

### Bước 1: Chuẩn bị file

File đầu vào nên là Excel:

```text
.xlsx
.xls
```

Có thể chọn file từ bất kỳ thư mục nào qua nút **Chọn tệp**. Nếu dùng chế độ theo dõi tự động, đặt file vào `data_input/`.

### Hẹn giờ nhập

Mở **Cài đặt**, bật **Bật lịch nhập**, điền giờ và bấm **Lưu cài đặt**. Gõ `8:00` sẽ được lưu thành `08:00`. Khi giờ đã lưu bị hỏng, ứng dụng vẫn mở và báo tắt lịch để bạn đặt lại. Giữ ứng dụng chạy đến giờ hẹn. Nếu đang nhập tay, lượt theo lịch chờ đến khi nhập xong.

### Bước 2: Xử lý

Chọn **Chọn tệp** hoặc **Chọn thư mục**. Có thể kéo thả trực tiếp. Ứng dụng nhập ngay các báo cáo hợp lệ trong thư mục đã chọn, bỏ qua thư mục con và tệp tạm Excel.

- Nếu có cảnh báo, đối chiếu tệp và lý do. Chỉ bấm **Xác nhận và nhập** khi đã kiểm tra. Nếu cần sửa, chọn **Mở Cần kiểm tra**.
- Nếu Excel kết quả đang mở, đóng Excel để ứng dụng thử ghi lại. Chọn **Bỏ lần nhập này** để dừng chờ.
- **Xem tất cả** mở lịch sử 5.000 dòng gần nhất. **Mở Excel kết quả** mở bảng tổng hợp tàu.
- Khi bật lịch hoặc tự nhận, nút X có thể ẩn cửa sổ xuống khay hệ thống. Chọn **Thoát** từ khay để dừng hẳn. Khi đang ghi, ứng dụng đợi ghi xong.

### Bước 3: Kiểm tra kết quả

Các kết quả chính nằm trong:

```text
outputs/data_csv/
outputs/data_excel/
outputs/tdr_master.db
outputs/skipped_files_log.xlsx
```

`skipped_files_log.xlsx` chỉ xuất hiện khi có file bị bỏ qua hoặc không đọc được.

---

## 4. File Output Quan Trọng

### CSV

```text
outputs/data_csv/vessel_summary.csv
outputs/data_csv/qc_productivity.csv
outputs/data_csv/qc_operator_productivity.csv
outputs/data_csv/delay_details.csv
outputs/data_csv/container_details_long.csv
outputs/data_csv/container_details_wide.csv
```

### Excel

```text
outputs/data_excel/master_vessel_summary.xlsx
outputs/data_excel/master_qc_productivity.xlsx
outputs/data_excel/master_qc_operator_productivity.xlsx
outputs/data_excel/master_delay_details.xlsx
outputs/data_excel/master_container_details_long.xlsx
outputs/data_excel/master_container_details_wide.xlsx
```

### SQLite

```text
outputs/tdr_master.db
```

Dashboard sẽ ưu tiên đọc SQLite. Nếu database chưa có hoặc không đọc được, dashboard tự fallback sang CSV trong `outputs/data_csv/`.

---

## 5. Web Dashboard

### Mở dashboard từ GUI

Nhấn nút **Mở Web Dashboard** trong ứng dụng. Ứng dụng sẽ:

1. Mở Dashboard tại `http://127.0.0.1:8503` sau khi máy chủ sẵn sàng. Nếu cổng đang bận, ứng dụng báo để bạn kiểm tra và giữ nguyên chương trình đang dùng cổng.
2. Chỉ cho phép truy cập local trên máy đang chạy app.
3. Dùng lại máy chủ khi mở lần nữa. Khi thoát hẳn ứng dụng, máy chủ do ứng dụng mở cũng dừng.

Người dùng cuối không cần nhập token khi mở dashboard từ GUI hoặc từ file exe.

### Bảy trang của Web Dashboard

Nút **Mở Web Dashboard** mở thẳng các trang này, không cần Internet. Địa chỉ đã lưu từ trước vẫn mở đúng trang. Muốn xem giao diện cũ, vào **Hệ thống** rồi chọn liên kết sang Dashboard cũ. Giao diện cũ cần Internet.

- Có Tổng quan, Tàu, Năng suất QC, Ngưng làm hàng, Hàng hóa, Kế hoạch cầu bến và Hệ thống.
- **Báo cáo vừa nhập** cho biết lần nhập gần nhất. **Chuyến cần kiểm tra** tách tệp chưa tính khỏi chuyến đã nhập nhưng còn cảnh báo.
- Tổng giờ ngưng từng tàu lấy từ báo cáo. Phân tích nguyên nhân chỉ dùng các khoảng ngưng đọc được, nên hai số có thể khác nhau. Mở chuyến có cảnh báo để đối chiếu.
- Kho cũ có thể chưa lưu chi tiết giờ ngưng. Với tệp chưa sửa trong ứng dụng, chọn đúng Excel gốc và nhập lại để tính lại và bổ sung. Nếu Excel đã được sửa, số trong Excel thay số cũ. Giữ bản sửa nếu đã sửa trực tiếp trong ứng dụng. Không xóa kho để nhập lại.

### Chạy dashboard thủ công cho kỹ thuật/dev

Nếu chạy trực tiếp bằng Python, cần cấu hình token:

```powershell
$env:TDR_API_TOKEN="your-local-token"
python dashboard_api.py
```

Mở:

```text
http://localhost:8503/?token=your-local-token
```

Chỉ dùng trong môi trường dev:

```powershell
$env:TDR_AUTH_DISABLED="true"
python dashboard_api.py
```

Không bật `TDR_AUTH_DISABLED=true` trên máy dùng chung hoặc môi trường có truy cập mạng.

---

## 6. Các Nhóm Dữ Liệu Trên Dashboard

| Nhóm | Nội dung |
|---|---|
| Tổng quan KPI | Số tàu, moves, năng suất, KPI target |
| Cảnh báo KPI | Tàu/cẩu không đạt ngưỡng KPI |
| Năng suất QC | Gross và Net khai thác cảng theo từng cẩu |
| Năng suất vận hành | Net lái cẩu, tổng hợp theo mã QC |
| Ngưng làm hàng | Xem từng nhóm theo QC và chuyến tàu |
| Container | Chi tiết container long/wide format |
| Timeline | Diễn biến làm hàng theo thời gian |
| Data quality | Kiểm tra độ đầy đủ và bất thường dữ liệu |

### Đọc chỉ số tàu

Giờ nằm cầu tính từ ATB đến ATD. Tàu đi sửa chữa rồi quay lại xếp hàng vẫn là một chuyến. Giờ Gross tính từ lúc bắt đầu làm hàng đầu tiên đến lúc kết thúc cuối cùng. Giờ Net trừ thời gian ngưng theo bảng Break Time của tàu. Chỉ trừ phần trong giờ Gross, khoảng trùng nhau tính một lần. Nếu giờ chi tiết lệch tổng ghi trên biểu mẫu, xem cột `Break Check` để đối chiếu.

Tốc độ tàu dùng tổng số container chia cho số giờ tương ứng. Năng suất tàu trung bình là trung bình tốc độ Net theo chuyến. Ngưỡng mặc định của tàu là 45 moves/giờ.

### Đọc năng suất QC

| Nhóm ngưng làm hàng | Net khai thác cảng | Net lái cẩu |
|---|---|---|
| Stop 1 · Cảng, bao gồm mã d | Giữ trong giờ Net | Trừ |
| Stop 2 · Hãng tàu | Trừ | Trừ |
| Stop 3 · Bất khả kháng | Trừ | Trừ |

Sản lượng QC gồm dỡ, xếp và đảo chuyển. Cùng một sản lượng được chia cho ba mốc thời gian. Gross tính từ lúc cẩu bắt đầu đến lúc kết thúc. Hai cột Net trừ giờ ngưng theo bảng trên. Mỗi khoảng ngưng chỉ tính trong giờ hoạt động của đúng cẩu trên đúng chuyến. Đừng trừ thêm ô `Delay times` của Excel.

Ví dụ, một cẩu thực hiện 200 moves trong 10 giờ Gross. Nếu mỗi nhóm ngưng 1 giờ, tốc độ Gross là 20,0 moves/giờ. Net khai thác cảng còn 8 giờ, đạt 25,0 moves/giờ. Net lái cẩu còn 7 giờ, đạt 28,6 moves/giờ.

QC chung lấy tổng moves chia tổng giờ cẩu tương ứng trên cùng các chuyến đủ số liệu. Mỗi giờ của mỗi cẩu đều được tính, kể cả khi nhiều cẩu cùng làm hàng. Xem `QC Check` để biết vì sao một chuyến chưa đủ điều kiện so sánh. Tên lái cẩu không tham gia phép tính.

### Khi nhập báo cáo

Nếu ứng dụng báo ngày mâu thuẫn, tên tàu có chữ DEMO hoặc TEST, hoặc tổng container bằng 0 trong khi bảng QC có sản lượng, hãy kiểm tra tệp gốc. Chọn Không để sửa Excel rồi nhập lại. Chỉ xác nhận khi đã kiểm chứng số liệu đúng. Chế độ tự động để riêng báo cáo này cho đến khi bạn chọn tệp để kiểm tra. Bản sao y hệt đổi tên không làm tăng số chuyến.

---

## 7. Email Và Credential

Ứng dụng hỗ trợ lưu SMTP credential qua Windows Credential Manager bằng `keyring`.

Trong GUI:

1. Mở **Cài đặt**.
2. Nhập SMTP server, port, email/user và password.
3. Điền **Người nhận** rồi nhấn **Gửi thử**. Ứng dụng gửi một thư thử tới địa chỉ đó và báo kết quả cạnh nút **Lưu**. Tài khoản đã lưu thì không cần nhập lại mật khẩu.
4. Nhấn **Lưu**.

Password không được lưu trực tiếp vào file `.env` hoặc file cấu hình thường.

---

## 8. Power BI

Nếu cần xem báo cáo Power BI:

1. Mở file `tdr_dashboard.pbix` hoặc dùng nút mở Power BI trong GUI nếu có sẵn Power BI Desktop.
2. Trỏ nguồn dữ liệu về thư mục:

```text
outputs/data_csv/
```

Nếu Power BI báo thiếu dữ liệu, hãy chạy xử lý TDR trước để tạo lại CSV.

---

## 9. Cấu Trúc Thư Mục Thực Tế

```text
tdr_processor/
├── TDR_Processor.exe              # Bản đóng gói cho người dùng cuối nếu đã build
├── data_input/                    # File TDR đầu vào khi dùng chế độ theo dõi
├── backup/                        # File đã xử lý/backup
├── outputs/
│   ├── data_csv/                  # CSV cho dashboard/Power BI
│   ├── data_excel/                # Excel tổng hợp
│   ├── tdr_master.db              # SQLite database
│   └── skipped_files_log.xlsx     # Log file bị bỏ qua nếu có
├── templates/                     # Template bổ sung nếu dùng
├── assets/                        # Asset dashboard
├── main.py                        # GUI desktop
├── dashboard_api.py               # Dashboard Flask
├── api.py                         # REST API FastAPI cho tích hợp
└── TDR_Processor.spec             # Cấu hình build exe
```

---

## 10. Lỗi Thường Gặp

| Hiện tượng | Cách xử lý |
|---|---|
| Không mở được file Excel | Đóng Excel nếu file đang mở, kiểm tra file đúng `.xlsx` (tệp `.xls` phải lưu lại thành `.xlsx`) |
| Dashboard không có dữ liệu | Chạy xử lý TDR trước, kiểm tra `outputs/data_csv/` hoặc `outputs/tdr_master.db` |
| Dashboard hỏi token | Đóng dashboard/server cũ, mở lại từ GUI hoặc file exe. Token chỉ cần khi kỹ thuật chạy thủ công `dashboard_api.py` |
| Power BI không cập nhật | Refresh dữ liệu và kiểm tra đường dẫn `outputs/data_csv/` |
| File bị bỏ qua | Mở `outputs/skipped_files_log.xlsx` để xem lý do |
| ATB/ATD hoặc mốc vận hành sai năm | Ứng dụng sẽ bỏ qua toàn bộ file, hiện cảnh báo và ghi rõ cột/giá trị sai trong `outputs/skipped_files_log.xlsx` |
| Không gửi được email | Kiểm tra SMTP/port/mạng, dùng **Gửi thử** trong **Cài đặt** |

---

## 11. Ghi Chú Kỹ Thuật

Trạng thái kiểm thử gần nhất trước khi đóng gói:

```text
pytest tests/ -q
251 passed
```

Các kiểm tra chất lượng đã dùng:

```powershell
python -m ruff check .
python -m compileall -q .
python -m bandit -r . -x tests,build,dist,node_modules,__pycache__,.git
pytest tests/ -q
```

Build exe:

```powershell
python -m PyInstaller TDR_Processor.spec --clean --noconfirm
```

File exe sau khi build:

```text
dist/TDR_Processor.exe
```
