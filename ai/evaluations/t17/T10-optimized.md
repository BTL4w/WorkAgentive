# T10 · Đo lại sau khi tối ưu Risk và nhật ký session

Ngày 13/12/2026. T6b bật cho cả hai nhóm. So sánh hai đợt pilot trong [phân tích runtime](T10-runtime.md) với [hai đợt sau sửa](t10-optimized.csv), cùng ba worker, ba hội thoại multi, graph và follow mỗi đợt. Mỗi nhóm có tám lượt. Mã băm dữ liệu T17 khớp trước và sau từng đợt. Cột stop bổ sung lý do kết thúc. Các cột còn lại dùng cùng cách đo như đợt trước.

| Trung vị mỗi lượt | Trước | Sau |
|---|---:|---:|
| Toàn bộ job (giây) | 53,40 | 42,15 |
| Provider trong vòng điều phối (giây) | 31,74 | 26,07 |
| Worker ngoài HTTP model (giây) | 17,77 | 14,02 |
| SQL ngoài HTTP model (giây) | 12,76 | 10,52 |
| Đọc nhật ký (giây) | 1,39 | 0,57 |
| Ghi checkpoint (giây) | 1,38 | 0,72 |
| Số câu SQL trong checkpoint | 180 | 72 |
| Số câu SQL mỗi job | 3.271 | 2.730,5 |

Tổng số câu SQL giảm từ 35.958 xuống 24.235. Các khoảng trên lồng nhau. Thời gian toàn lượt giảm khoảng 21% theo trung vị, nhưng nhóm trước có hai lần 429 với tổng thời gian chờ 25,71 giây, nhóm sau không gặp 429. Số lần gọi model trong vòng điều phối tăng từ 58 lên 64 và đường xử lý thay đổi. Không thể quy toàn bộ cải thiện cho thay đổi backend.

**Chất lượng theo tiêu chí chính T17 giảm từ 6/6 xuống 4/6 hội thoại trong mẫu này.** Giữ cả hai ca không đạt trong số đo. Ở đợt đầu, multi dừng với TOOL_BATCH_REQUIRES_READS sau khi model tiếp tục nhóm công cụ ngoài danh sách được phép chạy song song. Graph đã tìm task nhưng không gọi read_dependency_graph và không xác minh được năm cạnh. Cả hai ca này đều gọi Work hai lần. Đợt hai đạt cả ba ca. Hai lượt hỏi tiếp đều đọc được blocker qua Risk. Mẫu nhỏ, chưa xác định được nguyên nhân thay đổi chất lượng giữa các đợt. Cần kiểm tra riêng hành vi chọn công cụ trước khi mở rộng.

Hai lượt hỏi tiếp qua Risk sau sửa dùng 2.498 và 2.522 câu SQL, khoảng giữa hai request cuối là 2,96 và 2,66 giây. Lượt T6b qua Risk trước sửa dùng 12.794 câu SQL và chờ 12,22 giây. Lượt hỏi tiếp còn lại trước sửa đi qua Work.

Đọc lại từng nhật ký của tám job sau sửa bằng cách cũ và mới, đổi thứ tự sau mỗi job. Cả 110 bản ghi khớp nhau theo thứ tự và nội dung SessionRecord. Số SELECT cho mỗi lần đọc đầy đủ giảm từ 35–50 xuống 6. Đây là phép kiểm tra đọc lại cùng dữ liệu, không chứng minh hai đường gọi model sẽ tạo cùng câu trả lời.

Hai đợt sau sửa tốn 0,0137797127 USD theo 72 khoản thanh toán OpenRouter, gồm 8 request tiền xử lý. Đã gỡ phép đo tạm và khởi động lại ba worker demo ở chế độ pilot.

## Thay đổi và kiểm tra

- Risk lấy số giờ còn lại bằng một truy vấn LEFT JOIN từ task đến tiến độ hiện tại, giới hạn theo tổ chức, task và người được giao. Task thiếu báo cáo hoặc có báo cáo của người cũ vẫn được tính là chưa biết. Trong một lần đọc của manager, phần đánh giá và bằng chứng dùng cùng bộ đầu vào. Mỗi lần kiểm tra nguồn mới vẫn đọc lại dữ liệu.
- Nhật ký session tải metadata cho các sự kiện trong cùng một giao dịch đã kiểm tra quyền. Đọc nội dung kiểm tra thời hạn và so tham chiếu với chính payload vừa đọc. Checkpoint kiểm tra cả tập tham chiếu trong giao dịch giữ lease. Không dùng cache giữa các lần kiểm tra.
- Giữ bước phân tích yêu cầu giao việc. [Assignment Agent](../../../ai/src/work_management_ai/agents/assignment/harness.py#L167) cần tham chiếu TASK và MEMBERSHIP trước khi xác minh lệnh giao việc đích danh. Bỏ bước cung cấp tham chiếu có thể làm thay đổi khả năng xử lý lệnh đó.

Đo trực tiếp RiskReadService.read trên cùng task Chốt mẫu tem và quyền manager. Năm lần trước và năm lần sau trả cùng fingerprint. Đếm SELECT bằng sự kiện SQLAlchemy. Thời gian là đồng hồ đơn điệu quanh một lần gọi dịch vụ. Bản triển khai dùng JOIN và loại bỏ lần dựng đầu vào trùng, nên có ít câu lệnh hơn [bản thử theo lô](T10-runtime.md).

| Mỗi lần đọc Risk | Trước | Sau |
|---|---:|---:|
| Số SELECT | 1.248 | 17 |
| Trung vị (ms) | 1.424,5 | 38,8 |
| Khoảng đo (ms) | 1.266,2–1.678,8 | 36,8–77,2 |

Kiểm thử PostgreSQL xác nhận số câu lệnh đọc Risk không đổi khi thêm sáu task. Kiểm thử session so sánh một và bốn tham chiếu cho cả đọc sự kiện lẫn checkpoint, kiểm tra sai fingerprint, payload không tồn tại, hết hạn và metadata sau khi xóa nội dung.
