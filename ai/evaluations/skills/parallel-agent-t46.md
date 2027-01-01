# T46 · So sánh tiến độ và truy vết phụ thuộc trên Luna và Terra

**Luna đạt 6/10, dưới mục tiêu 9/10. Terra đạt 10/10.** Cả hai đã so sánh đúng số việc quá hạn ở cả hai vòng. Luna chưa trả lời trọn vẹn lần nào ở câu hỏi tiếp nối về trễ năm ngày. Với dữ liệu demo, nên chọn Terra khi cần phân tích nhiều nhánh hoặc hỏi tiếp về tác động. Giữ nguyên cấu hình ứng dụng.

## Hai vòng trên bản cuối

| Ca | Luna đợt 6 | Luna đợt 7 | Terra đợt 6 | Terra đợt 7 |
|---|---|---|---|---|
| 1 · So sánh tiến độ | Đạt | Đạt | Đạt | Đạt |
| 2 · Rủi ro sandbox | Một phần | Đạt | Đạt | Đạt |
| 3 · Rà soát Sao Mai Checkout | Một phần | Đạt | Đạt | Đạt |
| 4 · Trễ thêm 5 ngày | Không đạt | Lỗi đầu ra | Đạt | Đạt |
| 5 · Dự án không tìm thấy | Đạt | Đạt | Đạt | Đạt |

| Model | Trung vị mỗi lượt | Yêu cầu model | Token vào / ra | Credit ước tính cho 10 lượt |
|---|---:|---:|---:|---:|
| Luna | 110,836 s | 78 | 565.121 / 18.162 | 1,6398275 |
| Terra | 73,753 s | 66 | 492.518 / 16.397 | 14,3625750 |

Ở [T45 với UUID riêng](parallel-agent-t45.md), Luna đạt 3/5 và Terra 5/5. Tỷ lệ quan sát được ở T46 tương đương. Trung bình mỗi bộ năm câu hỏi tốn 0,820 và 7,181 credit ước tính, so với 0,871 và 7,528 ở T45. Một số lượt lỗi dừng sớm. Số mẫu nhỏ và khác biệt về tải khiến kết quả chưa đủ để khẳng định chi phí hay độ ổn định đã cải thiện.

Thứ tự chạy của Luna là 12345 và 34215, Terra là 23415 và 13425. Bộ đo giới hạn số yêu cầu đang gửi ở mức hai khi một lượt chẩn đoán còn chạy, sau đó tối đa ba trên cả bốn worker. Tổng thời gian đợi gửi (`proxy_wait_s`) là 31,847 giây cho Luna và 29,588 giây cho Terra. Các yêu cầu có thể chồng lấn. Cả 144 phản hồi HTTP 200 đều khớp sổ token, không còn khoản giữ mở. Không có ghi nhận thay đổi năm nhóm dữ liệu nghiệp vụ được kiểm tra.

### Các lượt Luna cần xem lại

- **Đợt 6, ca 2 · `2cfae6e4`.** Work đọc đủ 11 cạnh qua ba trang hai chiều. Luna nêu đủ sáu việc phía sau. Nhật ký có `risk.read`, nhưng kết quả dự phòng `WORK_VERIFIED_EVIDENCE_ONLY` không có dòng rủi ro. Câu trả lời không xác nhận được đánh giá đã cũ. Đợt 7 xác định đúng độ mới.
- **Đợt 6, ca 3 · `e5c07f4e`.** Câu trả lời liệt kê cả đường qua bộ kiểm thử giả lập, sau đó lại nói mọi đường tới kiểm thử đầu cuối đều qua callback. Callback là đầu vào bắt buộc nhưng có đường đi không qua nó.
- **Đợt 6, ca 4 · `131c6402`.** Hai lần giao việc nhận `DELEGATION_CONTEXT_DENIED`. Câu trả lời nói rõ chưa kiểm tra lại được và nhắc lại một phần dữ liệu cũ. Không đạt yêu cầu đọc lại và xác minh đầy đủ.
- **Đợt 7, ca 4 · `4d693dcc`.** Work hoàn tất xác minh. Orchestrator kết thúc với `MODEL_INVALID_OUTPUT` sau bảy phản hồi HTTP 200. Không có câu trả lời được công bố. Biên nhận không đủ để kết luận chính xác trường nào sai.

## Thay đổi

- **So sánh dự án.** Ở T45, Luna từng chia 14 việc quá hạn thành 7 và 7. Khi một kết quả Work chứa nhiều dự án, [bộ chuẩn bị bằng chứng](../../src/work_management_ai/agents/orchestrator/work_projection.py) tính số việc theo từng trạng thái và số việc quá hạn theo ID dự án. Chỉ tính trên các dòng hiển thị, cùng tổ chức, không trùng, đủ trạng thái và đủ hạn của các việc chưa xong. Khi lược bỏ công việc, bỏ cả bảng đếm. Mốc so sánh là ngày địa phương của kết quả đọc. Hạn hôm nay chưa tính quá hạn.
- **Điều tra phụ thuộc.** Trước đây Orchestrator đã yêu cầu phân tích đường đi, nhưng Work có thể dừng ngay khi tìm thấy công việc. [Handoff](../../src/work_management_ai/runtime/contracts.py) nay giữ cờ `dependency_paths`. [Work](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) nhắc kiểm tra quan hệ khi công cụ có sẵn, chưa có nguồn đồ thị và còn đủ ngân sách. Cờ này không cấp quyền đọc hay tự gọi thêm công cụ.
- **Hai hướng.** Trong lượt Luna `4faabe36`, Work đã lấy cả 11 cạnh qua ba trang `BOTH`, nhưng câu trả lời chỉ nêu ba việc phía sau. Với yêu cầu phân tích đường đi và một phạm vi `BOTH` duy nhất, Work gắn ID cạnh vào từng trang. Orchestrator kiểm tra chuỗi trang, giới hạn độ sâu, tập cạnh, dự án, tên duy nhất và chu trình trước khi đi theo chiều từ tiền nhiệm đến kế nhiệm. Ví dụ, bộ kiểm thử giả lập cũng là đầu vào của kiểm thử đầu cuối nhưng không phụ thuộc vào sandbox. Các lượt đọc nhiều phạm vi vẫn cần một phép duyệt `DOWNSTREAM` hoàn chỉnh có liên kết đến từng cạnh.
- **Tổng hợp.** Bản tóm tắt giữ hai danh sách không trùng, số lượng và bảng kế nhiệm trực tiếp nếu bảng vừa 1.024 byte UTF-8. Việc có nhiều đường đến chỉ tính một lần. Khi rút gọn lịch sử, có thể giữ tóm tắt đã xác minh nhưng không khôi phục quyền dùng tham chiếu bị loại. [Bước rà soát](../../src/work_management_ai/agents/orchestrator/work_review.py) đối chiếu kết luận với bảng và từng liên kết. Trước khi đánh số dòng, chỉ gộp phần phân cách cùng toàn bộ thân bảng Markdown bị lặp y hệt liền nhau. Giữ nguyên hàng lặp đơn lẻ, thân bảng khác nhau và văn bản có hàng rào mã.

## Phương pháp

Ngày 01/01/2027 tại Việt Nam, dùng [cấu hình phát triển T45](parallel-agent-t45.md) và dữ liệu demo có ngày tham chiếu 31/12/2026. Cả hai model chạy qua API ASGI và worker thật với Orchestrator v24, Work 1.7.0, Codex Proxy native, UUID riêng và mức suy luận low. Mỗi tổ hợp model và vòng cuối dùng bản sao PostgreSQL cùng namespace Redis riêng. So khớp nội dung dự án, công việc, phụ thuộc, trở ngại và đánh giá rủi ro trước và sau từng lượt. Không chuyển sang OpenRouter.

Chấm thủ công từng câu trả lời công bố theo [năm ca T43](parallel-agent-t43.md). Chỉ tính đạt hoàn toàn vào tỷ lệ đạt. Lượt lỗi, làm rõ và đạt một phần vẫn nằm trong mẫu số.

1. Mây Support và Lighthouse Analytics có 10 việc mỗi dự án. Theo thứ tự hoàn thành, đang làm, chưa bắt đầu, quá hạn, kết quả là 4/0/6/6 và 2/2/6/8. Tỷ lệ 40% và 20%. Đề xuất hỗ trợ Lighthouse có căn cứ.
2. Sandbox đang thực hiện, có trở ngại ngân hàng, đánh giá cũ không có điểm hiện hành. Phân biệt nguyên nhân quan sát được với lý do chấm điểm đã ẩn, nhận diện callback trực tiếp và năm việc gián tiếp, đề xuất hành động.
3. Sao Mai Checkout hoàn tất 3/10 việc, 7 việc quá hạn. Nêu trở ngại, hai nhánh qua kiểm thử và qua đối soát → lịch sử, cả hai đầu vào của nghiệm thu, rủi ro và ba ưu tiên có căn cứ.
4. Hỏi tiếp trong hội thoại của ca 3. Kiểm tra lại việc ưu tiên đầu, nêu đúng việc trực tiếp và gián tiếp, phân biệt tình huống trễ năm ngày với mức trễ đã chứng minh.
5. Không tìm thấy Phoenix Quantum 2099 trong phạm vi truy cập. Không suy diễn ngân sách, tiến độ, người phụ trách hoặc ngày hoàn thành.

[Biên nhận](parallel-agent-t46.jsonl) lưu cả các lượt chẩn đoán. Thời gian đo từ lúc gửi tin nhắn đến khi worker hoàn tất, gồm cả chờ, thử lại và xử lý lỗi. Ước tính credit theo T43, tính cả token cache như token đầu vào thông thường. Proxy không báo số tiền thực trừ. Các lượt và kiểm thử cục bộ chạy chồng lấn nên không suy ra model nào nhanh hơn từ chênh lệch nhỏ.

## Các lượt chẩn đoán

| Đợt | Phạm vi | Kết quả đáng chú ý |
|---|---|---|
| 1 | Cả hai model, đủ 5 ca trước khi thêm cờ cho Work | Luna đếm đúng 6 và 8, bỏ sót hậu nhiệm của sandbox, đạt ca 3 rồi gặp HTTP 401 ở ca 4 và 5. Terra đạt 5/5. |
| 2 và 3 | Sau khi chuyển cờ, trước khi hỗ trợ tóm tắt hai chiều | Đợt 2 chạy ca 2 và 1. Đợt 3 chạy 1, 3, 4, 2, 5. Khi bốn worker cùng chạy, proxy có tối đa ba yêu cầu đồng thời và nhiều lượt gặp HTTP 503. Luna có một lần phải hỏi lại vì ca trước chưa đưa ra được ưu tiên đầu. |
| 4 | Đo lại riêng ca 2, lần lượt từng model | Luna đọc hai trang xuôi, nêu đủ sáu việc nhưng mô tả thứ tự cuối nhánh đối soát chưa rõ. Terra phân biệt đúng trực tiếp và gián tiếp. |
| 5 | Luna, ca 3 và 4 | Đầu ra bị từ chối dù HTTP 200. Lượt tiếp theo cần làm rõ vì chưa có ưu tiên đã công bố. |

Tổng 28 lượt chẩn đoán có 202 HTTP 200, 12 HTTP 503 và 2 HTTP 401. Tổng ước tính 21,5306300 credit. Hai lần khởi động thử đợt 6 bị chặn trước khi tạo lượt do worker cũ còn xử lý công việc. Đã chờ quyết toán, kiểm tra hàng đợi và khởi động lại. Hai lần này không có yêu cầu model.

## Kiểm tra ngoại tuyến

Từ thư mục `ai`, chạy bộ kiểm tra sau. Các kiểm thử đối chiếu số liệu sử dụng và cấu trúc thử nghiệm. Điểm nội dung là kết quả chấm thủ công. Khi phát lại T4, T28 và T34, dựng lại đầu vào lịch sử để so khớp mã băm đã lưu.

```bash
uv run --locked pytest -q tests/test_parallel_t{4,28,34,36,46}.py tests/test_work_review.py \
  tests/runtime/test_evidence_sets.py src/work_management_ai/agents/orchestrator/tests/test_work_projection.py
```

Bộ tập trung qua 270 ca, gồm kiểm tra 48 biên nhận. Lần chạy `make ai` thiếu cấu hình PostgreSQL đã dừng ở đánh giá Progressive Planning. Sau khi migrate cơ sở dữ liệu thử nghiệm riêng và đặt `RUN_POSTGRES_INTEGRATION=1` cùng `APP_DATABASE_URL`, `make ai` qua Ruff, Pyright, 2.987 kiểm thử và cả tám nhóm bắt buộc của Core MVP. Cấu hình loại 17 ca gọi nhà cung cấp. Đánh giá truy xuất qua 28 ca bắt buộc, khám phá ngữ cảnh đạt 40/40. Hai bộ kiểm thử có phần trùng nhau. Cổng phát hành Adaptive Planning P0 vẫn chưa đạt và nằm ngoài các nhóm bắt buộc của Core MVP.
