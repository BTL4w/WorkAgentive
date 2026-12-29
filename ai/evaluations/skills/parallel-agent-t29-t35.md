# T29–T35 · Hỏi tiếp ở Sao Mai Checkout và thứ tự nhận lượt

Ngày 29/12/2026, Asia/Ho_Chi_Minh. [Kế hoạch và năm ca gốc](parallel-agent-delegation-implementation-plan.md#t29t35--độ-tin-cậy-và-thời-gian-chờ-trên-ui).

**Quyết định phát hành**. Giữ tuần tự theo mặc định. Đã kiểm thử các thay đổi bằng gateway giả, phát lại dữ liệu đã lưu và đo hàng đợi PostgreSQL. Chưa có đối chứng A/B/C toàn lượt với provider thật sau sửa. Không dùng các phép đo dưới đây để kết luận về tốc độ hay chi phí của C.

## T29–T32 · Điều tra và tổng hợp

Ca 4 tìm đúng task. Đồng hồ Work ghi 90.072 ms trên giới hạn 90.000 ms. Bảy lần đọc gồm tìm task, đọc quan hệ dự án, hai trang hạ nguồn, đọc blocker và hai trang gọi lại quan hệ. Hai trang cuối không thêm quan hệ. Hai lần tổng hợp bị từ chối với mã cũ `final_schema`. Không có căn cứ xác định chính xác hình dạng hai phản hồi cũ từ mã này.

- [Fixture hội thoại](../../tests/test_work_live.py) đưa lượt đã công bố vào lịch sử rồi chạy Orchestrator v24 và Work 1.7. Các ca dùng quyết định model lập sẵn, gồm thay đổi ưu tiên, mất quyền, timeout, đầu ra rỗng và hai lỗi nối tiếp. Chúng kiểm tra ID đã chọn, phạm vi, lượt đọc, nội dung review và câu trả lời được phép công bố. Chưa đo tỷ lệ model tự chọn đúng ưu tiên.
- Work chỉ dừng đề xuất gọi lại phụ thuộc dự án khi đã đọc trọn phạm vi hiện tại, mọi trang đều khép kín và đề xuất chỉ gồm loại dữ liệu đó. Đọc trang mới có thể khép kín một phạm vi dù không thêm đỉnh. Khi đã có dữ liệu đồ thị phù hợp, thời gian dành cho xác minh là 10% ngân sách ban đầu, tối đa 5 giây, trừ từ thời gian còn lại.
- Trước hạn, Work kiểm tra lại quyền rồi mới trả `WORK_VERIFIED_EVIDENCE_ONLY`. Thiếu trang hoặc chạm giới hạn độ sâu vẫn phải báo thiếu. Không dùng nhánh này cho lần đọc Risk cần xác minh. Khi đã hết giờ hoặc mất quyền, không trả dữ liệu thô. Kiểm thử riêng thời điểm hết hạn trong lúc xác minh và khôi phục sau khi đã ghi câu trả lời.
- Gateway phân biệt `empty_visible_answer`, `answer_size_limit`, `output_limit`, lỗi định dạng và lỗi provider. Chỉ dùng lượt sửa đã cấp. Một yêu cầu sửa chỉ được chọn một lệnh sẽ tắt gọi song song. Không tăng giới hạn, không đưa bản nháp bị từ chối vào thông báo lỗi.

## T33 · Thứ tự trong một hội thoại và độ trễ giữa hai hội thoại

Trước sửa, worker thứ hai nhận lượt tiếp theo khi giao dịch nhận lượt đầu chưa commit. Truy vấn mới chọn tin nhắn người dùng đầu tiên còn chờ hoặc đang chạy theo sequence của từng hội thoại trước khi áp dụng điều kiện nhận job và SKIP LOCKED. Kiểm thử giữ lượt thứ hai trong lúc khóa, khi đang chạy và khi chờ thử lại. Sau khi hoàn tất lượt đầu, worker khác nhận được lượt thứ hai. Job đặt tiêu đề và tiếp tục workflow có quy tắc riêng.

[Phép đo](../../../backend/tests/test_parallel_t33_queue.py) dùng hai hội thoại mới, cùng hoặc khác tổ chức, xen kẽ một và hai worker có ID riêng, 20 mẫu mỗi cấu hình. Đơn vị ms, mỗi ô là p50 / p95 theo thứ hạng làm tròn lên. Đo từ khi gửi xong đến khi vào handler hoặc khi worker quyết toán xong lượt ngắn. Đã xếp cả hai lượt trước khi nhận việc. Lượt ngắn vào trước gồm cả thời gian xếp lượt dài.

| Thứ tự | Tổ chức | Chờ, 1 worker | Chờ, 2 worker | Đến quyết toán, 1 worker | Đến quyết toán, 2 worker |
|---|---|---:|---:|---:|---:|
| Dài trước | Cùng | 197,6 / 201,2 | 31,6 / 34,3 | 213,1 / 217,2 | 47,1 / 55,3 |
| Dài trước | Khác | 207,2 / 215,8 | 35,7 / 44,1 | 227,1 / 234,9 | 54,4 / 63,5 |
| Ngắn trước | Cùng | 65,3 / 72,7 | 66,4 / 76,9 | 81,4 / 100,8 | 85,1 / 102,1 |
| Ngắn trước | Khác | 71,9 / 91,5 | 69,1 / 84,5 | 87,4 / 111,6 | 88,6 / 109,4 |

Handler dài giả lập tối thiểu 150 ms. Khi có hai worker và lượt dài đến trước, phép thử giữ nó cho tới khi lượt ngắn quyết toán để kiểm tra khả năng chạy độc lập. Không suy ra xác suất hoàn tất trước trong tải thực. Một lượt đo trước gặp hai lần không nhận được job ngay. Bài đo cho phép tối đa 5 lần kiểm tra hàng đợi rỗng, tính cả thời gian đó và không thử lại job đã nhận. Trong bảng trên 160 cặp không gặp lần kiểm tra rỗng nào. Bộ kiểm tra hàng đợi và khôi phục từng gặp một lần planning_worker không nhận được job trước khi công bố. Chạy lại cùng bộ đạt 44/44. Chưa xác định nguyên nhân lỗi gián đoạn. Chưa đo độ trễ hiển thị, giới hạn provider, chờ khóa riêng, pool kết nối hay công bằng dưới tải kéo dài.

## T34 · Điểm mất dữ liệu và kết quả review

Ca 2 có 16 bản ghi Work. Lịch sử ban đầu 32.708 byte vượt giới hạn đầu vào còn lại 24.640 byte. Khi thu gọn, 4 task và 5 cạnh bị loại. Bản sửa tính tác động theo ID từ các trang cùng gốc, hướng và bộ lọc trước khi thu gọn. Tên chỉ dùng để hiển thị. Đỉnh hội tụ chỉ xuất hiện một lần. Đồ thị thiếu trang, bị giới hạn, tên trùng, cạnh không xác minh được hoặc chu trình không có danh sách đầy đủ.

Phát lại hai kết quả Work và Risk đã lưu của ca 2 với giới hạn 6 dòng tái hiện đúng số dòng bị loại. Bản mới giữ 1 việc trực tiếp và 5 việc gián tiếp trong `downstream_by_task`, đánh dấu `downstream_before_reduction` và phạm vi hiển thị `PARTIAL`. Khi chỉ còn 1 task, review vẫn nhận đủ danh sách. Không khôi phục ID tham chiếu đã bỏ cho lệnh mới. Orchestrator vẫn kiểm tra lại toàn bộ nguồn khi công bố.

[Ba quyết định AGY](parallel-agent-t34-agy.jsonl) dùng `gemini-helium-low` trên bản nháp giả lập, một lần mỗi ca. Lần thăm dò trước đó tìm đủ việc nhưng dùng sai call_id và bị từ chối. Sau khi liệt kê mã hợp lệ, cả ba quyết định qua kiểm tra schema và gắn đúng đoạn gốc. Ca thiếu việc và ca chậm 5 ngày nêu đủ sáu việc, mỗi việc một lần. Ca nguyên nhân phân biệt hạn với thời điểm dừng và thiếu mã với việc ngân hàng chưa phản hồi. [Kiểm thử phát lại](../../tests/test_parallel_t34.py) đối chiếu mã băm lệnh, bản sửa, số lần xuất hiện và từ chối mã ngoài phạm vi. Mẫu này chưa cho biết chất lượng trên câu hỏi mở.

## T35 · Mốc UI trước sửa

Dùng thời điểm tạo, bắt đầu và kết thúc run, cộng các khoản MODEL đã quyết toán trong orchestration_usage. Giữ cả ca thất bại. Không dùng bộ đếm rỗng trên orchestration_runs. Token dùng chung cả cha và con.

| Ca | Kết quả | Lần gọi | Token vào | Token ra | Toàn lượt (s) |
|---|---|---:|---:|---:|---:|
| 1 | Đạt | 10 | 78.124 | 6.288 | 110,612 |
| 2 | Thiếu | 11 | 104.665 | 9.284 | 72,997 |
| 3 | Thiếu | 6 | 61.020 | 8.622 | 76,121 |
| 4 | Thất bại | 12 | 138.113 | 10.352 | 147,991 |
| 5 | Đạt | 3 | 16.747 | 552 | 52,919 |

Tổng 42 lần gọi, 398.669 token vào và 35.098 token ra đã ghi nhận. Ca 4 có một lần hết giờ ghi 0/0, chưa biết số token provider tính phí. Hai lần tổng hợp gồm 7.257/460 và 7.281/1.243 token vào/ra. Không có số tiền thanh toán, chi phí riêng cho review hay số đo hiển thị. Một số dấu thời gian sự kiện đi lùi so với sequence ở ca 5, nên không suy ra thời gian từng bước từ chúng.

Trong 5 mẫu, p50 / p95 (giây) là 1,402 / 52,885 khi chờ, 72,423 / 146,590 khi chạy và 76,121 / 147,991 toàn lượt. P95 theo thứ hạng ở đây là cực đại của 5 mẫu. Khi phát lại bằng chứng cũ qua phép chiếu mới, ca 1 giữ đúng 4/10 và 2/10, quá hạn 6 và 8. Ca 3 giữ 10 task, 11 cạnh, 2 blocker và 10 trạng thái Risk, trong đó 3 có điểm khả dụng. Ca 4 dùng fixture do lượt cũ không có kết quả Work đã công bố. Ca 5 không có tham chiếu dự án và không bàn giao.

Đối chứng ngoại tuyến qua [gateway ứng dụng](../../../backend/tests/test_parallel_t28_gateway.py) gồm 4 kiểu bàn giao × 3 chế độ và 1 ca sửa khi tắt nhóm. Transport giả lập không đo năng lực chọn lệnh, độ trễ hay hóa đơn provider. Cần đo lại năm câu hỏi qua provider với cùng snapshot và giữ ca 3–4 trong cùng hội thoại trước khi quyết định mở rộng.

## Tái hiện cục bộ

Từ gốc repo, dùng môi trường đã đồng bộ. Phần backend yêu cầu APP_DATABASE_URL trỏ đến PostgreSQL thử nghiệm riêng đã chạy migration.

```bash
(cd ai && uv run --no-sync pytest -q tests/test_parallel_t34.py tests/test_work_live.py tests/test_openai_tool_gateway.py src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py)
(cd backend && APP_ENVIRONMENT=test RUN_POSTGRES_INTEGRATION=1 T33_TRIALS=20 uv run --no-sync pytest -qs tests/test_parallel_t33_queue.py tests/test_parallel_t28_gateway.py tests/test_orchestrator_recovery_integration.py)
```
