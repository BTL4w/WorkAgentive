# T52 · Cân bằng tải theo nhóm

Assignment so sánh các phương án cho một tuần nguồn của một dự án.
Một phương án thay đổi 1–5 việc khác nhau. Mỗi việc đổi người trong tuần
nguồn hoặc giữ người và chuyển đến cùng một tuần sau được phép. Giữ nguyên
ước lượng, yêu cầu kỹ năng, hạn giao và quan hệ phụ thuộc. Không chia việc,
không thay đổi cả người lẫn tuần của cùng một việc.

## Phạm vi và quyết định

- `team_balance` nằm trong `ReassignmentScope`. Khi thiếu trường này, luồng
  đổi người đơn lẻ T50 vẫn giữ nguyên. `target_week` trống loại trừ dời tuần,
  `allow_transfers=false` loại trừ đổi người. `require_both=true` yêu cầu cả hai
  loại thay đổi. `keep_started` loại việc đã bắt đầu, còn `CONTINUITY` chỉ
  ưu tiên giữ nguyên các việc đó. Muốn đúng hai việc, đặt cả hai giới hạn bằng 2.
- Dùng dữ liệu của nhóm dự án đang hoạt động, kể cả tải từ dự án khác và
  nghỉ phép. Kế thừa giới hạn 100 thành viên và 40 việc mở từ truy vấn T50.
  Không trình duyệt khi thiếu tải, năng lực hoặc không phân biệt được tên.
  Mỗi thay đổi phải đủ điều kiện riêng theo T49 hoặc T50. Không xét hoán đổi
  mà một việc chỉ đủ chỗ sau khi việc khác được chuyển đi.
- Ưu tiên giảm tổng giờ vượt năng lực của nhóm ở tuần nguồn. Với cùng mức
  giảm, `BALANCE` ưu tiên giảm tổng bình phương số giờ chia cho năng lực
  từng người, từng tuần bị tác động (dùng mẫu số 1 khi năng lực bằng 0).
  `CONTINUITY` xét số việc đang làm trước tiêu chí này. Khi ngang nhau,
  ưu tiên ít thay đổi và ít liên kết mở. Các giờ là tải kế hoạch. Việc giữ
  nguyên hạn không chứng minh chắc chắn sẽ hoàn thành đúng hạn.
- Duyệt các việc theo ID ổn định, giữ tối đa 16 tổ hợp ở mỗi độ dài sau
  từng việc. Trả tối đa 3 phương án cải thiện, đánh dấu `search_limited`
  nếu đã cắt bớt. Không bảo đảm tối ưu toàn cục.
- Chỉ phương án đứng đầu có thể kèm thẻ khi cả hai tín hiệu T51 cùng bật.
  ID, phiên bản và dấu vết dữ liệu nguồn nằm trong kết quả nội bộ. API chỉ
  nhận quyết định trên thẻ. Khi duyệt, máy chủ đọc lại dữ liệu và so khớp
  toàn bộ kế hoạch trong một giao dịch SERIALIZABLE. Dùng TaskService và
  biên nhận riêng cho từng việc, với ID dẫn xuất từ thẻ và ID việc.
  Nếu một lần ghi lỗi, toàn bộ giao dịch hủy. Thẻ hết hạn sau 30 phút.

## Kiểm tra

Từ thư mục `backend`, dùng PostgreSQL kiểm thử riêng ở migration 0067,
không dùng database demo.

```sh
uv run pytest -q tests/test_team_balance.py tests/test_reassignment.py
RUN_POSTGRES_INTEGRATION=1 uv run pytest -q tests/test_week_move_approval_integration.py
```

Từ `ai` chạy `uv run pytest -q tests/runtime/test_delegate_agent_v2.py src/work_management_ai/agents/assignment/tests`.
Từ `frontend` chạy `pnpm exec vitest run src/features/assistant/blocks/week-move-card.test.tsx src/features/assistant/assistant-shell.test.tsx`.

## Đánh giá trên demo Hải Đăng Logistics, 01/01/2027

Mỗi ca dùng hội thoại mới với tài khoản quản lý. Không bấm duyệt trên demo.

1. Chỉ mô phỏng cân bằng toàn đội tuần 1, giữ hạn giao. Có ba phương án
   chuyển 16 giờ, kết hợp 14 và 16 giờ, hoặc chuyển 14 giờ. Không có thẻ.
2. Yêu cầu trình duyệt hai việc trong cùng tuần 1. Một thẻ hiển thị hai
   việc, Quân 48 → 18/40 giờ, Trang 0 → 30/36 giờ và tổng quá tải 8 → 0 giờ.
   Tải lại hội thoại để kiểm tra thẻ vẫn hiển thị.
3. Chỉ mô phỏng, bắt buộc có cả đổi người trong tuần 1 và dời việc sang
   tuần 2. Với các hạn giao hiện tại, không có phương án hợp lệ. Kiểm tra
   không có thẻ và không dùng hai lần đổi người thay thế yêu cầu kết hợp.

Lần đầu ở ca 3, trợ lý đã gán lý do loại cặp không phù hợp cho cả nhóm.
Sau khi tách số cặp hợp lệ và số việc có thể dời tuần, lần chạy lại ghi nhận
đúng 2 cặp đổi người và 0 việc có thể dời. Trợ lý vẫn gợi ý chấp nhận trễ
hạn. Lời đồng ý trong chat không thể bỏ qua ràng buộc về hạn giao. Chỉ có
thể xét lại khi dữ liệu lịch và ràng buộc thực tế cho phép.
