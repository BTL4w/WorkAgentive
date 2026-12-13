# P1 · Cache nội dung phiên và kết quả đếm token

Mốc đối chứng là P0 tại `b38bad4`. P1 áp dụng cho Orchestrator dùng tool loop. Không cần migration.

## Redis trên worker

Mặc định tắt. Cấu hình `APP_REDIS_URL`, `APP_REDIS_NAMESPACE` và cấp cùng một khóa Fernet riêng qua `APP_SESSION_CACHE_KEY` cho các worker cùng môi trường. Dùng kho bí mật của môi trường triển khai. Không dùng lại khóa của dịch vụ khác. Để tắt, bỏ biến khóa hoặc để trống và khởi động lại worker. Không cần bật cache workload. Khi đổi khóa, các bản ghi cũ trở thành cache miss.

- Service kiểm tra quyền truy cập trong PostgreSQL trước khi tra cache. Khóa Redis phân biệt môi trường, tổ chức, thành viên, hội thoại, lượt, run và payload.
- Lần đọc đầu tải từ PostgreSQL và chỉ ghi sau khi transaction thành công. Redis giữ bản mã của nội dung bất biến kèm metadata, tối đa 300 giây và giới hạn theo thời gian còn lại của payload. Bản mã gắn với đúng khóa Redis. Checkpoint không đi qua cache.
- Khi đọc lại, PostgreSQL kiểm tra hạn dùng, trạng thái lưu giữ và header hiện hành. Service đối chiếu phạm vi, fingerprint và thời điểm hết hạn. Quyền đọc nguồn và độ mới vẫn được kiểm tra khi dựng context. Thu hồi quyền hoặc purge chặn đọc ngay lần kiểm tra tiếp theo. Bản mã cũ có thể còn ở Redis đến hết TTL.
- Khi Redis lỗi, bản mã hỏng hoặc nội dung không khớp, service quay lại PostgreSQL. Worker dùng RedisReadCache với thời gian chờ và cơ chế ngắt tạm thời sẵn có.
- Chọn lượt trước và đọc sequence vẫn dựa trên PostgreSQL. Khi chỉ cần metadata để kiểm tra tham chiếu hoặc dựng event, recorder lấy header trực tiếp, tránh tải JSONB. Không cache riêng danh sách lượt hay quyết định cấp quyền.

## Đếm token T6b

Mỗi DeepSeekCounter giữ tối đa 256 cặp SHA-256 của prompt đã render và số token theo thứ tự sử dụng gần nhất. Mỗi instance có một cặp tokenizer và template đã xác thực. Cache nằm trong RAM của tiến trình để phép đo đồng bộ không chờ Redis. Vẫn render lại, kiểm tra tuyến model và đối chiếu usage như cũ. Worker mặc định dùng cận byte. Worker thử nghiệm dùng bản sao script cần nạp lại bản mới để có thay đổi này.

## Kiểm chứng

Chạy trong backend với `APP_DATABASE_URL` trỏ đến PostgreSQL test đã migrate và `REDIS_TEST_URL` trỏ đến Redis test riêng.

```bash
RUN_POSTGRES_INTEGRATION=1 RUN_REDIS_INTEGRATION=1 uv run --locked python -m pytest -q \
  tests/test_session_cache.py tests/test_redis_config.py tests/test_cache_resilience.py \
  tests/test_orchestrator_session_log_integration.py \
  tests/test_orchestrator_session_retention_integration.py \
  tests/test_orchestrator_tool_loop_worker_integration.py
```

Hai recorder cùng namespace đọc cùng payload hai lần, chỉ một lần gọi repository lấy toàn bộ payload. Đổi nội dung trong cache khiến lần đọc kế tiếp tải lại từ PostgreSQL. Thu hồi membership hoặc để payload gốc hết hạn đều chặn đọc dù cache vẫn còn dữ liệu.

Chạy [bài S3 ngoại tuyến của T10](T10.md) từ thư mục ai. Đối chứng có 6 message và 11.649 token. Pilot có 8 message và 17.814 token. Hai lần đếm cùng đầu vào chỉ gọi encode một lần. Thêm message buộc encode lại.

Các kiểm tra trên đo số lần tải nội dung và gọi tokenizer. Chưa đo độ trễ đầu cuối, chi phí mã hóa hoặc tỷ lệ hit trên hội thoại thật.
