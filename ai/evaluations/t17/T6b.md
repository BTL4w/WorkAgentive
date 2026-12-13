# T6b · Đo dung lượng context của từng request

Ngày 13/12/2026. Root native hỗ trợ bộ đếm cục bộ do runtime cung cấp. **Live vẫn dùng giới hạn byte cũ.** Chưa có tokenizer và cửa sổ context đã xác minh cho tuyến DeepSeek đang dùng. Chỉ bật sau khi xác minh cả tuyến cố định, định dạng SDK, dự trù output, sai số trên usage thực và chạy T10. Root vẫn gửi `max_output_tokens=None`.

## Dữ liệu trước khi bật

So sánh cùng 8 ca T17, tính theo lượt chat, kể cả hai lượt riêng của ca follow. [Work 1.2.0](results.csv) có hai đợt, [T8](t6b-baseline.csv) có một mẫu mỗi ca, gồm các lần chạy ở những thời điểm sửa T8 khác nhau. Đây là số liệu tham chiếu. Chưa thể kết luận T6b làm giảm độ trễ hay chi phí.

| Chỉ số mỗi lượt | Work 1.2.0 p50 / p95 (18 lượt) | T8 p50 / p95 (9 lượt) |
|---|---:|---:|
| Tổng thời gian (giây) | 51,700 / 77,555 | 51,369 / 70,007 |
| Lần gọi model | 7,5 / 13,6 | 7 / 8,8 |
| Token vào | 32.909,5 / 69.420,3 | 29.262 / 43.049 |
| Token ra | 5.374,5 / 9.539,3 | 4.810 / 7.127,8 |

Dùng `statistics.median` và `statistics.quantiles(values, n=20, method="inclusive")[-1]` trên từng cột. T8 có 60 lần gọi, 262.570 token vào, 41.536 token ra. Payload lớn nhất trên đường truyền là 31.728 byte. Byte trên đường truyền và token đầu vào có đơn vị khác nhau.

| Khoảng đo T8 (giây) | Tổng | p50 | p95 |
|---|---:|---:|---:|
| Root trước lần cuối | 71,990 | 7,062 | 14,401 |
| Model chuyên trách | 179,953 | 21,031 | 31,738 |
| Root lần cuối, gồm tổng hợp hoặc hỏi lại | 34,271 | 3,396 | 6,596 |
| Hợp các khoảng chạy tool được ghi nhận | 7,096 | 0,197 | 3,227 |

Đo lượt từ created_at đến updated_at của job assistant.turn.execute. Ghép từng bản ghi MODEL của orchestration_usage với đúng một cặp RESERVE và PAID trong log worker theo khoảng thời gian từ lúc giữ ngân sách đến cuối job và số token vào/ra trùng khớp. Cả 60 lần đều khớp. Đo thời gian chờ theo cặp log, gồm cả chi phí truyền. Gộp các khoảng created_at đến completed_at trong tool_invocations theo run để tránh đếm trùng phần giao nhau. Bảng này chỉ bao gồm tool có bản ghi tương ứng. Các khoảng có thể chồng nhau và chưa bao phủ toàn bộ thời gian của job.

Đo riêng trên PostgreSQL demo với quyền manager qua WorkToolExecutor.execute. Dùng đồng hồ đơn điệu quanh execute và các sự kiện before_cursor_execute, after_cursor_execute của SQLAlchemy cho SELECT. Loại bước kiểm tra nguồn sau execute. Chạy 9 lần tìm task, 6 lần đọc blocker, 4 lần đọc đồ thị kể cả phân trang trên dữ liệu T8. Trong 19 lần đọc, p50/p95 toàn bộ là 22,67/72,08 ms. Tổng thời gian SELECT theo mỗi lần đọc có p50/p95 là 10,01/30,34 ms với 242 truy vấn. Đây là mẫu local độc lập với log chat.

## Đối chứng offline

- Root dùng ca lịch sử dài với tiếng Việt và emoji, giới hạn input 25.000. Phép chiếu cũ bỏ cặp cũ nhất. Bộ đếm mô phỏng dựa trên độ dài JSON của input SDK cho phép giữ đủ ba cặp. Phép thử chỉ xác nhận cơ chế chọn lịch sử. Không dùng công thức mô phỏng trên live.
- Work giữ nguyên logic. Đo `_input_bound` trước và sau `WorkInvestigation._compact_final` trong test_harness.py. Ca large_observation giảm từ 55.492 xuống 4.797 với mức còn lại 12.700. Ca compact giảm từ 16.697 xuống 7.153 do yêu cầu sửa kết quả, dù còn 22.000. Các giá trị này là cận của Work.
- Kiểm tra payload bằng SDK đã cài qua HTTP giả lập. Khi cập nhật LangChain, chạy lại để phát hiện thay đổi cách SDK chuẩn hóa messages và schema.
- Runtime chỉ nhận `RequestBudget` từ cấu hình tin cậy cho một model cố định. Thiếu cấu hình, sai model hoặc bộ đếm lỗi thì giữ cách tính cũ. Khi usage lệch quá biên, cấu hình đang dùng bị vô hiệu hóa. Không gọi lại model chỉ để đo. Giữ nguyên kiểm tra quyền, hạn dùng, trần byte, số bản ghi, item, nguồn và ngân sách thực thi.

Chạy từ thư mục ai

```bash
uv run --locked python -m pytest -q -m "not live_provider" \
  tests/test_openai_tool_gateway.py tests/runtime/test_tool_loop_history.py \
  tests/runtime/test_tool_loop_budget.py src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py
uv run --locked python -m pytest -q src/work_management_ai/agents/work_intelligence/tests/test_harness.py -k 'large_observation or compact'
```
