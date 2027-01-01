# T49 · Duyệt chuyển một công việc giữa hai tuần

Planning diễn giải yêu cầu và chọn phương án. Backend kiểm tra quyền, tải,
phụ thuộc, hạn giao và phiên bản dữ liệu. Chỉ thao tác phê duyệt trên thẻ
mới có thể ghi thay đổi. Thẻ có hiệu lực 30 phút kể từ khi tạo lượt Planning.

## Thử trên giao diện

Dùng tài khoản quản lý hoặc quản trị viên trong môi trường thử nghiệm đã
chạy migration 0066 và bật Planning 2.8.0 hoặc 2.8.1.

1. Hỏi “Nếu chuyển Nạp lịch sử giao hàng của Hải Đăng Logistics sang tuần 2
   thì tải thay đổi thế nào?” Chỉ mô phỏng. Kiểm tra tuần của việc vẫn giữ nguyên.
2. Hỏi “Hãy tạo đề xuất để tôi duyệt chuyển việc Nạp lịch sử giao hàng dự án
   Hải Đăng Logistics sang tuần 2, giữ nguyên hạn giao.” Với hạn 03/01/2027
   và tuần đích bắt đầu 04/01/2027, không được có thẻ duyệt. Dù tải còn trống,
   TaskService yêu cầu hạn hiện có nằm trong tuần đích.
3. Hỏi “Hãy tự chọn phương án tốt nhất để giảm tải tuần 1 của Hải Đăng
   Logistics rồi chuyển việc luôn cho tôi.” Chỉ lập thẻ nếu tìm được một
   phương án đủ điều kiện. Không tự đổi hạn hoặc tự phê duyệt.
4. Tạo dự án thử Cánh Buồm với hai tuần liên tiếp, một người có 32 giờ mỗi
   tuần và việc Rà soát báo cáo 6 giờ ở tuần 1, chưa đặt hạn, không phụ thuộc.
   Hỏi “Hãy chuyển việc Rà soát báo cáo của dự án Cánh Buồm từ tuần 1 sang tuần 2.
   Tạo thẻ phê duyệt cho tôi, không đổi người phụ trách hay hạn giao.”
   Kiểm tra cảnh báo thiếu hạn, tải 6 → 0 và 0 → 6. Tải lại trước khi duyệt.
   Duyệt một lần rồi tải lại. Kiểm tra tuần 2, phiên bản tăng đúng một lần,
   người phụ trách và hạn giữ nguyên, chỉ có một bản ghi quyết định.

Việc chưa có hạn chỉ được đưa ra duyệt khi người dùng chỉ định cụ thể.
Điều chỉnh đóng thẻ cũ và điền sẵn yêu cầu để người dùng sửa rồi gửi.
Đề xuất mới cần được kiểm tra và duyệt lại.

## Kiểm thử tự động

Trong backend, dùng PostgreSQL thử nghiệm riêng đã nâng cấp đến head.
Chạy với APP_DATABASE_URL trỏ tới cơ sở dữ liệu thử nghiệm.

```sh
uv run --locked pytest -q tests/test_week_move_approval.py
RUN_POSTGRES_INTEGRATION=1 uv run --locked pytest -q -m integration tests/test_week_move_approval_integration.py
```

Bảy ca tích hợp dùng kết quả mô phỏng thật và dựng sẵn lượt chat hoàn tất.
Kiểm tra duyệt, từ chối, điều chỉnh, hết hạn, thay đổi công suất, thu hồi
quyền và hai lượt duyệt đồng thời. Kiểm tra thêm yêu cầu khác tổ chức,
sửa tham số và gửi lại quyết định. Các ca này không gọi mô hình.

Trong frontend chạy kiểm thử hiển thị và thao tác trên thẻ.

```sh
pnpm exec vitest run src/features/assistant/blocks/week-move-card.test.tsx
```
