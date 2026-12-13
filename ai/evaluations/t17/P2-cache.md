# P2 · Đánh giá cache checkpoint và khả năng phục hồi

Ngày 13/12/2026, sau [P1](P1-cache.md) tại `6050873`. **Giữ checkpoint trong PostgreSQL, tiếp tục tắt cache payload Redis theo mặc định và giữ cache đếm token cục bộ cho T6b.**

## Kết quả

Mỗi ô là trung vị của 5 giá trị p50 / trung vị của 5 giá trị p95, tính bằng ms. Mỗi đợt có 24 mẫu cho mỗi ô, đổi thứ tự đo sau từng vòng và kiểm tra kết quả bằng nhau. P95 nội suy inclusive trong từng đợt. [Số liệu từng đợt](p2-cache.csv) gồm 1.080 lượt đọc và 480 lần đếm token. Không dùng số liệu này để suy ra độ trễ chat hoặc tỷ lệ hit thực tế.

| Phép đo | PostgreSQL | Có sẵn trong cache | Cache trống |
|---|---:|---:|---:|
| Payload 1 KiB | 14,786 / 27,752 | 15,261 / 23,080 | 17,352 / 29,244 |
| Payload 48 KiB | 13,348 / 26,589 | 13,394 / 24,881 | 16,391 / 32,453 |
| Checkpoint 1.116 byte | 12,698 / 16,205 | 12,301 / 14,911 | 14,311 / 17,961 |
| S3, 11.649 token | — | 1,441 / 2,173 | 22,423 / 27,463 |
| S3, 17.814 token | — | 1,807 / 2,429 | 34,577 / 44,049 |

- **Checkpoint.** [Worker](../../../backend/app/modules/assistant/adapters/tool_loop_runtime.py) đọc trạng thái trong `_prepare_history` rồi chuyển checkpoint cho runner. Lượt mới chưa có checkpoint để tái sử dụng. Khi khôi phục, cần kiểm tra quyền, con trỏ hiện tại và hạn dùng trong PostgreSQL. Cache có sẵn nhanh hơn ở 4/5 đợt, chênh lệch p50 tổng hợp chỉ 0,397 ms. Cache trống chậm hơn ở cả 5 đợt. Chưa có bằng chứng đủ nhiều lần đọc cùng phiên bản để bù chi phí nạp hoặc ghi theo từng lần thay checkpoint.
- **Payload.** Đọc từ Redis giảm tải JSONB nhưng vẫn phải xác minh quyền, header, giải mã và tính fingerprint. P50 khi có sẵn dữ liệu chỉ cải thiện ở 2/5 đợt với 1 KiB và 3/5 đợt với 48 KiB. Khi trống, cả 10 phép so sánh theo đợt đều chậm hơn. Cần đo tỷ lệ đọc lặp và tải cơ sở dữ liệu trước khi bật rộng.
- **Token.** Cùng prompt đã render giúp giảm khoảng 94–95% thời gian đếm trên hai mẫu. Đo toàn bộ `DeepSeekCounter.count`, gồm render và băm, luân phiên xóa cache và đo lại. Mọi lần trả đúng số token. Không gọi provider hoặc thay cấu hình worker.

## Mất kết nối và giới hạn

[Ca tích hợp](../../../backend/tests/test_session_cache_integration.py) ngắt pool riêng của client test sau khi nạp Redis, chuyển sang cổng loopback từ chối kết nối rồi khôi phục pool cũ. PostgreSQL vẫn phục vụ nội dung cũ và mới, lưu một event và checkpoint mới. Hai recorder cùng đọc được checkpoint mới nhất. Sau ba lỗi, cache tạm ngừng gọi Redis. Dịch đồng hồ kiểm thử thêm 5,1 giây để kiểm tra nạp lại và đọc trúng cache. Không dừng dịch vụ Redis dùng chung.

Đợt đo đầu tiên bị loại vì thao tác ghi Redis của nhánh checkpoint trống trả về false. Adapter không trả nguyên nhân cụ thể. Năm đợt đầy đủ tiếp theo đều đạt, không đổi timeout. Độ trễ trên máy phát triển dao động lớn. Chẳng hạn p50 PostgreSQL của checkpoint từ 11,488 đến 23,241 ms.

Payload là chuỗi hex giả lập. Các lần đọc dùng recorder thật và namespace riêng cho từng lần đo cache trống. Checkpoint dùng fixture khởi tạo, mã hóa Fernet với khóa ngẫu nhiên và TTL 60 giây chỉ trong phép thử. Nhánh thử nghiệm đọc cùng trạng thái PostgreSQL, xác minh header còn hiệu lực và fingerprint khi hit, ghi cache sau commit khi miss. Không đưa checkpoint vào cache ứng dụng. Chưa đo checkpoint lớn, tải đồng thời hoặc phân vùng mạng kéo dài.

## Chạy lại

Trong backend, đặt `APP_DATABASE_URL` tới PostgreSQL test đã migrate và `REDIS_TEST_URL` tới Redis test riêng. Bỏ `RUN_SESSION_BENCHMARK` để chỉ chạy ca mất kết nối.

```bash
RUN_POSTGRES_INTEGRATION=1 RUN_REDIS_INTEGRATION=1 RUN_SESSION_BENCHMARK=1 \
  uv run --locked python -m pytest -qs tests/test_session_cache_integration.py
```

Trong ai, chuẩn bị thư mục assets theo [T10](T10.md). Chạy mỗi lệnh 5 lần để so sánh.

```bash
uv run --locked --with tokenizers==0.23.3 --with jinja2==3.1.6 \
  python evaluations/t17/long_history.py "$assets" --benchmark
```
