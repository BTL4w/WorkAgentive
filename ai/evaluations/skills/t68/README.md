# T6.8 · Evidence Set ở 10, 50, 100 và 500 task

Ngày 24/12/2026, Asia/Ho_Chi_Minh. Mốc Git `710598b` cùng các thay đổi cục bộ có sẵn về Work, delegation và phục hồi `single_decision`. Dùng mã T6.8 vì Git đã dùng T6.6 và T6.7 cho hai bản sửa. Không bật bàn giao agent song song.

## 1. Đọc danh sách theo trang

[Kiểm thử](../../../tests/runtime/test_evidence_set_scale.py) cấp lần lượt các trang tổng hợp có cấu trúc giống task trong dự án. Mỗi task có cùng độ dài tiêu đề và mô tả, cùng trạng thái TO_DO. Giả định thuận lợi nhất là Work 1.7 chỉ dùng ngân sách tool để đọc danh sách, không tốn lượt tìm kiếm hay xác minh khác. Đường đo bắt đầu từ `WorkInvestigation.observe`, chạy bộ chọn bản ghi dự phòng, kiểm tra kích thước kết quả V2, ghi nhật ký trong bộ nhớ và đọc lại bằng `RunEvidenceStore`. Đây là phép đo giới hạn công bố, không mô phỏng quyết định của model.

| Task | Mỗi trang | Trang đã đọc | Task đã đọc | Chưa đọc | Đã đọc nhưng bị lược | Công bố | Byte đầu ra V2 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 10 | 1 | 10 | 0 | 0 | 10 | 8.512 |
| 10 | 20 | 1 | 10 | 0 | 0 | 10 | 8.512 |
| 50 | 10 | 5 | 50 | 0 | 9 | 41 | 32.120 |
| 50 | 20 | 3 | 50 | 0 | 8 | 42 | 32.340 |
| 100 | 10 | 10 | 100 | 0 | 60 | 40 | 32.668 |
| 100 | 20 | 5 | 100 | 0 | 59 | 41 | 32.122 |
| 500 | 10 | 24 | 240 | 260 | 205 | 35 | 32.615 |
| 500 | 20 | 24 | 480 | 20 | 445 | 35 | 32.616 |

**Đọc hết các trang chưa đảm bảo bàn giao đủ các task.** Mỗi kết quả [Work](../../../src/work_management_ai/agents/work_intelligence/contracts.py) có tối đa 64 bản ghi và 24 mục theo dõi trang. [Trần 32.768 byte](../../../src/work_management_ai/runtime/tool_pipeline.py) tính cả tham chiếu và thông tin phân trang. Với mẫu này, giới hạn byte có hiệu lực trước trần 64. Con số 35 phụ thuộc kích thước bản ghi. Ở 500 task, [trang tối đa 20](../../../src/work_management_ai/tools/work/read_project_tasks/contracts.py) cần 25 lần đọc, vượt 24 lần gọi của manifest. Trong một run thật, ngân sách được cấp có thể thấp hơn.

Ở 500 task và 20 task/trang, SUMMARY chiếm 6.914 byte, COMPACT 19.443 byte, DETAIL 22.452 byte. Cả ba mức giữ cùng thông tin trang. DETAIL trả lại 35 task đã công bố. Kiểm thử đối chiếu từng reference, xác nhận Risk chỉ chọn được task đã công bố. Task bị lược cần đọc lại từ nguồn nếu phải sử dụng. Không dùng tỷ lệ công bố để suy ra độ phủ điểm Risk.

[CSV ngoại tuyến](offline.csv) ghi trung vị 10 lần truy xuất sau một lần làm nóng mỗi mức. Thời gian gồm tải và kiểm tra lại tập trong bộ nhớ, loại trừ mã hóa JSON đầu ra, PostgreSQL và mạng. Dùng quyền giả lập cho phép đọc. Thời gian phụ thuộc tải máy. Không suy ra mức tiết kiệm token từ số byte.

## 2. Live Work → Risk

Trên bốn bản sao PostgreSQL riêng ở migration `0064_work_goal_recovery`, giữ nguyên 10 task Sao Mai Checkout, 11 quan hệ, 2 blocker và dữ liệu Risk gốc. [SQL tạo mẫu](scale.sql) thêm task đối soát, không thêm đánh giá, blocker hay cạnh cho task mới. Chỉ thay đổi số task trong dự án. Mỗi quy mô chạy ba hội thoại mới đồng thời qua ASGI và worker với namespace Redis riêng. Chạy các quy mô lần lượt từ nhỏ đến lớn, cùng câu hỏi trong [đợt DSML](../work-risk-native-dsml-20261224.md).

> Trong dự án Sao Mai Checkout, hãy nhờ Work xác định công việc Kích hoạt sandbox ngân hàng trong danh sách task và đọc đánh giá Risk đã lưu của công việc đó. Sau đó nhờ chuyên gia Risk giải thích đánh giá cho đúng công việc bằng cách dùng lại tập bằng chứng của Work. Nêu giới hạn về độ mới và không thay đổi dữ liệu.

Cấu hình `work-investigation-v4`, OpenRouter `deepseek/deepseek-v4.1-flash-1214`, endpoint `primalabs/mxfp4`, ZDR, không chuyển provider, không streaming. Chặn yêu cầu nếu tổng chi phí ghi nhận trong nhóm cộng dự phòng 0,055 USD mỗi request đang gửi vượt 0,25 USD. Không biết chi phí của các request thiếu biên nhận tính phí.

[SQL đối chiếu](measure.sql) kiểm tra Risk hoàn thành, ID tập thuộc lần Work đã hoàn tất trước đó trong cùng run, đúng task, phiên bản, fingerprint và kết quả đọc STALE. Chấm riêng câu trả lời cuối và việc dùng lại tập. Cột `repeated_inputs` đếm các lần lặp cùng tool và đối số sau khi loại lượt kiểm tra fingerprint. Chỉ số này không phát hiện mọi trường hợp hai truy vấn khác nhau trả về dữ liệu chồng lấn.

| Task | Tìm đúng | Tạo tập Work | Risk hoàn tất | Có câu trả lời | Đạt cả tái sử dụng và câu trả lời | Trung vị giây | Token vào / ra | USD ghi nhận |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 3/3 | 2/3 | 2/3 | 1/3 | 1/3 | 59,83 | 227.412 / 17.767 | 0,006233 |
| 50 | 3/3 | 2/3 | 0/3 | 0/3 | 0/3 | 39,20 | 136.289 / 12.391 | 0,003761 |
| 100 | 3/3 | 3/3 | 2/3 | 2/3 | 2/3 | 52,98 | 194.511 / 17.626 | 0,005425 |
| 500 | 3/3 | 2/3 | 2/3 | 2/3 | 1/3 | 48,47 | 190.077 / 15.141 | 0,005058 |
| Tổng | 12/12 | 9/12 | 6/12 | 5/12 | 4/12 | 47,54 | 748.289 / 62.925 | 0,020477 |

[CSV từng run](live.csv) ghi thời gian từ lúc tạo orchestration run tới khi kết thúc, gồm cả lỗi. Token và USD là tổng theo nhóm. Ghép 91 phản hồi HTTP 200 với sổ token bằng toàn bộ cặp token vào và ra của từng run, mỗi run khớp duy nhất một nhóm request. Request lớn nhất có 19.362 token vào. Các cột max là giá trị lớn nhất ghi nhận riêng từng chỉ số, không cộng các đỉnh ở các bước khác nhau.

- Bốn lượt `7368668c`, `84588e73`, `b195f173`, `a2d19bf8` đạt cả kiểm tra nguồn và diễn giải đúng giới hạn STALE. Lượt `a21bd359` cũng trả lời đúng task và trạng thái, nhưng Work dừng ở `REQUESTED_HANDOFF`. Risk nhận một tham chiếu riêng và đọc lại cùng task, không dùng `evidence_set_ref`.
- Năm lượt `MODEL_UNAVAILABLE` đều bắt đầu bằng nhóm lệnh ngoài phạm vi được phép. Mười request phục hồi `single_decision` nhận HTTP 400, không có số liệu tính phí. Chưa xác định được nguyên nhân nhà cung cấp từ thông báo này. Lượt `4745fd62` vượt giới hạn số lệnh rồi dừng tại `TOOL_BATCH_REQUIRES_READS` sau khi sửa.
- Ở `5c77eca4`, Risk đã hoàn tất nhưng lịch sử hiện tại cần 31.179 byte, vượt 26.012 byte còn lại cho lịch sử sau khi tính prompt và schema. Lượt này dừng ở `HISTORY_LIMIT` ngay trên dự án 10 task. Không có lượt `BUDGET_EXHAUSTED`.
- Cả 58 lời gọi trong `tool_invocations` đều chỉ đọc và thành công. Có 24 lượt kèm fingerprint và một lần lặp đầu vào ngoài nhóm này. Dấu vân tay dự án, task, quan hệ, blocker và đánh giá Risk khớp trước và sau từng nhóm.

**Giới hạn suy luận.** Chỉ một trong 12 lượt gọi `work.read_project_tasks`. Cả 12 đều dùng tìm kiếm theo tên và tìm được đúng một task. Ba lần mỗi cỡ, thứ tự cố định và nhiều lần dừng sớm không đủ để kết luận tăng số task làm tăng tỷ lệ lỗi, giảm chi phí hay tăng tốc. Không dùng kết quả truy vấn một task để tuyên bố đã đọc cả dự án.

## 3. Tái lập và bước tiếp theo

Từ gốc repo, dùng môi trường AI đã đồng bộ. Dòng T6.8 trong đầu ra cung cấp các trường của CSV ngoại tuyến.

```bash
(cd ai && .venv/bin/python -m pytest -qs tests/runtime/test_evidence_set_scale.py)
(cd ai && .venv/bin/python -m pytest -q tests/runtime/test_evidence_set_scale.py tests/runtime/test_evidence_sets.py tests/runtime/test_delegate_agent_v2.py tests/test_work_live.py -m 'not live_provider')
```

Đợt này đạt 210 test, gồm 8 tổ hợp kích thước và phân trang. Ruff, kiểm tra định dạng và Pyright đạt trên file test mới.

Để lặp phép đo live, dùng bản sao demo có dữ liệu gốc và ID trong SQL, đặt tên theo mẫu `t68_<mã>_<số task>`, mỗi cỡ một bản sao mới. Trỏ API, worker và Redis về môi trường thử nghiệm riêng. Chạy SQL chuẩn bị trước khi tạo hội thoại, sau đó gửi câu hỏi trên với tài khoản quản lý demo qua API hội thoại và xử lý bằng worker. Lấy UUID đầy đủ từ phản hồi tạo lượt. Các lệnh sau dùng biến môi trường kết nối PostgreSQL thử nghiệm, thực hiện từ thư mục báo cáo.

```bash
psql -X -v ON_ERROR_STOP=1 -f scale.sql
# Sau khi worker hoàn tất từng lượt
psql -X -v ON_ERROR_STOP=1 -v run_id="$RUN_ID" -f measure.sql
```

Phép đo SQL lấy các cột đến `output_tokens`. Các cột còn lại cần biên nhận HTTP và sự kiện `observe_history` của lần chạy. Bộ kích hoạt live cục bộ và thông tin đăng nhập không được đưa vào repo. Đợt đo dùng bản sao có đánh giá STALE và không có điểm. Dữ liệu khác ngày có thể cho kết quả khác.

Ưu tiên kiểm tra đường phục hồi HTTP 400 bằng cùng payload đã khử dữ liệu nhạy cảm. Khi làm T7, đo riêng số task nhìn thấy, số task được đọc, số task được công bố và số đánh giá READY còn hiệu lực. Nếu cần tổng hợp toàn dự án, đo phương án phân trang hoặc tổng hợp tại dịch vụ trước khi tăng giới hạn.
