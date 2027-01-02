# T57.1–2 · Chỉ chia khi cần

Cùng một yêu cầu ưu tiên chuyển nguyên việc cần cho hai kết quả khác nhau.
Tuần 1 có phương án đổi người xóa hết 8 giờ quá tải. Tuần 5 không đủ chỗ
chuyển nguyên việc. Chỉ kiểm tra ba phần 6/4/4 của tuần 5 sẽ bỏ sót lỗi
chọn COMPARE vì so sánh mọi phương thức cũng cho cùng một bản mô phỏng.

## Quyết định tại Assignment

Đầu vào model thay trường strategy bằng goal và bắt buộc khai báo split_policy
cho yêu cầu nhóm. Ứng dụng chuyển hai giá trị này thành phạm vi dùng cho mô phỏng.
Cấu trúc thẻ, biên nhận và điều kiện phê duyệt cũ được giữ nguyên.

| split_policy | BALANCE_TEAM | COMPARE_METHODS |
| --- | --- | --- |
| FORBIDDEN | Chỉ xét nguyên việc | Chỉ xét nguyên việc |
| ONLY_IF_NEEDED | IF_NEEDED | IF_NEEDED |
| INCLUDE_AS_OPTION | IF_NEEDED | COMPARE |

IF_NEEDED trả ngay phương án nguyên việc nếu không còn giờ quá tải. Nếu
còn quá tải, dịch vụ mới tìm một việc phù hợp để chia. COMPARE cho phép
đánh giá nhánh chia kể cả khi chuyển nguyên việc đã đủ. Cả hai chỉ mô phỏng.
Yêu cầu chia trực tiếp dùng DECOMPOSE_TASK, đổi người đơn lẻ dùng SINGLE_TRANSFER.
Các giới hạn không thể diễn đạt trong nhánh chia bị từ chối thay vì tự bỏ qua.

## Chạy lại

Từ thư mục frontend, dùng tài khoản quản lý demo qua DEMO_EMAIL và
DEMO_PASSWORD cùng điều kiện ngày, dữ liệu và cấu hình của [T56](../t56/README.md).
Mỗi lệnh tạo ba hội thoại mới và gọi model ứng dụng.

```sh
node ../ai/evaluations/t56/live.cjs --whole-first
node ../ai/evaluations/t56/live.cjs
```

Lệnh đầu kiểm tra tuần 1 có bảng chuyển nguyên việc từ 8 xuống 0 giờ quá tải,
không có bản chia việc. Lệnh thứ hai kiểm tra tuần 5. Cả hai loại trừ thẻ
duyệt. Để phân biệt IF_NEEDED và COMPARE, đối chiếu thêm biên nhận từng lượt
với mã hội thoại do script in ra. Chỉ đọc trên demo bằng tài khoản có quyền.

```sql
SELECT a.status, a.typed_output #>> '{typed_output,transfer_scope,split,mode}' AS mode,
       a.typed_output #> '{typed_output,transfer_scope,team_balance}' IS NOT NULL AS whole,
       a.typed_output #> '{typed_output,split_attempt}' IS NOT NULL AS attempted_split
FROM assistant_turns t
JOIN orchestration_runs r ON r.turn_id = t.id AND r.organization_id = t.organization_id
JOIN agent_runs a ON a.orchestration_run_id = r.id AND a.organization_id = r.organization_id
WHERE t.conversation_id = :conversation_id AND a.agent_id = 'assignment';
```

Khi đã giải quyết bằng chuyển nguyên việc, biên nhận lưu phạm vi nguyên việc
để kiểm tra lại lúc phát lại. Trường mode khi đó trống. Kết quả này không
phân biệt nhánh dự phòng đã dừng sớm với một yêu cầu chỉ xét nguyên việc.

## Kết quả demo ngày 02/01/2027

Lấy thời gian từ lúc tạo đến khi hoàn thành orchestration_runs. Mỗi lượt
dùng hội thoại mới. Ở tuần 1 trước khi sửa (04fb1e0), hai trong ba lượt
đã đánh giá thêm khả năng chia việc và trả SPECIFY_ONE_OPEN_TASK ở nhánh
này. Cả hai vẫn tìm được cách đổi người. Sau khi sửa (2ef0521), cả ba
lượt trả bảng nguyên việc và không có nhánh chia. Không có thẻ duyệt.

| Tuần 1 | Giây xử lý từng lượt | Lượt kiểm tra thêm nhánh chia |
| --- | --- | --- |
| Trước | 15,30 · 13,51 · 15,48 | 2/3 |
| Sau | 18,42 · 17,51 · 14,36 | 0/3 |

Cả hai đợt đều dùng 5 lần gọi model và 2 lần gọi công cụ cho mỗi lượt theo
orchestration_usage. Dữ liệu tuần 1 chưa đủ để tự chọn một việc nên ngay cả
lượt COMPARE cũng dừng trước khi gọi Planning. Chưa thấy cải thiện độ trễ.

Ở tuần 5, cả ba lượt đều trả IF_NEEDED và bản mô phỏng 6/4/4 giờ,
không tạo thẻ. Thời gian lần lượt là 25,47, 19,47 và 17,62 giây. Lượt
đầu có một đầu vào không hợp lệ trước khi Orchestrator gọi lại Assignment
thành công, dùng 9 lần gọi model so với 6 ở hai lượt còn lại. Log chỉ cho
biết lỗi nằm ở reassignment. Kết quả này không chứng minh model luôn
hiểu đúng điều kiện ngay lần đầu.

### Đối chứng với yêu cầu so sánh

Dùng lại câu hỏi ở mục “Ca so sánh” của [T56](../t56/README.md). Ở 2ef0521,
hai lần gọi Assignment không qua được kiểm tra đầu vào và lượt chat thất bại.
Khi tách giới hạn dành cho nguyên việc, lượt thử tiếp theo chọn COMPARE
nhưng thiếu tuần đích. Ba lượt khác trên tuần 1 vẫn trả bảng nguyên việc
đúng khi yêu cầu ưu tiên chuyển trước.

Ở 552dfea, mỗi chính sách có một cấu trúc riêng. Chỉ FORBIDDEN nhận
team_balance. ONLY_IF_NEEDED không nhận tên việc hoặc tuần đích.
UNRESTRICTED bắt buộc khai báo target_week, với null khi không dời lịch.
Một tuần đích cụ thể chỉ hợp lệ khi mục tiêu là COMPARE_METHODS.
Ba lượt tuần 5 đều chọn IF_NEEDED ngay lần đầu và chia đúng 6/4/4 giờ.
Lượt ưu tiên nguyên việc ở tuần 1 cũng dừng đúng. Tuy nhiên ca so sánh
ba phương thức lại dừng ở chuyển nguyên việc và provider trả câu trả lời
trống hai lần. Lượt chat đó thất bại.

Tên chính sách cuối là INCLUDE_AS_OPTION để nói rõ đây là quyền xét chia
việc như một phương án độc lập. Các điều kiện về hạn giao, năng lực và
quyền duyệt vẫn giữ nguyên. Thiếu trường target_week trong nhánh này
là lỗi đầu vào, còn null có nghĩa là không dời lịch.

### Kiểm tra cuối tại cdeb76e

| Ca | Kết quả quan sát | Giây xử lý |
| --- | --- | --- |
| Tuần 1, ưu tiên nguyên việc | Đổi người một việc 14 giờ, quá tải 8 → 0 giờ, không chia | 12,90 |
| Tuần 5, cùng ưu tiên | IF_NEEDED, ba báo cáo 6/4/4 giờ, Quân 40/40 và Trang 36/36 | 18,01 |
| So sánh ba phương thức | COMPARE, tuần đích 2, loại dời lịch do hạn giao và hỏi tên việc để xét chia | 23,45 |

Mỗi ca cuối chạy một lần, gọi Assignment một lần, không có thẻ hoặc
biên nhận áp dụng. Không gộp các lượt khác phiên bản để tính độ tin cậy.

### Các lệnh kiểm tra

Trong thư mục ai, chạy kiểm thử chọn phạm vi và phân rã.

```sh
uv run pytest -q src/work_management_ai/agents/assignment/tests src/work_management_ai/agents/planning/tests/test_decomposition.py
```

Trong thư mục backend, dùng PostgreSQL kiểm thử riêng đã áp dụng migration 0068.

```sh
uv run pytest -q tests/test_workload_benchmark.py tests/test_decomposition.py tests/test_team_balance.py tests/test_reassignment.py
RUN_POSTGRES_INTEGRATION=1 uv run pytest -q tests/test_week_move_approval_integration.py -k split_approve
```

## T57.3 · Mô phỏng chia nhiều việc trong cùng tuần

Khi người dùng cho phép chia nhiều việc nếu chuyển nguyên việc chưa đủ,
Assignment dùng ONLY_IF_NEEDED với max_tasks từ 2 đến 3. Mặc định là 1.
Trường count giới hạn số phần của từng việc, từ 2 đến 6. Chưa hỗ trợ phê duyệt
cả nhóm, kết hợp chia với dời tuần hoặc thay đổi dữ liệu dự án.

Backend kiểm tra tối đa 8 ứng viên theo tải của người giao, trạng thái,
số giờ và ID. Planning nhận tối đa 3 việc trong một lần gọi. Các giờ trống
là ước tính khi tạm gỡ tất cả việc được chọn. Backend tính lại từ đầu cho
từng tập con, trừ toàn bộ giờ của việc gốc và chỉ phân lại giờ còn lại
đã xác nhận. Mỗi bước giữ tối đa 32 cách phân công. Kết quả ưu tiên ít
giờ quá tải còn lại, ít việc đang làm, ít việc cần chia, ít liên kết,
ít người mới đầy tải rồi đến mức phân bổ tải. Khi search_limited bật,
phải nêu giới hạn tìm kiếm. Tải tuần không bảo đảm lịch từng ngày.

### Chạy lại từ thư mục backend

- `uv run pytest -q tests/test_multi_split.py` kiểm tra ca 56/40 giờ,
  hai người nhận mỗi người 8 giờ, ca trùng người nhận và ca ba việc
  có 2 giờ đã hoàn tất. Các ca dùng dữ liệu tổng hợp và phương án cố định.
- Với PostgreSQL kiểm thử đã chạy migration và cấu hình môi trường test,
  `uv run pytest -q tests/test_week_move_approval_integration.py -k split_batch`
  kiểm tra quyền truy cập, phân bổ 12/4 và 0/8 thành 4/4 và 8/8, chạy lại
  cùng đề xuất, từ chối dữ liệu cũ và giữ nguyên số việc.
- Từ thư mục ai, `uv run pytest -q src/work_management_ai/agents/assignment/tests/test_harness.py -k multiple_tasks`
  kiểm tra giới hạn hai lần gọi model và hai lần gọi dịch vụ với model giả lập.

## T57.5 · Chuỗi phụ thuộc và hạn giao

Với chuỗi A → B → C, mô phỏng A kiểm tra cả B → C. Mô phỏng C cũng kiểm tra
A → B. Nếu B có thêm một đầu vào D, mô phỏng A không đi ngược từ B sang D.
Các việc đã hoàn tất kết thúc nhánh đang xét. Việc ngoài dự án được đánh dấu
thiếu dữ liệu và không được truy vấn tiếp. Mỗi lần đọc giới hạn 32 lượt
truy vấn theo tầng và 4.096 liên kết có hướng. Nếu chưa đọc đủ, hệ thống
không tạo phương án từ dữ liệu thiếu.

- **Đổi người và chia việc** giữ nguyên tuần. Với hai tuần giao nhau, hạn
  của việc trước phải sớm hơn hạn của việc sau. Hạn bằng nhau, thiếu căn cứ
  sắp thứ tự hoặc việc còn mở đã quá hạn đều chặn phương án liên quan.
  Việc còn điều kiện tiên quyết chưa hoàn thành vẫn không được chia.
- **Dời tuần** dùng lịch giả định của tất cả việc được dời cùng lúc.
  Hai khoảng tuần giao nhau cần xác minh thêm. Hạn trước tuần đích là
  `LATE`, hạn sau tuần đích là `AFTER_WEEK`. Cả hai loại phương án khỏi
  danh sách khuyến nghị và phê duyệt. Thiếu hạn giao vẫn cần người duyệt.
- **Phê duyệt** đọc lại chuỗi. Thay đổi hạn của C có thể làm thẻ đổi người
  cho A hết hiệu lực ngay cả khi thứ tự A → B → C vẫn hợp lệ.

Kiểm tra theo tuần và hạn giao không bảo đảm thời gian thực hiện trong ngày.
`open_links` đếm quan hệ trực tiếp với việc đang xét. `checked_links` đếm
các liên kết đã kiểm tra trong chuỗi cho từng việc được dời.

Từ thư mục backend, chạy `uv run pytest -q tests/test_dependency_chain.py tests/test_workload_simulation.py`.
Với PostgreSQL kiểm thử đã cấu hình, chạy thêm
`uv run pytest -q tests/test_workload_simulation_integration.py tests/test_week_move_approval_integration.py`.

## T57.6 · Xếp hạng khi giảm quá tải như nhau

Với các phương án cho cả đội, BALANCE ưu tiên ít người mới chạm trần
trong từng tuần, tỷ lệ sử dụng cao nhất thấp hơn, tải phân bố đều hơn,
rồi ít việc đang làm bị ảnh hưởng hơn. CONTINUITY đưa số việc đang làm
lên ngay sau số giờ quá tải còn lại. Nếu vẫn hòa, ưu tiên ít thay đổi hơn,
sau đó ít liên kết mở hơn.

Từ thư mục backend, chạy `uv run pytest -q tests/test_load_ranking.py`.
Ca cuối kiểm tra cả bản đầy đủ và tóm tắt. Khi tải từng người theo tuần
giống nhau nhưng số việc đang làm khác nhau, phần giải thích không được
coi số thay đổi là tiêu chí quyết định.

### Kiểm tra trên giao diện

Dùng dữ liệu demo Hải Đăng Logistics đầu tháng 1/2027. Mở ba hội thoại
riêng, mỗi lần gửi cùng yêu cầu sau.

> Hãy cân bằng tải tuần 4 cho toàn đội Hải Đăng Logistics bằng cách đổi người nguyên việc trong tuần, giữ deadline. So sánh tối đa 3 phương án. Khi cùng mức giảm quá tải, ưu tiên hạn chế người mới đạt 100% công suất. Nêu giờ trước, sau, giờ dự phòng và giải thích vì sao chọn phương án đầu. Chỉ mô phỏng, không tạo thẻ.

- Cả ba phương án chuyển 30 giờ, đưa quá tải từ 24 về 0 giờ. Quân từ
  64 xuống 34/40 giờ, Trang từ 0 lên 30/36 giờ. Mỗi người còn 6 giờ.
- Phương án 1 chuyển 3 việc, phương án 2 và 3 mỗi phương án chuyển 4 việc.
  Không có việc đang làm bị ảnh hưởng. Chọn phương án 1 vì ít bàn giao hơn.
- Có 8 cặp việc và người nhận đủ điều kiện. Một việc có thể xuất hiện trong
  nhiều phương án. Không cộng các phương án hoặc lấy số cặp làm số việc.
- Chỉ suy ra tải của những người có trong phương án. Không gán 0 giờ cho
  thành viên vắng mặt trong bảng.
- Nêu giới hạn tìm kiếm và kiểm tra không tạo thẻ phê duyệt.

## T57.4 · Kết hợp ba cách trong một mô phỏng

Dùng `COMBINE_METHODS` khi người dùng yêu cầu **cả ba** thao tác trong
cùng một phương án. Cần tuần nguồn và một tuần đích muộn hơn. Có thể
chỉ định việc cần chia và số phần. Nếu chỉ muốn đặt các phương thức
cạnh nhau để so sánh, dùng `COMPARE_METHODS`. Không tạo thẻ duyệt hay
ghi thay đổi cho phương án kết hợp.

Assignment đọc cả hai tuần trong phạm vi dự án được cấp quyền. Khi mọi
hạn giao đều trước ngày bắt đầu tuần đích, kết quả trả số việc và mốc
ngày để giải thích ngay. Kết quả này không cho biết tính khả thi của
từng phương thức riêng lẻ.

Khi chưa chỉ định việc cần chia, hệ thống kiểm tra tối đa 8 ứng viên
và chọn một việc đủ điều kiện từ người quá tải. Hệ thống tạm trừ ước
lượng của việc này, tìm tối đa 10 phương án có cả đổi người và dời tuần
trên 2–5 việc khác, rồi gửi sức chứa còn lại của phương án đầu cho
Planning. Một bản chia 2–6 phần được thử trên các phương án đã chọn,
giữ tối đa 32 cách phân bổ ở mỗi bước. Chỉ phân bổ giờ còn lại đã xác minh
trong tuần nguồn. Xếp hạng theo T57.6 trên cùng tải ban đầu của hai tuần.
Phương án phải giảm giờ quá tải tuần nguồn. Có thể còn quá tải, cần nêu
số giờ đó. Giới hạn tìm kiếm có thể bỏ sót một việc khác phù hợp để chia.

### Ca có lời giải

Trong thư mục backend chạy `uv run pytest -q tests/test_combined_balance.py`.
Với PostgreSQL kiểm thử đã cấu hình, chạy
`RUN_POSTGRES_INTEGRATION=1 uv run pytest -q tests/test_week_move_approval_integration.py -k split_combined`.
Người phụ trách có 13 giờ việc và công suất 4 giờ. Chuyển Audit 4 giờ
cho Lan, dời Later 3 giờ sang tuần 2, chia Review thành 4 giờ giữ lại và
2 giờ giao Lan. Tuần 1 còn 4/4 và 6/6 giờ, tuần 2 tăng từ 0 lên 3 giờ.
Kiểm tra phát lại, thay đổi tải tuần đích, quyền khác tổ chức, hạn giao
và ba việc gốc vẫn ở tuần 1 với người cũ.

### Ca bị chặn trên giao diện

Trên demo Hải Đăng Logistics tháng 1/2027, mở ba hội thoại mới với cùng yêu cầu.

> Mô phỏng một phương án duy nhất cân bằng tải tuần 4 cho đội Hải Đăng Logistics. Bắt buộc kết hợp cả ba cách trong cùng phương án: đổi người nguyên việc, dời việc khác sang tuần 5 và chia một việc để phân bổ lại. Giữ nguyên deadline. Nếu không làm được thì nêu rõ vì sao. Không tạo thẻ.

Đối chiếu biên nhận Assignment với `COMBINE`, tuần 4 và tuần 5. Cả 8 việc
đều đến hạn chậm nhất ngày 24/01, trước ngày 25/01 bắt đầu tuần 5.
Không được báo một phương án chỉ có hai thao tác là đáp ứng yêu cầu.

Khi chỉ có mã lỗi, 1/3 lượt vượt giới hạn lịch sử sau khi gọi thêm
Work Intelligence. Sau khi bổ sung số việc, hạn cuối, ngày bắt đầu tuần
đích và kết thúc tra cứu khi có kết quả kết hợp, cả ba lượt trả đúng
xung đột ngày và không tạo thẻ. Thời gian giao diện ghi nhận lần lượt
15,08 giây, 13,55 giây và 14,54 giây. Cả ba câu trả lời vẫn gợi ý xem xét riêng
hoặc thay đổi điều kiện ở lượt sau. Ca có lời giải được kiểm tra bằng
PostgreSQL với bản chia cố định, chưa kiểm tra qua model trên giao diện.

## T57.7 · Giao diện mô phỏng trong chat

Giao diện được ghép từ kết quả có cấu trúc của Assignment. Khi tải lại
hội thoại với `include_reassignments=true`, backend kiểm tra quyền, chủ
hội thoại và trạng thái lượt chạy trước khi tạo dữ liệu hiển thị. Chat
giữ `team_comparison` cho các phương án nguyên việc và `split_preview`
cho một việc. Trường tùy chọn `workload_view` bổ sung bốn dạng kết quả.

| Dạng | Nội dung kiểm tra |
| --- | --- |
| `strategies` | Chỉ liệt kê phương thức có phương án, theo thứ tự xếp hạng đã lưu. |
| `combined` | Hiện cùng lúc đổi người, dời tuần và chia việc. Mỗi người có một dòng cho mỗi tuần bị ảnh hưởng. |
| `batch` | Mở từng việc gốc để xem các phần, người nhận, sản phẩm và thứ tự phụ thuộc. Tải là kết quả chung. |
| `deadline` | Khi tất cả việc đến hạn trước tuần đích, hiện số việc, hạn muộn nhất và ngày bắt đầu tuần đích. |

Chọn phương án trong bảng chỉ chuyển nội dung xem chi tiết. Thẻ duyệt
nếu có vẫn gắn với đề xuất do backend xác nhận. Giao diện mô phỏng không
thể thay đổi thẻ hoặc gửi quyết định. Khi `workload_view` sai cấu trúc,
chat bỏ qua phần này và giữ câu trả lời.

Từ thư mục frontend, chạy `pnpm test src/features/assistant --maxWorkers=2`
và `pnpm typecheck`. Từ backend, chạy `uv run pytest -q tests/test_load_ranking.py`
và ca PostgreSQL `split_combined` ở trên. Để kiểm tra giao diện thủ công,
mở lại các hội thoại tuần 4 và 5 ở màn hình rộng và hẹp. Đổi phương án
bằng bàn phím, mở chi tiết và kiểm tra số giờ dư bằng công suất trừ tải
sau mô phỏng. Không cộng số việc giữa các phương án.

## T57.8 · Chọn và duyệt một phương án trong chat

Chạy migration `0069_workload_reviews` trước khi mở giao diện. Chọn một
dòng để xem chi tiết, sau đó bấm **Xem trước phương án** để mở thẻ.
Hoặc ngay sau bảng mô phỏng, nhắn “Chọn phương án 2 trong bảng cân bằng tải
tuần 4 của Hải Đăng Logistics, chuẩn bị để tôi duyệt”. Với lời nhắn, cả
Orchestrator và Assignment phải nhận diện yêu cầu duyệt. Backend đối chiếu
dự án, phiên bản và tin nhắn liền trước. Nếu đã chuyển chủ đề, hãy quay
lại bảng gốc để chọn trực tiếp.

Thẻ nằm ở tin nhắn chứa bảng gốc. Kiểm tra số phương án, từng việc, người
nhận, tuần, hạn giao, các phần việc và tải trước – sau. Chỉ **Duyệt toàn bộ**
mới ghi thay đổi. **Từ chối** đóng thẻ. **Điều chỉnh** mở nội dung nháp
để người quản lý bổ sung yêu cầu. Mỗi lượt mô phỏng chỉ có một thẻ đang
chờ hoặc đã áp dụng. Với thẻ hết hạn hoặc dữ liệu đã thay đổi, mô phỏng lại.

Kiểm thử trên cơ sở dữ liệu PostgreSQL riêng đã cập nhật schema.

- Trong `backend`, chạy `RUN_POSTGRES_INTEGRATION=1 uv run pytest -q tests/test_week_move_approval_integration.py tests/test_load_ranking.py`.
  Ca `team_second` kiểm tra lời nhắn và nút bấm trả về cùng thẻ, từ chối
  sai dự án, sai người, sai số phương án và chỉ ghi các việc của phương án 2.
  Các ca `split_combined` kiểm tra dữ liệu cũ, duyệt đồng thời và hoàn tác
  khi tạo việc con thất bại.
- Trong `ai`, chạy `uv run pytest -q src/work_management_ai/agents/assignment/tests src/work_management_ai/agents/orchestrator/tests`.
- Trong `frontend`, chạy `pnpm test src/features/assistant --maxWorkers=1`
  và `pnpm typecheck`. Tải lại hội thoại trước khi duyệt để kiểm tra thẻ
  đã lưu. Khi mô phỏng lỗi mạng, giao diện phải yêu cầu kiểm tra lại kết quả.

## T57.9 · Đánh giá từ chat đến dữ liệu đã ghi

Xem [kết quả ngày 02/01/2027](results-2027-01-02.md). Script
[live.cjs](live.cjs) gửi câu hỏi tiếng Việt qua Playwright, gọi model của
ứng dụng và mở hội thoại mới cho từng ca. Riêng `team` gửi thêm một lượt
chọn phương án 2 trong cùng hội thoại. Script dừng trước khi phê duyệt.
Cần tài khoản quản lý demo qua `DEMO_EMAIL` và `DEMO_PASSWORD`.
Chạy frontend trên localhost:3000, API và worker trên cùng một bản sao
PostgreSQL độc lập, namespace Redis riêng. Đặt `TEST_API_PORT` bằng cổng
API của bản sao. Không dùng dữ liệu thật cho bước duyệt.

### Dữ liệu và các bước chạy lại

1. Dùng bộ demo Hải Đăng Logistics tháng 1/2027, schema 0069, ngày hệ thống
   trước tuần 4. Tuần 4 có 8 việc chưa bắt đầu, cùng hạn 24/01, đều do
   Quân phụ trách (64/40 giờ). Trang còn trống 36 giờ. Tuần 5 Quân có
   34 + 14 giờ, Trang có 28 giờ. Từ thư mục frontend chạy
   `node ../ai/evaluations/t57/live.cjs team split deadline`.
2. Đối chiếu thẻ ở bảng gốc với đúng hàng 2. Chỉ trên bản sao, bấm
   **Duyệt toàn bộ**, tải lại và kiểm tra từng việc trong PostgreSQL.
   Cần giữ nguyên tuần, hạn và giờ của cả 8 việc. Chỉ 4 việc đã chọn
   thay đổi người nhận và tăng phiên bản một lần. Khôi phục dữ liệu
   tuần 4 ban đầu trước khi thử các ca sau.
3. Giảm ước lượng “Chuyển cụm lưu trữ sang vùng mới” từ 34 xuống 14 giờ
   để Quân có 28/40 giờ ở tuần 5. Đặt hạn “Đồng bộ tồn kho” là 27/01.
   Bổ sung mô tả “Gộp tuyến trùng” có hai tệp Bắc và Nam độc lập, mỗi
   tệp cần 4 giờ để bàn giao bảng tuyến sạch. Chạy
   `node ../ai/evaluations/t57/live.cjs move combined`.
4. Với `move`, kiểm tra các dòng `trials` bằng [metrics.sql](metrics.sql).
   Kiểm tra bảng dời tuần của Planning. Từng việc phải vượt qua kiểm tra
   hạn và phụ thuộc, giảm quá tải và không tạo quá tải mới ở tuần đích.
   Thử thêm hạn 31/01, ngày cuối tuần 5, để phân biệt `CLEAR` với
   `WITHIN_WEEK`. Với `combined`, kiểm tra từng phần việc, giờ ở hai
   tuần và cảnh báo cần xác minh lịch ngày. Nếu duyệt, so sánh từng
   thay đổi với thẻ đã lưu, loại việc cha khi cộng giờ, rồi tải lại.
5. Từ thư mục backend với database kiểm thử đã migration, chạy
   `RUN_POSTGRES_INTEGRATION=1 uv run pytest -q tests/test_{week_move_approval_integration,workload_simulation_integration,dependency_chain,workload_simulation,combined_balance,multi_split,load_ranking,team_balance}.py`.
   Bộ này bao gồm thu hồi quyền, mất kỹ năng, chuỗi phụ thuộc, thay đổi
   công suất, duyệt trùng và hoàn tác khi tạo việc con thất bại.

Script kiểm tra dữ liệu có cấu trúc và giao diện. Đọc riêng câu trả lời
để phát hiện kết luận sai hoặc gợi ý bỏ ràng buộc. Truy vấn
`psql -v conversation_id=<UUID> -f ai/evaluations/t57/metrics.sql` bằng tài
khoản có quyền trên bản sao. Kiểm tra số lượt đã quyết toán trước khi
cộng token. Chi phí cần lấy từ trường `usage.cost` của nhà cung cấp.

## T57.10.1 · Hạn giao trong tuần đích

Từ thư mục `ai`, chạy
`uv run --locked pytest -q src/work_management_ai/agents/planning/tests/test_adaptive_harness.py -k mixed_deadlines`.
Ca này kiểm tra bản tóm tắt Planning bằng tiếng Việt và tiếng Anh khi hai
việc cùng giảm tải 8 giờ nhưng có hạn khác nhau. Với tuần 25–31/01/2027,
dời việc hạn 24/01 sẽ trễ. Hạn 27/01 nằm trong tuần đích và cần xác minh
ngày hoàn thành. Cả hai đều chưa đủ điều kiện để Planning khuyến nghị.

Khi chạy lại ca `move` ở bước 3, đối chiếu cả phần kết luận cuối của chat
với từng việc trong `trials`. Nếu có `WITHIN_WEEK`, câu trả lời phải nêu
nhu cầu kiểm tra lịch ngày, tránh kết luận mọi việc đều có hạn trước tuần
đích. Kiểm thử bản tóm tắt không đánh giá được lời đáp cuối của model.

## T57.10.2 · Phân biệt tải, tiến độ và trạng thái duyệt

Chạy hai lần ca `split` trên bộ dữ liệu ở bước 1. Đối chiếu trạng thái
việc “Kiểm thử API định tuyến” trong PostgreSQL với phần giải thích.
28 giờ được giao cho Trang không cho biết đã bắt đầu. Sau mô phỏng,
40/40 và 36/36 là hết dự phòng, không quá tải. Chưa có dữ liệu lịch ngày
thì không khẳng định chắc chắn đúng hạn. Không báo đã ghi khi mới mô phỏng
hoặc đang chờ duyệt. Kiểm tra hướng dẫn cho từng nguồn bằng
`uv run --locked pytest -q src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py -k workload_evidence_limits`
từ thư mục `ai`.

## T57.10.3 · Bảng mô phỏng dời tuần

Bật `include_week_moves` để đọc `schedule_preview` trong hội thoại của
người quản lý. Mỗi phương án có tải của các tuần bị ảnh hưởng, hạn giao
và kiểm tra phụ thuộc riêng. Với mô phỏng đích danh thiếu công suất hoặc
ước lượng, giữ câu trả lời bằng chữ. Chạy ca `move` ở bước 3 và 4, mở từng
phương án rồi tải lại ở chiều rộng 375 px. Kiểm tra 64 → 56 và 28 → 36 giờ.
Khi một việc đạt điều kiện, **Soạn yêu cầu duyệt** điền tin nhắn để người
dùng xem trước. Chỉ khi gửi thì hệ thống mới kiểm tra lại để lập thẻ.

## T57.10.4 · Đo số vòng mô phỏng

Chạy lại ca `move` với hạn 27/01 và cùng model trước và sau thay đổi.
Nếu dữ liệu đầy đủ, tất cả lần kiểm tra cùng ngày bắt đầu tuần đích và
chỉ còn một việc chưa bị loại theo ngày bắt đầu, Planning có thể dừng
khi đã mô phỏng riêng việc đó. Mọi tổ hợp khác đều chứa ít nhất một
việc có hạn trước tuần đích. Không đánh dấu các tổ hợp đó là đã thử.
Khi có nhiều việc có thể dời hoặc chưa rõ ngày bắt đầu, vẫn xét vòng
tiếp theo trong giới hạn hiện hành.

Đối chiếu số lượt gọi và số token bằng `metrics.sql`. Khi nội dung
`public_summary` trùng hoàn toàn với `summary`, lịch sử gửi cho model
chỉ cần một bản. Bản ghi gốc và kết quả từng phương án vẫn được giữ.

## T57.10.5 · Kiểm thử hồi quy

Xem [kết quả và các ca chưa đạt](regression-2027-01-02.md). Chạy lại
các bước T57.9 với cùng model ở hai phía khi đo hiệu năng. Ghi riêng
ca `team` và lượt `select` trong cùng hội thoại. Khi thiếu dữ liệu
trong phản hồi API, dùng mã hội thoại trong thông báo lỗi để kiểm tra
trạng thái lượt, chuyên viên đã chạy và thẻ đã tạo bằng `metrics.sql`.
Nếu API đủ dữ liệu, kiểm tra bảng trong trình duyệt. Với `combined`,
script mở chi tiết dời tuần và kiểm tra cảnh báo lịch ngày.

## T57.10.6 · Đối chiếu phần chữ và số lần gọi model

Chạy lại quy trình T57.9 trên bản sao riêng. Với ca chia ba miền,
`live.cjs` đối chiếu tên, tuần và số giờ của cả hai người hết dự phòng
trong khối văn bản đã lưu. Với ca kết hợp và dời tuần, kiểm tra thêm
cảnh báo lịch từng ngày cùng hạn 27/01 trong phần chữ. Chạy đối chứng
hạn 31/01 cho ca dời tuần. Đọc cả phần giải thích tự do để phát hiện
mâu thuẫn với các số liệu đã kiểm tra.

Trong `metrics.sql`, cột `input_by_request` ghi token vào theo thời điểm
bắt đầu từng lần gọi. Đối chiếu với log worker khi xác định vai trò từng
lần gọi. Không cộng lượt đặt tiêu đề ngoài orchestration. Kiểm tra
`model_requests = settled_requests` và không có phần tử trống trước khi
so sánh. Xem [kết quả T57.10.6](regression-2027-01-02-t57-10-6.md).

Từ thư mục `ai`, chạy lại các ca quyết định bằng dữ liệu cố định.

```sh
uv run --locked pytest -q src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py tests/runtime/test_tool_loop_history.py -k 'workload or balance_history or planning_summary'
```

Từ thư mục `backend`, chạy thêm `uv run --locked pytest -q tests/test_assistant_assignment_tools.py tests/test_combined_balance.py`.
Kiểm tra cả yêu cầu gán trực tiếp và yêu cầu chuẩn bị thẻ từ bảng trước.

## T57.10.7 · Đo từng yêu cầu và kiểm tra hai mốc hạn

Dùng PostgreSQL riêng với múi giờ UTC, Redis riêng và dữ liệu T57.9.
Cấu hình API và worker dùng cùng model qua codex-proxy. Để đo, chạy một
worker từ thư mục `backend` với các biến kết nối đã trỏ vào môi trường thử.

```sh
PYTHONPATH=. uv run --locked --env-file ../.env python ../ai/evaluations/t57/profile_worker.py
```

Các dòng JSON `estimated_tokens` chỉ đếm kích thước JSON theo vai trò,
danh mục công cụ và schema bằng `o200k_base`. Đối chiếu `started` với
truy vấn thứ ba của `metrics.sql` khi chạy tuần tự. Bỏ yêu cầu tạo tiêu đề.
Dùng số đã quyết toán để tính tổng. Truy vấn cuối liệt kê sự kiện công cụ
và mã lỗi khi cần phân biệt lỗi chuyển giao với lỗi hiển thị.

Từ `frontend`, chạy ba lần từng nhóm. Mỗi lần chạy `team` tự gửi thêm
lượt chọn số 2. Lần lượt dùng dữ liệu gốc, bản đã giảm tải tuần 5 và
đặt hạn 27/01, sau đó đổi hạn thành 31/01 như quy trình T57.9.
`TEST_DUE` chỉ kiểm tra ngày mong đợi, không thay đổi dữ liệu.

```sh
node ../ai/evaluations/t57/live.cjs team split deadline
TEST_DUE=2027-01-27 node ../ai/evaluations/t57/live.cjs move combined
TEST_DUE=2027-01-31 node ../ai/evaluations/t57/live.cjs move combined
```

Nếu một ca thất bại, chạy tiếp các ca còn lại riêng và giữ cả lỗi trong
[báo cáo](regression-2027-01-02-t57-10-7.md). Không bấm duyệt.

Để kiểm tra lại bảng từ hội thoại đã lưu, chạy API và frontend trên
cùng bản demo, đặt `API_ORIGIN` của frontend trỏ tới API đó và dùng
cùng thông tin đăng nhập như khi chạy trực tiếp. Từ `frontend` dùng
`--replay move` hoặc `--replay combined` với một hay nhiều UUID.
Chỉ dùng hội thoại có lượt cuối là ca cần kiểm tra.

```sh
TEST_DUE=2027-01-31 node ../ai/evaluations/t57/live.cjs --replay combined "$CONVERSATION_ID"
```

Chế độ này đọc lại tin nhắn, không gửi yêu cầu mô phỏng mới. Loại
các dòng `replay: true` khỏi phép đo độ trễ model. Dòng JSON chỉ xuất
sau khi các kiểm tra đã qua.

## T57.10 · Dừng mô phỏng khi mọi việc đều có hạn trước tuần đích

Sau lần thử đầu, Planning có thể dừng nếu dữ liệu đầy đủ, mọi hạn đều
đứng trước ngày bắt đầu tuần đích và các kiểm tra đều trả về `LATE`
cho cùng ngày bắt đầu. Câu trả lời nêu rõ việc dời lịch sẽ gây trễ hạn.
Quy tắc này không áp dụng khi thiếu hạn, thiếu kiểm tra hoặc có hạn
đúng ngày đầu tuần. Không thay đổi điều kiện tạo thẻ duyệt.

Trong ca `all_late`, hai việc đều có hạn 03/01/2027, tuần đích bắt đầu
04/01. Trước khi sửa, Planning dùng 3 lượt model và 3 lần gọi công cụ
rồi báo hết lượt thử. Sau khi sửa, mỗi loại còn 2 lần, không đề xuất
dời việc. Đây là số đếm trong kiểm thử với model giả lập. Chưa đo lại
độ trễ và chi phí trên model thật.

Chạy từ thư mục `ai` bằng lệnh sau.

```sh
.venv/bin/python -m pytest -q src/work_management_ai/agents/planning/tests/test_adaptive_harness.py -k 'all_late or mixed_deadlines'
```

## T57.11 · Kiểm tra bố cục theo yêu cầu

Dùng cấu hình T57.10.7 trên bản sao riêng. Khởi động lại cả API và worker
sau khi sửa schema hoặc prompt để hai tiến trình dùng cùng phiên bản.
Trong thư mục `frontend`, chạy từng lệnh ít nhất hai lần. Giữ các lượt
thất bại. Đặt hạn Đồng bộ tồn kho thành 31/01 như T57.9, dùng dữ liệu
tuần 4 còn quá tải 24 giờ. Mỗi lệnh gửi một tin, không bấm duyệt.

```sh
TEST_LAYOUT=ranked node ../ai/evaluations/t57/live.cjs team
TEST_DUE=2027-01-31 TEST_LAYOUT=visual node ../ai/evaluations/t57/live.cjs combined
TEST_DUE=2027-01-31 TEST_LAYOUT=table node ../ai/evaluations/t57/live.cjs move
TEST_DUE=2027-01-31 TEST_LAYOUT=timeline node ../ai/evaluations/t57/live.cjs move
```

`ranked` kiểm tra đề xuất, bảng so sánh và biểu đồ, rồi chọn hàng 2
trong trình duyệt. `visual` kiểm tra chỉ số trước biểu đồ. `table` đối
chiếu tên, tuần, thứ tự cột và số giờ với dữ liệu API. `timeline` kiểm
tra trục tuần trước biểu đồ. Các kiểm tra nghiệp vụ của T57.10.7 vẫn chạy.
Dòng có `layout` ghi nhận dữ liệu quan sát được. Chỉ dòng có
`rendered: true` mới xác nhận vượt qua các kiểm tra.

Mở lại bản đã lưu bằng cùng `TEST_LAYOUT` và `--replay` trước tên ca,
kèm UUID sau tên ca. Trình duyệt kiểm tra thêm chiều rộng panel ở 390 px.
Không dùng thời gian mở lại khi so sánh độ trễ. Dùng `metrics.sql` cho
từng hội thoại, bỏ yêu cầu đặt tiêu đề. Đối chiếu với các lượt cùng
nghiệp vụ và cùng hạn trước khi thêm schema. Xem [báo cáo](t57-11.md).

[Xem thử Generic UI trên desktop và kết quả đo GUI.0–7](generic-ui.md)
