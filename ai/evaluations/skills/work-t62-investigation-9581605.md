# T6.2 · Điều tra hai lần thất bại của ca 8

Ngày 23/12/2026, commit `9581605`. Nguồn gồm [báo cáo live](work-t62-live-9581605.md), nhật ký PostgreSQL trên bản sao `wa_t62_9581605` và log HTTP đã lọc. Điều tra ngoại tuyến, không gọi thêm provider.

## Kết luận

Hai run cùng dừng vì đầu ra cuối chứa dấu mở DSML, sau khi dùng hết 8 lượt Orchestrator. Chỉ `c61317aa` dùng mã tập. Không thể quy lỗi chung cho Evidence Set. Riêng lần bàn giao bằng mã tập có bằng chứng rõ về nhầm loại ID trong mục tiêu. Đã tái hiện cơ chế gây lỗi nhưng không có đối số gốc của những lệnh bị chặn để chứng minh từng UUID model đã dùng.

## Dòng thực thi

| Run | Work lần 1 | Work lần 2 | Work lần 3 | Trước đầu ra cuối |
|---|---|---|---|---|
| `1deeeabc` | 5 lượt đọc, NO_PROGRESS | 6 lượt đọc, WORK_EVIDENCE_INCOMPLETE, WORK_SOURCE_UNVERIFIED | 4 lượt đọc, 13 nguồn được xác minh | Hỏi khả năng của Work, Risk và Planning |
| `c61317aa` | 4 lượt đọc, NO_PROGRESS | 2 lượt đọc, 12 nguồn được xác minh | Nhận 12 nguồn, không thực thi lượt đọc nào, NO_PROGRESS | Đọc bối cảnh dự án rồi hỏi khả năng của Work |

### Vì sao đọc lặp

Cả hai lần giao đầu đã đọc danh sách 10 task, blocker và 11 cạnh phụ thuộc. Ở `1deeeabc`, truy vấn tìm task theo tiêu đề “demo” không có kết quả. Lệnh đọc trang 2 với kích thước 1 trả lại một task đã đọc ở trang 1 kích thước 20. Ở `c61317aa`, sau lượt đọc dự án, hai nhóm đề xuất tiếp theo mang đánh giá NO_GAIN. Không có thêm lượt thực thi trong hai nhóm này.

[Work](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) kiểm tra tiến triển theo nguồn và phạm vi mới trong `_finish_reads`. Hai nhóm liên tiếp không tiến triển có thể dừng điều tra. Nhánh `fallback` của Work live không công bố dữ liệu thô từ NO_PROGRESS. Lần giao tiếp theo vì thế chưa có tập hợp lệ để dùng lại. Hai run này chiếm 9/14 lượt đọc lặp giữa các lần giao Work của cả đợt. Cả 9 đều xảy ra trước lần dùng mã tập trong run tương ứng hoặc trong run không dùng mã tập.

### Lần giao có mã tập

Trong `c61317aa`, lần đề xuất đầu trộn mã tập với 10 mã riêng. Hợp đồng từ chối trước khi thực thi. Lần sửa dùng duy nhất mã tập. Sự kiện `tool.requested` số 16 trỏ đúng lần gọi đã hoàn tất ở sự kiện 14. Bảng `agent_handoffs` ghi 10 TASK và 2 BLOCKER. Không có dấu hiệu mất nguồn lúc phân giải tập.

Mục tiêu do Orchestrator soạn chứa bốn UUID. Cả bốn khớp `reference_id` của đúng task, không khớp `resource_id`. Bảng dưới chỉ ghi tiền tố.

| Task | Trong mục tiêu | ID cần truyền vào task_id |
|---|---|---|
| Triển khai thử | `0f0dce43` | `16a121b4` |
| Nghiệm thu | `25723b09` | `ad8d5e25` |
| Sandbox | `f6465082` | `fbf5c146` |
| Callback | `de3552c2` | `64431ab2` |

[WorkEvidenceProjection](../../src/work_management_ai/agents/orchestrator/work_projection.py) cung cấp cả hai ID cho Orchestrator. Với tập đã xác minh, Work nhận loại đối tượng, ID tài nguyên và phiên bản, không có ánh xạ từ ID tham chiếu hoặc tên task. `target_in_scope` đối chiếu `task_id` với ID tài nguyên. Nếu model chép ID trong mục tiêu, `execute_tool` trả WORK_CONTEXT_CHANGED trước khi gọi backend.

### Phát lại có đối chứng

Ghép số token vào và ra trong `skill_decisions.requests` với log HTTP. Mỗi cặp khớp duy nhất một phản hồi trong mẫu. Work `49e709ab` có 2 phản hồi model, mỗi phản hồi đề xuất 2 lệnh `work.read_dependency_graph` với START. Log không giữ hướng, trang hay ID của từng đề xuất. Không có bản ghi thực thi nào ở `tool_invocations` cho Work này.

Dùng Work 1.7, mục tiêu gốc và 12 tham chiếu của lần giao thứ ba. Dựng `OrchidReads` từ các bản ghi tool trên bản sao, giữ fingerprint của nguồn cùng ID và phiên bản. Dùng MockModelGateway với hai nhóm theo thứ tự bốn task trong bảng, UPSTREAM, trang 1, độ sâu 6, giới hạn 5. Đây là đối chứng tổng hợp, không phải bản ghi nguyên văn các đối số live.

| Đối chứng | Lượt đọc chạy | Kết quả |
|---|---:|---|
| ID tham chiếu, START ở cả hai nhóm | 0 | 4 lần WORK_CONTEXT_CHANGED rồi NO_PROGRESS |
| ID tài nguyên, giữ START ở cả hai nhóm | 2 | Nhóm đầu chạy, nhóm sau phải sửa đánh giá vì đã có tiến triển. Bước kết luận giả lập trả WORK_INVESTIGATION_VERIFIED |
| ID tài nguyên, nhóm sau dùng ADVANCED và R1.1 | 4 | WORK_INVESTIGATION_VERIFIED |
| ID ngoài tập, START ở cả hai nhóm | 0 | Cùng triệu chứng như ID tham chiếu |

Đối chứng cuối cho thấy riêng NO_PROGRESS không đủ xác định nguyên nhân. Không có căn cứ để nới kiểm tra quyền hoặc tự động dùng ID bất kỳ ngoài tập.

## Lỗi cuối ở Orchestrator

Các run dùng lần lượt 19/24 và 16/24 lượt model toàn run, nhưng cả hai đã dùng 8/8 lượt gốc. [Runner](../../src/work_management_ai/agents/orchestrator/runner.py) gỡ công cụ khi chỉ còn lượt tổng hợp. HTTP trả 200 với `finish_reason=stop` cho cả hai đầu ra cuối. [Gateway](../../src/work_management_ai/model_gateway/chat_completions_tools.py) chặn dấu mở DSML trong văn bản hiển thị. Không còn lượt gốc cho `_can_repair`. Mã lỗi đầu tiên của `c61317aa` là TOOL_ARGUMENTS_INVALID, khác với lỗi cuối. Không có nội dung thô để kết luận lý do provider phát sinh DSML.

## Đề xuất cho T6.2.1

1. Cung cấp ánh xạ đích từ nguồn đã xác minh cho Work, ưu tiên xử lý nhầm ID qua phản hồi có cấu trúc chỉ trong phạm vi tập. Giữ chặn ID lạ, quyền bị thu hồi, nguồn cũ và mục tiêu mơ hồ. Không phân tích câu chữ của mục tiêu để tìm ID.
2. Ghi mã từ chối trước thực thi, số đích khớp theo loại ID và số lượt thực chạy. Không lưu đối số nhạy cảm hoặc suy luận nội bộ.
3. Kiểm thử độc lập việc dành lượt sửa đầu ra cuối trong cùng ngân sách. Giữ chặn DSML. Đo đánh đổi với số lượt điều tra được phép.
4. Thêm tình huống cần giao Work lần hai sau một tập hợp lệ. Chấm riêng việc chọn mã, số nguồn bàn giao, lượt đọc mới được xác minh và chất lượng câu trả lời.

Kiểm thử liên quan đạt 18 ca. Chạy từ thư mục gốc bằng lệnh sau.

```bash
(cd ai && uv run --locked python -m pytest -q tests/test_openai_tool_gateway.py tests/runtime/test_evidence_sets.py tests/test_work_live.py -k 'dsml or tool_markup or evidence_set or work_set or no_progress')
```
