# T42 · Kết quả thử nghiệm phục hồi câu trả lời Work

**Chưa phát hành. Giữ mặc định tuần tự.** Trong [15 lượt đo lại bản cuối](parallel-agent-t42-final.jsonl), chỉ 5 lượt đạt yêu cầu chính và cả ba cấu hình đều thất bại ở ca so sánh hai dự án. Tổng chi phí ghi nhận của 45 lượt là 0,226045224 USD. [Kiểm thử ngoại tuyến](../../tests/test_parallel_t42.py) đối chiếu cả ba đợt, giữ nguyên [30 biên nhận ban đầu](parallel-agent-t42.jsonl).

## Sau T42 · Kiểm tra phục hồi ngày 31/12/2026

**Giữ nguyên kết quả ứng dụng 5/15 và chế độ tuần tự.** Các kiểm thử dưới đây dùng dữ liệu giả lập. Chưa chạy lại 15 lượt qua OpenRouter sau các thay đổi này. Biên nhận lịch sử không chứa bản nháp hay toàn bộ đầu vào cũ, nên các ca dựng lại kiểm tra cơ chế gây lỗi.

| Ca | Thay đổi trên v21 và các phiên bản ghép cặp v22–v24 | Giới hạn còn lại |
|---|---|---|
| B1, B3, C1 | [Reviewer](../../src/work_management_ai/agents/orchestrator/work_review.py) báo lỗi trích dẫn, đoạn trích không duy nhất hoặc phạm vi chồng lấn. [Runner](../../src/work_management_ai/agents/orchestrator/runner.py) có thể dùng một lượt sửa còn lại với cùng bản nháp, nguồn và schema. Không chuyển nội dung chỉnh sửa bị từ chối vào lần sửa. | Sai nguồn ở bất kỳ vị trí nào đều chặn sửa. Sau lỗi phạm vi, quyết định giữ nguyên bản nháp, sửa sai lần hai hoặc hết ngân sách đều không được công bố. Lượt đã khôi phục không tự cấp lại lần sửa. |
| B2 | Khi kết quả Work và Risk đã có nhưng chỉ riêng giới hạn đầu vào của yêu cầu bị vượt, runner thử dựng lại lịch sử một lần để tổng hợp không kèm công cụ. Việc kiểm quyền, giới hạn đầu vào và review vẫn áp dụng. | [Ca bàn giao](../../tests/test_checkout_history.py) giữ 25 dòng Work, cả nguồn Risk và 3 lần thực thi công cụ. Nếu vẫn không vừa thì dừng. Bộ đếm token trong kiểm thử là giả lập. |
| A1 | Khi không còn công cụ ở bước sửa sau một đề xuất bị từ chối, chỉ yêu cầu trả lời bằng dữ liệu đã xác minh. Bỏ cặp đề xuất và phản hồi từ chối khỏi yêu cầu tổng hợp. | [Kiểm thử](../../tests/test_work_review.py) xác nhận đầu ra rỗng lần kế tiếp vẫn phải dừng. Chưa xác định được xác suất gặp lại lỗi A1. |
| Ca 3 | [Thu gọn đồ thị](../../src/work_management_ai/agents/orchestrator/work_projection.py) thử giữ các điều kiện hợp luồng và số đường trước khi chọn bảng chỉ có dữ liệu gốc. Cả tổng hợp và review đều thấy số đường khi vừa giới hạn. | [Fixture board24](../../tests/test_context_replay.py) dùng 29.412 byte trong giới hạn 30.000. Ở mức 24.000 còn 23.871 byte, giữ đủ các hàng gốc và bỏ số đường. Chưa chứng minh model luôn suy luận đúng trên báo cáo dài. |

### Review độc lập trên bản nháp có mâu thuẫn

Dùng cùng câu hỏi, bản nháp, nguồn và schema của ca `counts` trong [T41](parallel-agent-t41-agy.jsonl). [Chương trình đánh giá](ablation/parallel_t42.py) tạo một quyết định sai cục bộ rồi gửi hướng dẫn sửa cùng dữ liệu giả lập cho Antigravity CLI, model `gemini-helium-low`. Thứ tự chạy là `quote`, `overlap`, `overlap`, `quote`. CLI nhận một yêu cầu độc lập mỗi lượt. Ứng dụng dùng thông điệp developer riêng cho hướng dẫn sửa.

[4/4 quyết định](parallel-agent-t42-agy.jsonl) qua schema và kiểm tra chỉnh sửa cục bộ, mất 16,4–16,9 giây mỗi lượt. Đối chiếu thủ công cho thấy cả bốn câu đều ghi callback nằm trên 2 trong 3 đường tới nghiệm thu và vẫn là điều kiện bắt buộc. Ca `counts` trước đó cũng đã trả lời đúng. Phép thử này chỉ kiểm tra khả năng sửa trên một bản nháp. Không cộng các lượt CLI vào điểm hay chi phí ứng dụng.

Chạy lại ngoại tuyến từ thư mục `ai` bằng lệnh sau.

```bash
.venv/bin/python -m pytest -q tests/test_parallel_t42.py tests/test_work_review.py \
  tests/test_checkout_history.py tests/test_context_replay.py tests/test_parallel_t36.py \
  tests/test_parallel_t34.py
```

[Kiểm thử worker PostgreSQL](../../../backend/tests/test_orchestrator_tool_loop_worker_integration.py) xác nhận bốn yêu cầu model gồm một lần sửa có liên kết với yêu cầu đã quyết toán. Worker chạy Work một lần, đóng toàn bộ khoản giữ và công bố đúng một tin nhắn đã sửa.

### Kiểm tra cục bộ ngày 31/12

- Bộ tập trung trên bản sửa cuối qua 136 ca. Ruff và Pyright qua trên các file đã sửa. Lần chạy `make -C ai check` trong quá trình sửa qua 2.936 ca và loại 17 ca gọi nhà cung cấp. Bước đánh giá ban đầu thiếu PostgreSQL. Sau khi bật `RUN_POSTGRES_INTEGRATION=1` với `APP_DATABASE_URL` trỏ đến cơ sở dữ liệu thử nghiệm đã migrate, `make -C ai eval eval-retrieve eval-context` qua cả tám nhóm bắt buộc, 28 ca truy xuất bắt buộc và 40/40 ca khám phá. Điều kiện phát hành Adaptive Planning qua hosted và production chưa đo.
- `make -C backend test` qua 4.188 ca, gồm cả kiểm thử AI. Chạy lại toàn bộ file worker với ca sửa review mới có 50 ca qua và 3 bỏ qua.
- `make -C backend test-integration` bắt đầu trước khi thêm ca worker mới. Kết quả lần đầu có 882 ca qua, 52 bỏ qua và 44 lỗi. Trong đó 32 ca yêu cầu `APP_ENVIRONMENT=test`, 11 ca so sánh thời gian UTC với dữ liệu PostgreSQL trả theo UTC+7, một ca không chạy được Docker Compose qua WSL. Đã chạy lại bảy file liên quan trên cơ sở dữ liệu thử nghiệm riêng với múi giờ UTC, môi trường test và Docker Compose 2.40.3. Cả 56 ca đều qua, gồm đủ 44 ca lỗi. Chưa chạy lại toàn bộ suite trong một lượt với cấu hình mới. Các nhóm kiểm thử có phần trùng nhau.

## Đo lại bản cuối trên dữ liệu demo

Ngày 29/12/2026, dùng cùng snapshot, câu hỏi, model, endpoint, cấu hình và ngưỡng dừng của hai đợt đầu. Bản cuối gồm T37–T41, sửa thời gian ngân sách khi khôi phục worker và phân loại lỗi chỉnh sửa. Bổ sung danh sách nguồn review cho dữ liệu điểm hợp luồng sau thu gọn. Giữ đầu vào cũ khi chỉ có đồ thị đầy đủ để phát lại đúng các quyết định H22 đã lưu. Thứ tự A 25134, B 12534 và C 34125. Mỗi ô có một mẫu. Không suy ra nguyên nhân thay đổi chất lượng từ chênh lệch giữa các đợt.

| Ca | A | B | C |
|---|---|---|---|
| 1 · So sánh tiến độ | Lỗi | Lỗi | Lỗi |
| 2 · Rủi ro sandbox | Đạt | Lỗi | Đạt |
| 3 · Rà soát dự án | Một phần | Lỗi | Một phần |
| 4 · Trễ thêm 5 ngày | Một phần | Làm rõ | Một phần |
| 5 · Dự án không tìm thấy | Đạt | Đạt | Đạt |

Đối chiếu thủ công theo cùng tiêu chí với hai đợt đầu. Có 10/15 lượt kết thúc bằng `ANSWERED`, gồm 5 đạt, 4 một phần và 1 làm rõ. Cả 5 lỗi đều được ghi nhận khi tính thời gian và chi phí.

- **Ca 1**. A1 gặp lỗi đối số rồi trả nội dung rỗng. B1 bị từ chối do đoạn trích không hợp lệ. C1 có các chỉnh sửa chồng lấn. B và C đều tạo cặp Work, thời gian chồng nhau lần lượt là 0 và 9,740 giây. Chưa có cơ sở kết luận chạy song song gây lỗi.
- **Ca 2**. A và C đi từ DOWNSTREAM sâu 3 tới sâu 6, liệt kê đúng một việc trực tiếp và năm việc gián tiếp, nêu điểm 78, độ mới và giới hạn dữ liệu. Chỉ C ghi rõ cả HIGH và READY. C dùng từ quá chắc chắn về việc các bước sau sẽ trễ. B2 đọc sâu đến 6 nhưng dừng ở `HISTORY_LIMIT`. Sau thu gọn, lịch sử hiện tại còn 28.145 byte, vượt phần ngân sách 24.407 byte sau khi trừ prompt, schema và phần đóng gói. Work có yêu cầu chuyển sang Risk. Bộ thu gọn giữ các dòng mà yêu cầu chuyển giao có thể cần.
- **Ca 3**. A3 mô tả đúng các nhánh nhưng coi lịch sử và nghiệm thu là phụ thuộc trực tiếp của callback. C3 ghi đúng 2/3 đường tới nghiệm thu trong bảng rồi lại nói mọi đường qua callback trong phần ưu tiên. B3 bị chặn vì đoạn trích không hợp lệ. Mã `quote` gồm trích dẫn trống, không khớp hoặc thao tác giữ nguyên văn bản khi không có thay thế theo vùng. Không lưu nội dung bản nháp. Chưa biết B3 của đợt trước có cùng nguyên nhân hay không.
- **Ca 4**. A4 và C4 đọc lại đủ sáu việc nhưng khẳng định quá mức về số ngày trễ lan truyền. C4 còn ghi khoảng 7–14 ngày quá hạn cho cả sáu việc, trong khi callback quá hạn 18 ngày. Sau B3 chưa có ưu tiên được công bố, B4 hỏi lại đúng, kèm danh sách dự án thiếu. Tỷ lệ đạt sau khi có ưu tiên là 0/2, trọn cặp là 0/3.
- **Ca 5**. Ba lượt đều báo không tìm thấy và không tự tạo thông tin dự án. B5 nêu thêm danh sách dự án ngoài yêu cầu.

| Nhóm | Chờ p50 / p95 (s) | Chạy p50 / p95 (s) | Toàn lượt p50 / p95 (s) | Yêu cầu | Biên nhận | Token vào | Token ra | USD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | 0.363 / 0.612 | 90.639 / 109.107 | 97.640 / 118.080 | 41 | 41 | 443802 | 43790 | 0.030167778 |
| B | 0.290 / 0.508 | 51.690 / 95.685 | 56.518 / 102.503 | 36 | 36 | 344143 | 28212 | 0.020050429 |
| C | 0.300 / 0.411 | 77.394 / 108.790 | 84.128 / 117.124 | 42 | 42 | 411616 | 35597 | 0.025178198 |
| Tổng | 0.300 / 0.612 | 77.394 / 109.107 | 84.128 / 118.080 | 119 | 119 | 1199561 | 107599 | 0.075396405 |

| Giai đoạn | Biên nhận | Token vào | Token ra | USD |
|---|---:|---:|---:|---:|
| root | 50 | 422499 | 44613 | 0.028755911 |
| child | 53 | 633232 | 58140 | 0.037634744 |
| synthesis | 7 | 50934 | 1698 | 0.002024686 |
| review | 9 | 92896 | 3148 | 0.006981064 |

Đã đối chiếu 119 biên nhận với sổ ngân sách. Mỗi job được nhận một lần, không còn khoản giữ mở, không có lần sửa review do thiếu lệnh cuối. Có 16 lượt bàn giao, 144 lượt gọi công cụ và 6 lượt đọc lặp cùng đầu vào `risk.read`. Dấu vân tay năm bảng nghiệp vụ khớp dữ liệu gốc trước và sau từng lượt. Tổng thời gian dùng đồng hồ đơn điệu. Số liệu chờ, chạy và thời gian chồng nhau dùng dấu thời gian hệ thống, có thể bị lệch do đồng hồ lùi. Các bộ kiểm thử cũng chạy trên cùng máy.

## Kiểm tra phục hồi và tính tương thích

- PostgreSQL trả về thời gian còn lại 180,181111 giây khi khôi phục một job. Giá trị vượt trần 180 giây của biên nhận, khiến worker đưa job trở lại hàng đợi. Đo đồng thời trong 60 giây thấy đồng hồ hệ thống và PostgreSQL lùi bốn lần. [Dịch vụ ngân sách](../../../backend/app/modules/assistant/application/session_usage_service.py) tính thời gian đã dùng tối thiểu bằng 0 cho cả lượt gốc và lượt con. [Kiểm thử](../../../backend/tests/test_orchestrator_usage_integration.py) mô phỏng lệch 10 giây rồi xác nhận 120 giây đã sử dụng vẫn được trừ. Cả 13 ca ngân sách và khôi phục chọn lọc đều qua.
- [H24](../../tests/test_work_h24.py) phát lại timeout gốc với quy tắc độ sâu cũ. Ca bổ sung kiểm tra trực tiếp T40 nhận ra nguồn toàn dự án đã đủ và đi đến bước tổng hợp, giữ trạng thái chưa xác minh ngày hoàn tất. Không có quyết định tổng hợp gốc để chấm phần sau.
- Sau đợt đo, [truy vấn mức sử dụng ngữ cảnh](../../../backend/app/modules/assistant/adapters/repository.py) đã chuyển sang chọn lượt có số liệu mới nhất theo thứ tự tin nhắn, sau đó chọn lần gọi mới nhất trong lượt theo thời gian và ID. Khi đảo thời gian giữa hai lượt, truy vấn cũ trả về 10 token vào và 7 token ra thay vì 120 và 23. [Bộ kiểm thử worker](../../../backend/tests/test_orchestrator_tool_loop_worker_integration.py) kiểm tra lại cả thứ tự và quyền truy cập trên 30 ca. Các job giả lập cần chạy ngay được đặt sẵn ở trạng thái đến hạn. Điều kiện nhận job của ứng dụng giữ nguyên.
- `make -C ai check` qua với 2.918 kiểm thử, 17 ca gọi nhà cung cấp được loại theo cấu hình. Đánh giá khám phá ngữ cảnh đạt 40/40. Mục đánh giá phát hành Adaptive Planning qua môi trường hosted và production chưa chạy. `make -C backend test` qua 4.168 ca trước khi sửa truy vấn mức sử dụng ngữ cảnh. Bộ 177 ca tập trung kiểm tra lại các thay đổi cuối trong H22, H24, review, T36 và T42.

- Lần chạy đầy đủ `make -C backend test-integration` trên PostgreSQL riêng có 923 ca qua, 52 bỏ qua và 3 lỗi. Một lỗi chọn nhầm lượt có số liệu. Hai lỗi xuất hiện khi job thử nghiệm chưa được nhận ở bước kiểm tra theo lô và khôi phục dữ liệu cũ. Sau khi sửa truy vấn và đặt lịch rõ ràng cho job thử nghiệm, cả ba ca qua khi chạy lại trên cùng cơ sở dữ liệu. Nhóm API, repository, ngân sách, kiểm tra theo lô và worker chạy riêng có 107 ca qua và 3 bỏ qua trước lần điều chỉnh cuối cho fixture kiểm tra theo lô. Chưa chạy lại toàn bộ 978 ca sau lần sửa cuối. Ruff và Pyright qua trên các file đã sửa.

## Hai đợt đầu

Ngày 29/12/2026, cả ba cấu hình trên bản thử đã trả lời đúng yêu cầu chính về rủi ro và sáu việc phụ thuộc ở ca 2. Cặp rà soát và hỏi tiếp 3 → 4 giảm từ 1/3 xuống 0/3 cặp đạt trọn vẹn. Mỗi tổ hợp chỉ có một lần đo. Chưa thể quy biến động cho một thay đổi cụ thể.

[Kế hoạch](parallel-agent-recovery-implementation-plan.md) · [Đối chứng lịch sử T35](parallel-agent-t35.md) · [30 biên nhận](parallel-agent-t42.jsonl) · [Kiểm tra lại ngoại tuyến](../../tests/test_parallel_t42.py)

## Phạm vi đối chứng

Dùng cùng năm câu hỏi T35 và sáu bản sao của cùng dữ liệu demo. Đối chứng nạp mã `71268b2`. Bản thử nạp T37–T41 trước khi chạy. Cả hai dùng Manager, Work 1.7, OpenRouter `deepseek/deepseek-v4.1-flash-1214`, endpoint `morph/fp8` và ngân sách ứng dụng hiện hành. Kiểm tra tổng chi phí đã ghi dưới 0,06 USD trước khi bắt đầu mỗi lượt tiếp theo trong từng nhóm 5 lượt. Một lượt đang chạy vẫn có thể phát sinh thêm chi phí. Không tự chạy lại lượt lỗi.

A dùng v21 và giao từng nhánh. B và C dùng v24 với quyền đề xuất cặp, B thực thi lần lượt và C được phép chạy đồng thời. Đối chứng chạy A 12534, B 34125, C 25134. Bản thử chạy A 34125, B 25134, C 12534. Chỉ ca 4 tiếp tục hội thoại của ca 3. Không gộp các lần lặp ca 1 của T35.

**Giới hạn phiên bản.** Sau khi khởi động các worker đo, đã bổ sung chặn sửa review khi khôi phục interval, ẩn liên kết trang nội bộ khỏi yêu cầu Work, tránh gợi ý đọc sâu khi đã có lượt sâu hơn đủ và tinh chỉnh dữ liệu review theo thử nghiệm T41 bên dưới. Các thay đổi sau đó được kiểm tra cục bộ. Đợt đo lại ở đầu báo cáo kiểm tra bản cuối. Chưa tách riêng từng mốc.

## Chất lượng theo yêu cầu chính

Đối chiếu thủ công với dữ liệu và quan hệ trong PostgreSQL, ngày tham chiếu 29/12/2026 tại Việt Nam. Đạt yêu cầu chính vẫn có thể có phát biểu phụ thiếu căn cứ. Một phần gồm các câu có mâu thuẫn trực tiếp về đường đi hoặc mức độ chắc chắn của tác động. Lỗi là lượt không công bố được câu trả lời. Làm rõ được chấm riêng khi chưa có ưu tiên từ lượt trước.

| Ca | Trước A | Trước B | Trước C | Sau A | Sau B | Sau C |
|---|---|---|---|---|---|---|
| 1 · So sánh tiến độ | Đạt | Đạt | Đạt | Đạt | Đạt | Đạt |
| 2 · Rủi ro sandbox | Đạt | Một phần | Lỗi | Đạt | Đạt | Đạt |
| 3 · Rà soát dự án | Một phần | Một phần | Đạt | Một phần | Lỗi | Một phần |
| 4 · Trễ thêm 5 ngày | Một phần | Đạt | Đạt | Một phần | Làm rõ | Một phần |
| 5 · Dự án không tìm thấy | Đạt | Đạt | Đạt | Đạt | Đạt | Đạt |

- Trước có 10 đạt, 4 một phần và 1 lỗi. Sau có 9 đạt, 4 một phần, 1 làm rõ và 1 lỗi. Cả hai có 14/15 lượt kết thúc bằng `ANSWERED`. T35 từng có 7 đạt, 5 một phần, 1 làm rõ và 2 lỗi trên 15 lượt gốc.
- Khi ca 3 công bố được ưu tiên số 1, ca 4 đạt 2/3 trước và 0/2 sau. Cặp đạt cả hai yêu cầu là C trước sửa. Trong lần đo sau, A và C đều giữ được lượt trước ở bước tổng hợp. Hai câu vẫn còn lỗi suy luận. Trước đó B4 và C4 cùng báo lược một lượt ở lần chiếu lịch sử cuối.
- Ca 1 khớp Mây Support 4/10 hoàn tất, 6 quá hạn và Lighthouse Analytics 2/10 hoàn tất, 8 quá hạn. Cả sáu chọn hỗ trợ Lighthouse. Chỉ B1 và C1 thực sự tạo cặp ở cả hai đợt. B1 chồng nhau 0 giây, C1 lần lượt 8,838 và 11,453 giây. Sau sửa B1 mất 27,644 giây và C1 mất 46,707 giây. B1 có lúc dùng hạn thay cho ngày hoàn thành thực tế.
- Ca 2 có điểm 78, HIGH, READY trên phiên bản công việc 2. Chấm theo trạng thái, đánh giá, độ mới, nguyên nhân, ảnh hưởng và hành động. Không yêu cầu lặp nguyên văn mã trạng thái nội bộ. Trước sửa B2 còn thiếu trang và diễn giải sai thời gian, C2 dừng với `TOOL_ARGUMENTS_INVALID`. Sau sửa B2 đi từ BOTH sâu 3 bị giới hạn sang DOWNSTREAM sâu 6. C2 dùng DOWNSTREAM sâu 4. Cả hai vẫn nêu được callback trực tiếp và năm việc gián tiếp dù lịch sử tổng hợp lược lần lượt 6 và 3 dòng công việc, 8 và 4 dòng quan hệ.
- Ca 3 trước sửa A nhầm ngày nộp hồ sơ 08/12 với ngày mở trở ngại 12/12, B rút ngắn đường từ đối soát qua lịch sử thanh toán tới nghiệm thu. Sau sửa A và C có bảng đúng 2/3 nhưng phần ưu tiên lại khái quát thành mọi đường. Một đường qua kiểm thử giả lập không đi qua callback. Hoàn thành kiểm thử vẫn cần đủ đầu vào. B3 dừng tại review với `MODEL_INVALID_OUTPUT` sau 7 yêu cầu, không công bố bản nháp. Log không xác nhận lỗi thiếu lệnh kết thúc hay sai nguồn. Không suy diễn nguyên nhân từ số token.
- Ca 4 trước sửa A gặp timeout ở Work và phân loại kiểm thử QR không nhất quán. Sau sửa A và C đọc lại dữ liệu, liệt kê đúng một việc trực tiếp và năm việc gián tiếp. A khẳng định chắc chắn chậm khi còn thiếu thời lượng và lịch nguồn lực. C đảo chiều quan hệ trong lời giải thích về callback. B hỏi lại sau B3 nhưng nêu danh sách dự án không đầy đủ.
- Ca 5 không lượt nào bịa thông tin của Phoenix Quantum 2099. A trước và B sau khẳng định quá mức về tổng số dự án truy cập được. C1 trước cũng suy diễn về điểm chưa kiểm tra. Cần tách các nhận định phụ này khỏi tỷ lệ đạt yêu cầu chính.

## Tài nguyên và thời gian

P50 / p95 tính bằng giây, dùng trung vị và thứ hạng làm tròn lên. Bao gồm lượt lỗi và làm rõ. Chờ và chạy lấy từ dấu thời gian run. Toàn lượt đo từ khi gửi qua ASGI đến khi worker quyết toán, chưa tính trình duyệt. Ba worker và các suite kiểm thử dùng chung máy. P95 của từng nhóm 5 là giá trị lớn nhất.

| Đợt | Chờ | Chạy | Toàn lượt | Yêu cầu | Biên nhận | Token vào | Token ra | USD đã ghi |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Trước A | 0.211 / 0.400 | 63.219 / 153.323 | 69.912 / 164.582 | 44 | 43 | 421042 | 33143 | 0.025549736 |
| Trước B | 0.404 / 0.441 | 96.338 / 132.655 | 105.317 / 141.795 | 48 | 48 | 485345 | 41478 | 0.032550207 |
| Trước C | 0.201 / 0.393 | 49.183 / 101.405 | 53.879 / 110.353 | 37 | 37 | 341720 | 29219 | 0.020431410 |
| Trước tổng | 0.218 / 0.441 | 63.219 / 153.323 | 67.971 / 164.582 | 129 | 128 | 1248107 | 103840 | 0.078531353 |
| Sau A | 0.306 / 0.581 | 67.186 / 111.197 | 71.901 / 122.203 | 36 | 36 | 365668 | 34974 | 0.024253936 |
| Sau B | 0.280 / 0.632 | 25.170 / 106.808 | 27.644 / 116.000 | 36 | 36 | 351864 | 28087 | 0.022340650 |
| Sau C | 0.272 / 0.563 | 95.992 / 113.049 | 104.940 / 121.890 | 40 | 40 | 395802 | 38439 | 0.025522880 |
| Sau tổng | 0.280 / 0.632 | 67.186 / 113.049 | 71.901 / 122.203 | 112 | 112 | 1113334 | 101500 | 0.072117466 |

| Đợt và nhóm yêu cầu | Biên nhận | Token vào | Token ra | USD đã ghi |
|---|---:|---:|---:|---:|
| Trước root | 58 | 493336 | 44944 | 0.033431016 |
| Trước child | 52 | 591575 | 51152 | 0.033641565 |
| Trước synthesis | 8 | 54655 | 3069 | 0.002892043 |
| Trước review | 10 | 108541 | 4675 | 0.008566729 |
| Sau root | 53 | 440638 | 44229 | 0.028922096 |
| Sau child | 44 | 538338 | 52241 | 0.033941540 |
| Sau synthesis | 4 | 23200 | 544 | 0.000650912 |
| Sau review | 11 | 111158 | 4486 | 0.008602918 |

Phân nhóm phản hồi theo ngữ cảnh cấp ngân sách và danh mục công cụ gửi đi. `child` là yêu cầu chuyên gia. Với root, `review` có hàm cuối bắt buộc, `synthesis` không có công cụ, `root` là phần còn lại. Root có thể viết câu trả lời khi còn công cụ nên không thể tách hết chi phí tổng hợp, đọc lại và sửa theo ngữ nghĩa.

- 241 yêu cầu đã quyết toán, 240 phản hồi HTTP 200 có chi phí, tổng **0,150648819 USD** theo phản hồi, chưa đối chiếu hóa đơn. A4 trước sửa có một yêu cầu con không có phản hồi, sổ ghi 0 token. Chi phí thực của lần đó chưa biết. Token trên các biên nhận khớp sổ. Đối chiếu root bằng operation ID và token, đối chiếu child theo bộ số token trong từng run vì hook không có operation ID child.
- Mỗi job có đúng một lần nhận. Không còn khoản giữ mở ngoài dòng cấu hình POOL. Trước và sau lần lượt có 18 và 16 lượt bàn giao, 141 và 135 lượt gọi công cụ. Dấu vân tay năm bảng projects, tasks, task_dependencies, blockers, risk_assessments giống giữa sáu bản sao và không đổi sau từng lượt.
- Đếm số lần thừa ngoài lần đầu của cùng tool và cùng đầu vào có kiểu trong một run theo bảng tool_invocations. Trước có 2 ở B2, sau có 4 ở B2 và C2, đều là `risk.read`. Có kiểm tra lại nguồn trong quy trình Risk. Không xem mọi lần trùng đầu vào là lãng phí. Cách đếm này không bao gồm khám phá của root chỉ ghi vào nhật ký.
- A4 trước sửa có phản hồi rỗng ở lần 9, lần 10 tốn 0,000755056 USD. C2 trước có 3 lỗi đối số. C2 sau có một batch bị từ chối ở lần 6 rồi hoàn tất. Không có lượt sửa review gắn `repair_of` trong 30 lượt. Chưa thể ước lượng xác suất khôi phục lỗi native mới qua provider.

## T41 · Rà soát riêng một bản nháp giả lập

[Ba quyết định đã lưu](parallel-agent-t41-agy.jsonl) dùng [cùng câu hỏi, bản nháp và năm dòng còn lại](ablation/parallel_t41.py). Mỗi biến thể chạy một lần độc lập bằng Antigravity CLI `gemini-helium-low`. Chỉ lấy quyết định cấu trúc cuối, kiểm tra schema, nguồn và đoạn trích qua `WorkReview.apply`. Thử nghiệm này tách khỏi 30 lượt ứng dụng.

| Đầu vào | Kết quả |
|---|---|
| Chỉ giữ thông tin điểm hợp luồng | Model dùng ID lượt chạy làm nguồn. Runtime chặn cả hai sửa đổi với `WORK_REVIEW_UNBOUND_EDIT`. |
| Thêm danh sách call ID được phép | Hai sửa đổi hợp lệ. Câu trả lời phân biệt được điều kiện bắt buộc và đường đi, còn thiếu tỷ lệ cụ thể. |
| Thêm số đường theo đích và ví dụ đường tránh | Hai sửa đổi hợp lệ. Trả lời đúng 2 trong 3 đường tới nghiệm thu đi qua callback và vẫn phải hoàn thành callback. |

Bản cuối giữ thông tin này từ đồ thị đã xác minh trong giới hạn kích thước sẵn có. Không cấp lại ID nguồn bị lược. Mọi chỉnh sửa vẫn phải gắn với nguồn và trích dẫn trong bản nháp. Trường hợp không gắn được nguồn tiếp tục dừng an toàn. Chưa có bằng chứng cho thấy lỗi B3 qua OpenRouter cùng nguyên nhân với lần kiểm tra giả lập.

## Quyết định

Giữ cấu hình đang dùng. Chưa đủ 20 lần mỗi cấu hình cho mỗi kịch bản, chưa đạt yêu cầu chất lượng cặp 3 → 4, chưa đo riêng Work + Risk hoặc Risk + Risk chạy song song. Trước khi cân nhắc phát hành cần xử lý lỗi trích dẫn và chỉnh sửa chồng lấn, kiểm tra giới hạn ngữ cảnh khi chuyển từ Work sang Risk, chấm lại các nhận định về đường đi và xác nhận ngưỡng T28. Dừng mở rộng mẫu trả phí vì ca 1 giảm chất lượng ở cả ba cấu hình. Không nới quyền hoặc ngân sách để vượt ngưỡng.
