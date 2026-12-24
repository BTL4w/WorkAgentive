# Đo token DeepSeek 1214 trên OpenRouter

25/12/2026 · [Giai đoạn B](dynamic-context-budget-implementation-plan.md) · Đối chứng ban đầu `3793c27`

**Quyết định giữ cận byte khi chọn tuyến tự động.** Bộ đếm cục bộ 1214 đã qua thử nghiệm trên các mẫu bên dưới. Chưa có biên sai số được xác minh cho mọi endpoint, định dạng sửa lỗi hoặc mức sinh tối đa thực tế. Không đặt margin 1214 bằng 0. Tiếp tục D theo kế hoạch.

## Nguồn và phạm vi

Đã tải [tokenizer và chat template chính thức](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214/tree/1589ebaad349c28fa53ee02584ff0b48c1728522) theo revision cố định. Tokenizer trùng SHA-256 với 1017, chat template khác. [Hồ sơ](../../src/work_management_ai/model_gateway/deepseek_counter.py) khóa cả hai digest trước khi đọc. Không chạy mã Python từ kho model.

Cấu hình hiện tại dùng OpenRouter, DeepSeek V4.1 Flash 1214, native tool calling, reasoning low, endpoint để trống. [OpenRouter chọn nhà cung cấp theo từng request](https://openrouter.ai/docs/guides/routing/provider-selection). Danh sách [endpoint công bố](https://openrouter.ai/api/v1/models/deepseek/deepseek-v4.1-flash-1214/endpoints) có giới hạn đầu ra khác nhau. Tên nhà cung cấp trong response không xác nhận được backend cụ thể trước khi gửi.

Hồ sơ 1017 tiếp tục dùng tuyến cố định `sail-research/fp4` và cấu hình cũ. Không thay đổi Compose hay biến môi trường của worker. Chỉ cấp bộ đếm mới cho từng run khớp cấu hình đã hiệu chuẩn. Khi đo thất bại, dựng lại bằng cận byte. Áp dụng đồng thời giới hạn request và số dư run, kiểm tra lại nếu số dư giảm trước khi gửi.

## Kết quả đo

[12 biên nhận đã rút gọn](dynamic-context-1214.csv) theo thứ tự tiếng Việt, tiếng Anh, JSON, UUID, mô tả dài và lịch sử gọi tool với 12 schema. Sai số bằng prompt token thực trừ số đếm cục bộ. p95 dùng trị tuyệt đối và hạng gần nhất làm tròn lên.

| Tập | Sai số có dấu | Đếm thiếu lớn nhất | p95 | Thiếu usage | Đổi nhà cung cấp trong tập |
|---|---|---:|---:|---:|---:|
| Hiệu chuẩn | 0, 0, 0, 0, 0, −1 | 0 | 1 | 0/6 | 2 |
| Kiểm tra độc lập | 0, 0, 0, 0, 0, −1 | 0 | 1 | 0/6 | 2 |

Cả 12 response khớp model. Tổng chi phí ghi nhận 0,0004656845 USD. Có 4 nhà cung cấp và 5 lần đổi tính cả ranh giới hai tập. Mẫu dùng dữ liệu tổng hợp, giới hạn 32 token sinh và lọc giá. Giới hạn này có thể ảnh hưởng tập tuyến. Không dùng kết quả để suy ra giới hạn sinh cho request thật. So sánh với transport giả lập bao gồm payload text, tool, lịch sử, tùy chọn định tuyến và repair có schema. Repair chưa có bộ đếm được xác nhận.

Đo riêng [hai fixture Work + Risk](dynamic-context-baseline.md) bằng template 1214 cho kết quả 14.034 → 19.641 và 14.195 → 19.117 token từ bản thu gọn đến bản đầy đủ. Trùng số đo 1017 trên hai mẫu này. Đây là phép đo offline, không gửi fixture và không đánh giá câu trả lời live.

## Tái hiện từ thư mục ai

```bash
assets="$HOME/.cache/workagentive/deepseek-v4.1-flash-1214"
mkdir -p "$assets"
revision=1589ebaad349c28fa53ee02584ff0b48c1728522
for file in tokenizer.json chat_template.jinja; do
  curl -fsSL "https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214/resolve/$revision/$file" -o "$assets/$file"
done
.venv/bin/python tests/fixtures/context_calibration.py "$assets"
.venv/bin/python tests/fixtures/context_replay.py --observe-1214 "$assets"
.venv/bin/python tests/fixtures/context_replay.py ~/.cache/workagentive/deepseek-v4.1-flash-1017
```

Lệnh đo mặc định không gửi request. Thêm `--live` vào lệnh `context_calibration.py` để chạy 12 mẫu tính phí khi đã có `OPEN_ROUTER_API` trong môi trường. Không lưu prompt, bí mật, câu trả lời hoặc nội dung suy luận trong báo cáo.

## Vận hành và quay lui

- 1214 chỉ chạy trong hai lệnh đo ở trên. Worker giữ cận byte và ghi `ROUTES_UNVERIFIED` khi chọn tuyến tự động hoặc `ENDPOINT_UNCALIBRATED` khi chỉ định endpoint 1214.
- Để tắt bộ đếm 1017 trong Compose, trỏ `APP_AI_DEEPSEEK_ASSETS` ở máy chủ đến một thư mục trống riêng rồi tạo lại worker. Khôi phục thư mục 1017 đã xác minh và tạo lại worker để bật lại. Không cần sửa model hoặc endpoint.
- Mỗi lần dựng request theo byte, runtime lấy mức nhỏ hơn giữa hạn mức request và số dư có giới hạn. Trước khi đặt chỗ, runtime kiểm tra lại kích thước các mục đã ghép cùng schema và phần dự phòng 512 byte. Nếu vượt hạn mức request, runtime trả `HISTORY_LIMIT`. Nếu chỉ vượt số dư mới, runtime trả `BUDGET_EXHAUSTED`. Dữ liệu chẩn đoán không tham gia quyết định này.

## Kiểm thử ngày 25/12/2026

Bộ kiểm tra trong kế hoạch qua 607 ca AI và 47 ca backend. Sau khi tách kiểm tra trước lúc gửi khỏi dữ liệu chẩn đoán, đã chạy lại 14 ca tích hợp PostgreSQL và Redis cách ly về lịch sử, cache và phát trực tiếp bản xem trước, tất cả đều qua. Ruff và Pyright đạt trên các tệp Python thay đổi. Kết quả 1017 trùng đối chứng khi bỏ thời gian đo. Cả 12 số đếm offline 1214 khớp cột `estimate` trong CSV.
