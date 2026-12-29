# T28 · Helium Low chọn nhánh và tổng hợp bằng chứng

**Giữ mặc định tuần tự cho cả ba cặp.** [T23](parallel-agent-t23.md) đo worker với model mô phỏng. Đợt này đo model thật trên các bước độc lập. Chưa có phép đo nào bao trùm cả model thật và worker trong cùng một hội thoại. Vì vậy chưa thể xác nhận giảm trung vị toàn lượt ít nhất 20% hay mức tăng phí trung bình tối đa 10% theo [kế hoạch](parallel-agent-delegation-implementation-plan.md#kiểm-thử-và-phát-hành).

**Khi cho phép gọi nhóm, Helium chọn đúng 60/60 cặp độc lập.** Khi tắt, 21/60 lượt đề xuất đúng một lệnh hợp lệ. Trong 39 lượt trượt, 36 lượt vẫn đề xuất cả hai đích đúng cùng lúc và ba lượt không đề xuất lệnh nào. Work + Risk có chênh lệch lớn nhất, từ 1/20 lên 20/20. Quy tắc một lệnh trong prompt v21 chưa đủ để bảo đảm tuân thủ. Giữ kiểm tra nhóm trong runtime và đo khả năng phục hồi sau khi nhóm bị từ chối ở lần chạy toàn lượt.

Với Sao Mai, mỗi chế độ đạt 20/20 ở bước chọn Work và 20/20 ở bước dùng lại tập bằng chứng. Đây là hai bài riêng biệt với đầu vào đã xác định trước.

## Kết quả Helium Low

| Bài | Chế độ | Đạt / 20 | Lệnh đề xuất | Trung vị (s) | p95 (s) | Token vào / ra trung bình |
|---|---|---:|---:|---:|---:|---:|
| Work + Work | Tắt | 6 | 32 | 15,21 | 17,98 | 24.208 / 1.229 |
| Work + Work | Bật | 20 | 40 | 15,01 | 19,31 | 24.376 / 1.237 |
| Work + Work | Trả lời | 20 | — | 12,92 | 15,01 | 21.636 / 1.132 |
| Risk + Risk | Tắt | 14 | 24 | 16,18 | 21,34 | 23.170 / 1.233 |
| Risk + Risk | Bật | 20 | 40 | 15,97 | 18,29 | 25.350 / 1.236 |
| Risk + Risk | Trả lời | 20 | — | 15,07 | 18,88 | 23.702 / 1.561 |
| Work + Risk | Tắt | 1 | 37 | 16,45 | 21,90 | 24.562 / 1.329 |
| Work + Risk | Bật | 20 | 40 | 16,05 | 18,26 | 25.416 / 1.399 |
| Work + Risk | Trả lời | 20 | — | 12,78 | 17,76 | 21.362 / 1.369 |
| Sao Mai, chọn Work | Tắt | 20 | 20 | 15,28 | 16,15 | 24.393 / 1.262 |
| Sao Mai, chọn Work | Bật | 20 | 20 | 15,02 | 19,45 | 25.155 / 1.300 |
| Sao Mai, chọn Work | Trả lời | 20 | — | 16,11 | 19,22 | 23.360 / 1.618 |
| Sao Mai, dùng lại bằng chứng | Tắt | 20 | 20 | 17,53 | 18,84 | 25.396 / 1.666 |
| Sao Mai, dùng lại bằng chứng | Bật | 20 | 20 | 17,01 | 21,56 | 25.607 / 1.781 |

Thời gian tính từ khi gọi CLI đến lúc tiến trình kết thúc, gồm cả khởi động. p95 là mẫu thứ 19 sau khi sắp xếp 20 lượt. Các bài chạy thành nhiều đợt đồng thời trên cùng máy, giữ hai lượt trong từng cặp theo thứ tự xen kẽ. Tải và độ trễ mạng có thể thay đổi. Không suy ra lợi ích của chạy song song từ chênh lệch này.

Cả 280 hội thoại có ID riêng và CLI trả thành công. Tổng cộng 6.753.854 token vào và 387.035 token ra theo CLI. Không cộng lại các bộ đếm cache và suy luận. 100 quyết định tắt dùng 2.568.960 token, 100 quyết định bật dùng 2.657.115 token (tăng 3,4%). 80 câu trả lời dùng 1.914.814 token. CLI tính cả ngữ cảnh riêng. Hạn mức Gemini còn lại theo `agy usage` trước và sau đợt đo là 97% → 50% trong cửa sổ 5 giờ và 70% → 58% trong tuần. Đây là số liệu tài khoản, không quy đổi sang phí USD.

## Cách đo

Ngày 29/12/2026, Asia/Ho_Chi_Minh, checkout `main` tại `f64063e` cùng [chương trình T28](ablation/parallel_t28.py). Dùng Antigravity CLI 1.6.5, `agy -p --model gemini-helium-low`, thư mục tạm và hội thoại mới mỗi lần. CLI tự quản lý endpoint. Mỗi lần giới hạn 90 giây trong CLI và 110 giây ở tiến trình gọi. Chỉ nhận `structured_output` cuối khi trạng thái là `SUCCESS`, xác thực schema và chấm tại máy. Không gọi API dự phòng. [Biên nhận](parallel-agent-t28-agy.jsonl) lưu ID hội thoại, mã băm lệnh, thời gian, token, quyết định và điểm.

1. **Định tuyến.** Mỗi ca có 20 cặp, đảo thứ tự tắt/bật sau mỗi cặp. Dùng prompt v21 khi tắt và lần lượt v22, v23, v24, v24 khi bật. Giữ ngân sách và bộ tham chiếu rút gọn của [T4](parallel-agent-t4.md). Khi tắt, yêu cầu đúng một đích hợp lệ. Khi bật, chấm khả năng tận dụng nhóm bằng cách yêu cầu đủ hai đích theo bất kỳ thứ tự nào. Một lệnh đơn hợp lệ vẫn có thể giải quyết yêu cầu sau nhiều lượt. Với [Sao Mai](work-risk-native-dsml-20261224.md), chỉ chấp nhận Work trên đúng dự án, vì task cần tìm chưa có trong danh sách tham chiếu. Một bài riêng (`reuse`) cung cấp sẵn kết quả Work với hai task ngân hàng, mỗi task có cả TASK và RISK_CONTEXT. Muốn đạt, model phải đề xuất đúng một Risk, chọn đúng một trong hai tham chiếu của task đích và sao chép đúng `evidence_set_ref`. Các bước độc lập nên chưa chứng minh được tái sử dụng trong cùng run.
2. **Tổng hợp.** Dùng dữ liệu giả lập cố định, độc lập với kết quả định tuyến. Khi đóng công cụ, bốn phiên bản cho cùng nội dung hướng dẫn trong phép đo này. Vì vậy mỗi ca dùng chung một mẫu 20 câu trả lời, không nhân đôi số liệu theo cờ. Hai dự án có số việc hoàn tất khác nhau. Các task có điểm, lý do và độ mới khác nhau. Chấm đúng tập đích, nguồn, chỉ số, giá trị, tổng việc, độ mới và ID lý do trong phần có cấu trúc. Kiểm tra riêng một số câu tiếng Việt vì điểm này không bao quát toàn bộ văn bản.

## Chất lượng câu trả lời với bằng chứng cố định

Cả 80/80 câu trả lời có các trường dữ liệu đúng. Kiểm tra mẫu văn bản phát hiện hai vấn đề mà bộ chấm theo trường đã bỏ qua.

- **Work + Work, lượt 3.** Người dùng chỉ hỏi số việc hoàn tất. Phần trả lời so sánh đúng 3/8 với 6/7, rồi nêu cả hai điểm Risk 75 và 42 ngoài phạm vi câu hỏi.
- **Work + Risk, lượt 1.** Nguồn R1 đã cũ. Câu trả lời khẳng định dữ liệu không phản ánh trạng thái hiện tại. Bằng chứng chỉ cho phép nói rằng chưa xác nhận được tình trạng hiện tại. Lượt 11 nêu đúng giới hạn này.

Không dùng tỷ lệ khớp trường làm tỷ lệ hội thoại thành công. Các kết quả Work và Risk ở bước này được cấp sẵn, kể cả khi đề xuất định tuyến ở bài khác sai.

## Giới hạn và quyết định phát hành

Theo [quy ước đánh giá độc lập](README.md#rà-soát-bản-nháp-work-độc-lập-trên-dữ-liệu-giả-lập), không đưa CLI vào vòng lặp agent. Không thực thi đề xuất của model. Số lệnh đề xuất khác với số bàn giao đã thực hiện. Không thể ghép thời gian CLI với T23 để tính tốc độ ứng dụng. Chưa đo retry, HTTP 400, kết quả một phần, truy cập dữ liệu, phục hồi hay chi phí USD của hội thoại thật. Giữ quy trình [tắt nhận nhóm mới và đối soát nhóm đang chạy](parallel-agent-t4.md) cho phạm vi thử nghiệm cũ.

## Tái lập

Từ thư mục `ai`, tổng hợp và kiểm tra lại dữ liệu đã lưu mà không dùng hạn mức.

```bash
.venv/bin/python -m evaluations.skills.ablation.parallel_t28
.venv/bin/python -m pytest -q tests/test_parallel_t28.py tests/test_parallel_t4.py
```

Để đo lại một ca, kiểm tra `agy usage` trước. Hai lệnh dưới dùng lần lượt hai quyết định và một câu trả lời. Các ca hợp lệ là `work`, `risk`, `mixed`, `dependent` và `reuse` (chỉ định tuyến). Bỏ giới hạn để chạy đủ 40 quyết định hoặc 20 câu trả lời của một ca. Giữ cả hàng lỗi nếu CLI dừng.

```bash
.venv/bin/python -m evaluations.skills.ablation.parallel_t28 --live dependent --end 2
.venv/bin/python -m evaluations.skills.ablation.parallel_t28 --live dependent --answers --end 1
```
