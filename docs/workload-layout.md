# T57.11 · Bố cục mô phỏng tải phiên bản 1

Orchestrator có thể đề xuất `workload_layout` ngay trong lần chuyển giao mô phỏng.
Ví dụ người dùng muốn xem giờ dự phòng từng người trước phần tổng hợp.

```json
{"version":"1","blocks":["table","metrics"],"columns":["spare","after"],"group_by":"member"}
```

- Thứ tự `blocks` là thứ tự đọc. Chọn ít nhất một trong `bars` và `table`.
  Với bảng, chọn từ một đến bốn cột `before`, `after`, `capacity`, `spare`.
  Tên và tuần luôn đi cùng hàng. `group_by` nhận `week` hoặc `member`.
- `metrics` tổng hợp các dòng tải đang xem. `timeline` trình bày theo tuần.
  `comparison` cho phép chuyển phương án. `recommendation` dùng phương án
  đầu theo xếp hạng nghiệp vụ. Giữ nguyên số thứ tự phương án.
- Không nhận văn bản, số liệu, URL, mã thực thi, quyền hay lệnh từ bố cục.
  Ứng dụng giữ các cảnh báo, chi tiết thay đổi, lựa chọn và thẻ duyệt.
  Bố cục thiếu, sai hoặc không phù hợp dùng giao diện mặc định.
