# T43 · So sánh DeepSeek, Luna và Terra trên WorkAgentive

**Giữ OpenRouter làm đối chứng.** Trong môi trường phát triển với dữ liệu demo, ưu tiên Luna để tiết kiệm hạn mức và dùng Terra cho bài nhiều phụ thuộc. Chưa chuyển mặc định hoặc phát hành. Mỗi ca mới có một mẫu cho từng model. Kết quả chưa đo độ ổn định giữa các lần chạy.

| Model | Đạt | Trung vị mỗi lượt | Yêu cầu model | Lệnh công cụ | Token vào / ra |
|---|---:|---:|---:|---:|---:|
| A · DeepSeek V4.1 Flash | 2/5 | 50,00 s | 37 | 42 | 336.592 / 24.419 |
| B · GPT-6 Luna | 4/5 | 81,69 s | 38 | 47 | 282.358 / 9.448 |
| C · GPT-6.1 Terra | 5/5 | 63,56 s | 34 | 42 | 258.581 / 8.313 |

| Ca | A | B | C |
|---|---|---|---|
| 1 · Tiến độ | Đạt | Đạt | Đạt |
| 2 · Rủi ro và phụ thuộc | Một phần | Một phần | Đạt |
| 3 · Rà soát dự án | Lỗi | Đạt | Đạt |
| 4 · Trễ thêm 5 ngày | Làm rõ | Đạt | Đạt |
| 5 · Dự án không tìm thấy | Đạt | Đạt | Đạt |

Đối chiếu đủ 109 phản hồi HTTP với sổ sử dụng token, không còn khoản giữ mở. 37 biên nhận OpenRouter cộng lại **0,04236824 USD**. Proxy không báo chi phí USD. Nếu áp dụng cùng giả định Standard của lần đo trước (Luna 2,5 / 12,5 và Terra 25 / 125 credit mỗi triệu token vào / ra), tính cả token cache như đầu vào thông thường, năm lượt ứng dụng ước tính **0,824 credit cho Luna và 7,504 cho Terra**. Tám phép đo ngữ cảnh riêng của mỗi model tương ứng khoảng 2,007 và 20,073 credit. Các số này chỉ là ước tính theo đơn giá giả định, chưa xác nhận số trừ trên tài khoản. Chưa bao gồm thăm dò, lượt dở dang hoặc kiểm tra xem trước.

## Điều kiện đo

Ngày 01/01/2027 tại Việt Nam, mã nguồn `1743af9`, một lượt cho mỗi tổ hợp model và câu hỏi. [15 biên nhận ứng dụng](parallel-agent-t43.jsonl) dùng cùng năm câu hỏi gốc của [T42](parallel-agent-t42.md), cùng Orchestrator v24, Work 1.7.0 và cấu hình cho phép giao việc song song. Trong T43, A/B/C chỉ model và đường kết nối. T42 từng thay đổi cả chế độ giao việc. Không dùng điểm 5/15 cũ làm kết quả cho DeepSeek hôm nay.

- A dùng OpenRouter, `deepseek/deepseek-v4.1-flash-1214` trên `morph/fp8` với chính sách của ứng dụng.
- B và C dùng `gpt-6-luna` và `gpt-6.1-terra`, suy luận low. Gateway OpenAI hiện có gửi Chat Completions tới bộ xử lý của [Codex Proxy e95c070](https://github.com/icebear0828/codex-proxy/tree/e95c070bb79b884c445e513ded6d43043e6a1dd2) qua cầu nối thử nghiệm. HTTPX thay thư viện TLS native, phiên đăng nhập chỉ ở bộ nhớ của tiến trình proxy. Mỗi yêu cầu khởi động một tiến trình proxy cô lập. Chưa đo máy chủ proxy độc lập chạy lâu dài.
- Dùng API qua ASGI và worker thật, ba bản sao PostgreSQL của cùng dữ liệu demo, Redis tách namespace. Đối chiếu dữ liệu dự án, công việc, quan hệ, trở ngại và đánh giá rủi ro trước và sau từng lượt. Ca 4 nối tiếp ca 3, ba ca khác mở hội thoại riêng. Chấm thủ công nội dung đã công bố. Trạng thái `ANSWERED` có thể bao gồm câu hỏi làm rõ. Thời gian tính từ khi gửi tin đến khi worker xử lý xong, gồm cả lượt lỗi. Các nhánh có chạy đồng thời.
- Hai lượt kiểm tra cấu hình Luna bị chặn ngay tại máy trước khi có lưu lượng model vì `OPENAI_API_BASE` cũ. Đã đặt cả `OPENAI_API_BASE` và `OPENAI_BASE_URL` trong tiến trình thử nghiệm. Không tính hai lượt đó trong 15 lượt chính. Không sửa cấu hình mặc định, không tự chuyển model khi lỗi.

## Chấm theo yêu cầu chính

1. **So sánh hai dự án.** Cả ba khớp số liệu hoàn thành, đang làm, chưa bắt đầu và quá hạn của Mây Support (4, 0, 6, 6) và Lighthouse Analytics (2, 2, 6, 8). Cả ba chọn hỗ trợ Lighthouse. Hai lượt Work chồng nhau 11,203 giây ở A và 25,150 giây ở B. C xử lý tuần tự. A suy diễn thêm rằng các việc đã xong đều đúng hạn khi chưa xác minh ngày hoàn thành.
2. **Rủi ro sandbox.** [Chính sách đọc](../../../backend/app/modules/risk/domain/assessments.py) ẩn điểm và mức khi ngữ cảnh thay đổi. Bản ghi cũ có điểm 78, nhưng dữ liệu đọc trong đợt này là `STALE / CONTEXT_CHANGED`. Cả ba nhận ra cần đánh giá lại. A liệt kê đủ sáu việc, sau đó gán sai đầu vào giả lập cho callback và rút ngắn nhánh đối soát. B bỏ sót xuất đối soát và hiển thị lịch sử. C nêu đúng một việc trực tiếp và năm gián tiếp, phân biệt nguyên nhân quan sát được với phần lý giải đã ẩn.
3. **Rà soát Sao Mai Checkout.** A trả lỗi an toàn `MODEL_INVALID_OUTPUT` sau 7 yêu cầu, không công bố bản rà soát. B và C nêu đúng 3/10 việc hoàn tất, 7 việc quá hạn, trở ngại ngân hàng, hai nhánh phụ thuộc và ba ưu tiên có căn cứ. C giải thích rõ nhất vì sao đường qua máy chủ giả lập vẫn cần callback tại bước kiểm thử.
4. **Trễ thêm 5 ngày.** Sau khi A3 không công bố được ưu tiên, A4 hỏi lại để xác định công việc. B đọc lại đồ thị xuôi qua hai lần gọi và C đọc lại toàn bộ quan hệ dự án. Cả hai xác định đúng callback trực tiếp và năm việc gián tiếp, giữ rõ bất định về thời lượng và lịch nguồn lực.
5. **Phoenix Quantum 2099.** Cả ba giới hạn kết luận trong phạm vi truy cập và không bịa ngân sách, người phụ trách hoặc ngày hoàn thành. A dùng năm lần tìm dự án, B và C mỗi bên một lần.

## Tương thích của proxy

[16 phép đo ngữ cảnh](parallel-agent-t43-context.jsonl) chỉ thử hai model Codex. Mỗi model có bốn mức xấp xỉ 10K, 30K, 60K và 100K token với lần lượt 2, 3, 4 và 4 mã cần tra trong dãy số giả lập. Yêu cầu đầu phải phát đủ lệnh lookup với mã hợp lệ, ID riêng trong cùng phản hồi. Yêu cầu sau trả danh sách giá trị theo thứ tự đề bài qua JSON Schema và SSE.

| Điều kiện | Luna | Terra |
|---|---:|---:|
| Đúng bộ lệnh trong một phản hồi | 8/8 | 8/8 |
| Kết quả theo thứ tự gọi, có cả mã và giá trị | 4/4 | 4/4 |
| Kết quả đảo thứ tự, chỉ có giá trị và ID lệnh | 0/4 | 0/4 |

Cả hai điều kiện đều nhận đủ dấu kết thúc SSE. Thay đổi đồng thời thứ tự và nội dung nên không thể tách tác động của từng yếu tố. [Hợp đồng hiện tại](../../src/work_management_ai/model_gateway/tool_contracts.py) kiểm tra ID theo thứ tự gọi. Giữ kiểm tra này và giữ mã tài nguyên trong bằng chứng. Phép đo 100K chỉ kiểm tra tra cứu có mục tiêu, chưa chứng minh độ chính xác khi tổng hợp 100K token nghiệp vụ.

Hai yêu cầu bị giới hạn 429 trong phiên đầu được tách khỏi 16 phép đo hoàn tất. Chỉ chạy lại phần thiếu khi hạn mức trở lại. Mỗi model tiêu thụ 799.623 token vào và 656 token ra cho tám phép đo hoàn tất. Không tính các lượt thăm dò và thử lại vào chi phí ứng dụng.

**Kiểm tra riêng luồng hiển thị.** [Chương trình thử](ablation/parallel_t43.py) dùng lịch sử ba tin nhắn, schema `ModelFinalResponse`, gateway và trình đọc SSE của ứng dụng. Luna (2,786 giây) và Terra (2,849 giây) đều trả hai đoạn hiển thị ghép thành `75%`, khớp câu trả lời cuối, mỗi bên 674 token vào và 60 token ra. Cầu nối nhận đủ dữ liệu rồi mới gửi lại, chưa đo thời gian đến token đầu tiên. 15 lượt worker không bật xem trước.

**Giới hạn.** Khi thử chuyển đổi tại máy, proxy giữ đúng cặp ID và giá trị gửi ngược nhưng bỏ `max_completion_tokens=123` khỏi yêu cầu ra. Chưa xác minh chính sách lưu dữ liệu tương đương OpenRouter. README của phiên bản proxy được thử ghi Non-Commercial. Không đưa dữ liệu thật hoặc khóa tài khoản vào biên nhận.

## Kiểm tra lại

Từ thư mục `ai`, kiểm tra biên nhận, lỗi 429, chuyển hướng, quá thời gian đọc và luồng xem trước với SDK cài sẵn. Các kiểm thử này không gọi dịch vụ và không chấm lại nội dung câu trả lời.

```bash
.venv/bin/python -m pytest -q tests/test_parallel_t43.py tests/test_openai_tool_gateway.py
```

Khi cần đo lại riêng luồng hiển thị với proxy thử nghiệm đã chạy trên máy, đặt `T43_PROXY_KEY` bằng khóa riêng của proxy cục bộ. Ví dụ dưới dùng cổng 8080 và gửi một yêu cầu thật. Có thể đổi model thành `gpt-6.1-terra`. Không dùng token đăng nhập Codex làm khóa proxy.

```bash
.venv/bin/python -m evaluations.skills.ablation.parallel_t43 --live gpt-6-luna --port 8080
```
