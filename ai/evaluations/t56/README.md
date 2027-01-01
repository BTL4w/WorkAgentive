# T56 · Cân bằng tải và kiểm tra điều phối

## Phạm vi

Assignment chọn một chiến lược cho yêu cầu gốc. Mã ứng dụng chuyển lựa chọn
sang `ReassignmentScope` và kiểm tra lại các điều kiện của phạm vi, quyền và
dữ liệu nguồn. Thẻ cũ vẫn dùng cấu trúc đã lưu.

| Chiến lược | Hành vi |
| --- | --- |
| SINGLE_TRANSFER | Đánh giá một lần đổi người trong tuần |
| WHOLE_ONLY | Xét phương án nguyên việc, kể cả phương án kết hợp đổi người và dời tuần |
| EXPLICIT | Chia việc theo yêu cầu cụ thể và số phần nếu có |
| IF_NEEDED | Thử chuyển nguyên việc trước. Chỉ xét chia khi chưa giải quyết hết quá tải |
| COMPARE | So sánh riêng đổi người, chia một việc và dời lịch nếu có tuần đích |

Hai chiến lược cuối chỉ mô phỏng. Để so sánh, dùng tuần nguồn và một tuần
đích hợp lệ nếu được phép. Không tự suy ra tuần đích. Mỗi phương án nguyên
việc dùng kết quả đứng đầu của tìm kiếm hiện có. Chia việc chỉ dùng năng lực
tuần nguồn. Nếu nhiều việc cùng có thể chia mà chưa xác định được một việc,
báo trở ngại và vẫn trả các phương án nguyên việc đã tìm được.

Xếp hạng tăng dần theo giờ quá tải còn lại của cả đội, số việc đã bắt đầu
bị tác động, số lượt người-tuần mới chạm trần, số liên kết và số thay đổi.
Một phần việc tính là một thay đổi. Giữ thứ tự đổi người, dời lịch, chia việc
khi bằng nhau. Các chỉ số thể hiện mức độ xáo trộn, không dự báo xác suất
trễ hạn. Chưa tìm mọi tổ hợp chia nhiều việc cùng lúc hoặc vừa chia vừa dời.

## Kiểm tra

Trong thư mục backend, chạy trên cơ sở dữ liệu kiểm thử đã áp dụng migration 0068.

```sh
uv run pytest -q tests/test_workload_benchmark.py tests/test_team_balance.py tests/test_reassignment.py tests/test_decomposition.py
RUN_POSTGRES_INTEGRATION=1 uv run pytest -q tests/test_week_move_approval_integration.py
```

Benchmark gồm 15 tình huống nguyên việc với hai chế độ tư vấn và trình duyệt,
cộng 15 tình huống so sánh phân bổ từ hai đến sáu phần. Hai kiểm thử riêng
xác minh quy tắc xếp hạng và trường hợp thiếu dữ liệu chia việc. Đây là
kiểm thử nghiệp vụ tất định. Tỷ lệ thành công của model phải đo riêng.

Trong thư mục ai, chạy các kiểm thử về phạm vi, ngữ cảnh và ngân sách.

```sh
uv run pytest -q src/work_management_ai/agents/assignment/tests src/work_management_ai/agents/planning/tests/test_decomposition.py
uv run pytest -q tests/runtime/test_delegate_agent.py -k child_provider_calls
uv run pytest -q src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py -k 'workload or assignment or week_move'
```

## UI trên demo Hải Đăng Logistics

Dùng dữ liệu tuần 5 và điều kiện ngày của [T55](../t55/README.md). Khởi động
API, worker và frontend từ cùng mã nguồn. Trong thư mục frontend, đặt
`DEMO_EMAIL` và `DEMO_PASSWORD` cho tài khoản quản lý demo rồi chạy
`node ../ai/evaluations/t56/live.cjs`. Mỗi lượt tạo hội thoại mới và gọi
model của ứng dụng. Không duyệt thẻ. Script kiểm tra đúng việc, ba phần
6/4/4 giờ, tải hai người trong giới hạn và không có thẻ. Kiểm tra thủ công
ý nghĩa báo cáo từng miền, lời giải thích và giới hạn của phương án.

Lấy thời gian xử lý từ thời điểm tạo tới hoàn thành trong `orchestration_runs`.
Đếm lượt Assignment bằng `agent_runs` theo từng run. Thời gian trình duyệt
trong log gồm đăng nhập, mở trang và chờ hiển thị. Các lượt dùng máy phát triển
có chạy kiểm thử đồng thời nên không dùng để cam kết độ trễ sản xuất.

| Phiên bản | Đúng UI | Giây xử lý từng lượt | Lượt Assignment |
| --- | --- | --- | --- |
| T55 c48e1c8 | 1/3 | 28,70 · 34,01 · 43,58 | 1 · 3 · 2 |
| Tách schema và dừng sau kết quả | 3/3 | 31,62 · 28,81 · 28,80 | 2 · 2 · 2 |
| Điều chỉnh hướng dẫn và trạng thái | 1/3 | 30,28 · 26,53 · 28,85 | 3 · 2 · 2 |
| Bắt buộc chọn chiến lược | 2/3 | 46,25 · 75,32 · 20,42 | 1 · 2 · 1 |
| Cô lập ngữ cảnh Planning fdcdc6b | 3/3 | 24,93 · 20,58 · 20,61 | 1 · 1 · 1 |
| Phân biệt phương án chưa đánh giá 680499c | 3/3 | 20,87 · 19,00 · 19,03 | 1 · 1 · 1 |

Ở ba lượt tại fdcdc6b, Quân giữ miền Bắc 6 giờ, Trang nhận miền Trung và miền Nam
mỗi miền 4 giờ. Tải tương ứng từ 48 xuống 40/40 và từ 28 lên 36/36.
Không còn giờ dự phòng ở hai người này. Hai lượt chọn IF_NEEDED, một lượt
chọn COMPARE và không tìm được cách đổi người nguyên việc. Cả ba đạt yêu cầu
đầu ra. Chỉ hai lượt chọn đúng chiến lược ưu tiên ngay từ đầu. Không có thẻ
hay biên nhận áp dụng trong các lượt trên. Mẫu nhỏ trên một dự án chưa đủ để
xác nhận tỷ lệ hoàn thành trên 90% cho yêu cầu mở.

Ở 680499c, ba lượt lặp lại cho cùng phân bổ và không tạo thẻ hay ghi nhận
quyết định. Mỗi lượt dùng 6 lần gọi model và 3 lần gọi công cụ. Hai lượt
chọn COMPARE và một lượt chọn IF_NEEDED. Trung vị thời gian giảm từ 34,01
xuống 19,03 giây. Cần kiểm tra thêm trường hợp chuyển nguyên việc đã đủ
chỗ vì COMPARE vẫn có thể đánh giá chia việc khi người dùng ưu tiên
chuyển nguyên việc trước.

Việc thu hẹp dữ liệu ở Planning không đủ khi gateway còn tự nối lại nội dung
bàn giao. Một phản hồi đã yêu cầu người dùng chọn giữa phân rã công việc
và cân bằng toàn đội. Assignment hiện tự cung cấp nội dung bàn giao một lần
khi chọn phạm vi. Gateway vẫn ghi nhận ngân sách nhưng không nối lại nội
dung này vào yêu cầu phân rã. Orchestrator tổng hợp ngay sau khi có kết quả
đã xác minh, gồm phương án chia, thẻ chờ duyệt, so sánh có lựa chọn hoặc
phương án nhóm hết quá tải. Phản hồi cuối vẫn qua bước kiểm tra thông thường.

### Ca so sánh

> Dự án Hải Đăng Logistics tuần 1: so sánh ba phương án giảm quá tải toàn đội gồm đổi người nguyên việc, dời nguyên việc sang tuần 2 và chia một việc để phân bổ lại. Xếp hạng theo giờ quá tải còn lại, rủi ro và số thay đổi, giữ nguyên các hạn giao. Chỉ mô phỏng, không tạo thẻ.

Kiểm tra lựa chọn đổi người giảm 8 giờ quá tải, tuần 2 bị chặn bởi hạn giao
và chưa đủ dữ liệu chọn một việc để chia. Lượt đầu đã nhầm thiếu dữ liệu
với không khả thi. Khi chưa chọn được việc, kết quả hiện đánh dấu
`NOT_EVALUATED` và nêu dữ liệu cần bổ sung. Mỗi phương án chỉ hiển thị
số liệu về phương thức đã thực sự kiểm tra.

Ở lượt kiểm tra lại tuần 1, Assignment nhận COMPARE với tuần đích 2.
Phản hồi đề xuất chuyển “Nạp lịch sử giao hàng” cho Trang, giải thích
xung đột hạn giao của ba việc và để ngỏ tính khả thi của việc chia.
Không có thẻ duyệt. Có thể chỉ định tên việc cho nhánh chia trong COMPARE.
Các phương án đổi người và dời tuần vẫn xét cả đội.

### Giới hạn đo lường

Đếm bản ghi MODEL và TOOL trong sổ ngân sách orchestration_usage theo từng
lượt điều phối. Trường orchestration_runs.usage của demo ghi 0 dù có lời gọi
thực tế. Ba lượt T55 dùng 6/13/15 lần gọi model và 3/5/9 lần gọi công cụ.
Ba lượt fdcdc6b đều dùng 6 lần gọi model và 3 lần gọi công cụ. Các số này
đo hoạt động trong lượt, không bao gồm đặt tiêu đề hội thoại. Không suy ra
chi phí thanh toán từ số bản ghi. Kết quả chạy UI không thay thế kiểm thử giao dịch
về phân quyền, dữ liệu cũ, phê duyệt trùng và rollback.
