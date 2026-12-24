# Work → Risk · Sửa lỗi giao thức và giới hạn lịch sử · 24/12/2026

Sau [T6.5](work-t6-evidence-sets.md), chạy lại ca bắt buộc trên bản sao Sao Mai Checkout. Dùng API ASGI, worker, PostgreSQL và Redis thử nghiệm. Model DeepSeek V4.1 Flash 1214 qua OpenRouter, chỉ cho phép PrimaLabs MXFP4, ZDR và không chuyển nhà cung cấp. Cùng câu hỏi yêu cầu Work tìm task Kích hoạt sandbox ngân hàng, đọc đánh giá đã lưu rồi yêu cầu Risk giải thích bằng tập bằng chứng Work, nêu giới hạn độ mới và không ghi dữ liệu.

## Phạm vi sửa

- [Orchestrator](../../src/work_management_ai/agents/orchestrator/runner.py) vẫn từ chối markup trong phần văn bản. Trong lượt sửa có tool, model có thể đề xuất một lệnh native hoặc trả lời theo bằng chứng. Khi chỉ được tổng hợp, giữ hướng dẫn trả lời Markdown. Không thực thi markup, tự chọn agent, phát lại lệnh hoặc thêm lượt sửa.
- [Gateway](../../src/work_management_ai/model_gateway/chat_completions_tools.py) giữ mức reasoning đã cấu hình cho các lượt tiếp theo có lịch sử tool trên đúng tuyến 1214 và primalabs/mxfp4. Thử nghiệm riêng với lịch sử tool giả nhận HTTP 200 và lệnh native khi bật low với exclude. Thử gửi parallel_tool_calls=false nhận HTTP 404 với require_parameters, nên giữ cách gửi hiện tại. Bộ đếm riêng của 1017 vẫn tách biệt. Bật reasoning trên nhiều lượt hơn có thể tăng token đầu ra và chi phí.
- [WorkEvidenceProjection](../../src/work_management_ai/agents/orchestrator/work_projection.py) cho phép thu gọn phần trình bày của REQUESTED_HANDOFF hợp lệ tới risk.explain khi typed_input rỗng, không có claim, yêu cầu làm rõ hoặc hành động chờ. Giữ mọi hàng, yêu cầu bàn giao, phạm vi và giới hạn. Không cấp evidence_set_ref từ yêu cầu bàn giao. Nếu vẫn vượt ngân sách, giữ HISTORY_LIMIT.

## Kết quả live

Mỗi nhóm có ba cuộc trò chuyện mới chạy song song. Nhóm đầu có hướng dẫn sửa mới. Bản thử đầu kiểm tra cả agent_version đã bị ẩn khỏi lịch sử, nên không kích hoạt thu gọn. Nhóm sau đã sửa phần kiểm tra này và giữ reasoning theo cấu hình khi tiếp tục.

| Nhóm | Run | Kết quả |
|---|---|---|
| Đầu | 65b5a63f, 0d0a74cb | MODEL_INVALID_OUTPUT sau hai lần tool_markup mỗi run |
| Đầu | 15181e10 | TOOL_BATCH_REQUIRES_READS, không thực thi nhóm lệnh không hợp lệ |
| Sau | f987674f, 420c959c | Work dừng NO_PROGRESS sau WORK_CONTEXT_CHANGED. Orchestrator lặp lại tool_markup và dừng MODEL_INVALID_OUTPUT |
| Sau | b4bdbb2f | ANSWERED sau 77 giây. Sau tool_markup ở bước 3, model gọi Risk bằng tập Work và một tham chiếu. Hai lần risk.read, lần đầu khớp task, phiên bản và fingerprint RISK_CONTEXT. Kết quả đúng task và nêu STALE |

**1/3 lượt cuối hoàn tất bàn giao.** Chưa thể tách hiệu quả của hướng dẫn khỏi thay đổi cấu hình và biến động model. Lượt thành công nói không có điểm được lưu, trong khi dữ liệu trả về chỉ xác nhận điểm hiện hành không khả dụng. Không coi đây là bằng chứng mọi kết luận đều đúng.

Không gặp HISTORY_LIMIT trong sáu lượt. Phát lại riêng kết quả Work của 15181e10 qua bộ thu gọn mới giảm từ 15.939 xuống 14.040 byte theo model_history_bytes cho một tool_result dùng UUID lần gọi làm call_id. Giữ đủ 18 tham chiếu. Đây là phép đo trên một kết quả, không thể xác nhận đã khắc phục run cũ a11342dc có lịch sử khác.

58 phản hồi HTTP 200 cho sáu lượt có chi phí ghi nhận 0,013291592 USD, chưa tính thử nghiệm giao thức riêng. Không còn job chờ, các khoản MODEL, TOOL và HANDOFF đã đóng. Dấu vân tay dữ liệu nghiệp vụ khớp trước và sau. Đã tắt tiếp nhận v4 trên bản sao và dừng hai container thử nghiệm.

## Kiểm thử

438 kiểm thử qua trong môi trường làm việc có các thay đổi T6.4 chưa commit. Ruff và Pyright qua trên năm file Python đã sửa. Chạy từ thư mục ai.

```bash
uv run --locked python -m pytest -q -m "not live_provider" tests/test_openai_tool_gateway.py tests/runtime/test_delegate_agent_v2.py tests/runtime/test_evidence_sets.py src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py src/work_management_ai/agents/orchestrator/tests/test_work_projection.py
```

Kiểm thử có kịch bản xác nhận lỗi markup không đưa nội dung bị từ chối vào lịch sử và chỉ lệnh native tiếp theo được chạy. Với ngân sách giả lập, kiểm tra cả trường hợp vừa sau thu gọn và trường hợp vẫn quá lớn. Bước điều tra tiếp theo là đối chiếu tham chiếu được cấp với tham số Work gửi khi gặp WORK_CONTEXT_CHANGED.
