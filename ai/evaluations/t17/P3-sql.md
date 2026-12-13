# P3 · Giảm số câu SQL trong worker Orchestrator

Đối chứng tại `38738ec`. Phép đo dùng PostgreSQL test, model giả lập, dữ liệu tổng hợp và Redis cache phiên tắt. Mỗi đợt gồm tám lần gọi `AssistantJobService.run_once` trong ba kiểm thử. Có bảy job, trong đó một job bị ngắt sau khi Work đã ghi kết quả và chạy lại ở lần nhận tiếp theo.

**Tổng số câu SQL giảm từ 5.620 xuống 3.632 mỗi đợt (35,4%).** Số câu giống nhau giữa các lần đo cùng phiên bản. Mẫu này không tương đương [tám lượt T10 live](T10-optimized.md). Chưa thể kết luận đạt mục tiêu 1.500 câu SQL mỗi job live.

| Ca | Trước | Sau |
|---|---:|---:|
| Lượt đầu | 410 | 274 |
| Hỏi tiếp | 454 | 302 |
| Hội thoại riêng | 410 | 274 |
| Đọc actor và dự án song song | 1.458 | 920 |
| Hỏi tiếp sau khi đọc song song | 545 | 361 |
| Work trả kết quả lớn | 1.022 | 653 |
| V16 bị ngắt sau khi Work ghi kết quả | 538 | 354 |
| V16 tiếp tục cùng job | 783 | 494 |

## Thời gian

Bốn đợt đầu dùng để đếm SQL. Hai đợt trước sửa (base, base2) mất 15,480 và 15,037 giây. Hai đợt sau sửa (done1, done2) chạy đồng thời với kiểm thử khác, mất 16,364 và 15,663 giây. Trong điều kiện đó thời gian chưa cải thiện.

Đo lại theo thứ tự cũ, mới, mới, cũ với cùng plugin có thêm bộ đo thời gian thực thi câu SQL. Mỗi đợt dùng một tiến trình riêng và fixture mới. Đối chứng nạp tám module ứng dụng thay đổi từ Git tại `38738ec` vào bộ nhớ. Trong lúc bắt đầu đợt old1 cũng có lượt kiểm tra lỗi fixture repository trên bản cũ. Đợt old2 chạy riêng cho kết quả gần old1.

| Đợt | Tổng thời gian worker (s) | Cộng dồn thời gian SQL (s) |
|---|---:|---:|
| old1 | 14,728 | 9,318 |
| new1 | 11,948 | 7,641 |
| new2 | 13,003 | 8,014 |
| old2 | 15,153 | 9,467 |

Tổng thời gian tám lần chạy worker qua hai đợt mỗi phiên bản giảm từ 29,881 xuống 24,951 giây (16,5%). Cộng dồn thời gian SQL giảm từ 18,786 xuống 15,655 giây (16,7%). Cột sql_us tính từ before_cursor_execute đến after_cursor_execute của SQLAlchemy, bỏ trống khi chưa gắn phép đo. Các truy vấn song song có thể chồng thời gian. Mẫu nhỏ và độ trễ máy phát triển biến động. Không suy rộng mức giảm này sang chat với provider thật.

## Phân bổ truy vấn

[CSV từng lần chạy](p3-sql.csv) ghi truy vấn vào phương thức gần nhất có gắn phép đo. Cột other gồm phần còn lại. Các cột role, config và clock_first đếm theo dạng câu lệnh, có giao với các phương thức. Không cộng các cột này vào tổng. Các lần gọi BEGIN, COMMIT và ROLLBACK qua driver không đi qua bộ đếm cursor.

| Hoạt động trong một đợt | Trước | Sau |
|---|---:|---:|
| Kiểm tra quyền và quyền giữ job | 950 | 570 |
| Ghi event | 684 | 405 |
| Giữ trước ngân sách | 621 | 394 |
| Quyết toán ngân sách | 468 | 284 |
| Ghi payload | 330 | 176 |
| Ghi checkpoint | 324 | 198 |
| Đọc event | 298 | 204 |
| Đọc payload | 294 | 210 |
| Đọc chứng từ gọi tool | 168 | 66 |

## Thay đổi

- Transaction Assistant vẫn chạy `SET LOCAL ROLE app_runtime` trước. Thời hạn lưu giữ, tổ chức và thành viên nếu có được đặt bằng một SELECT với tham số ràng buộc và phạm vi transaction. Tổng số câu chứa set_config giảm từ 1.619 xuống 493.
- CandidateAccess kiểm tra tổ chức, tài khoản, thành viên, user ID và vai trò chính xác rồi kiểm tra quyền giữ job trong cùng transaction. Vẫn đọc lại quyền cho mỗi lần kiểm tra. Không dùng cache quyền giữa các bước.
- Sau khi khóa job và trạng thái phiên theo thứ tự cũ, service dùng giờ PostgreSQL lấy cùng hạn lưu giữ để kiểm tra cả hai lease. Vẫn kiểm tra lại trước commit ở các giao dịch ngân sách có ràng buộc lease. Việc ghi payload cũng lấy giờ và hạn lưu giữ trong một câu SQL.
- Recorder lấy metadata đối số và kết quả theo lô trong cùng transaction đọc chứng từ. Khi dựng kết quả ghi event, dùng lại header bất biến đã xác thực trong chính lần gọi đó. Kiểm tra quyền, lease, tính hợp lệ và thời hạn khi ghi vẫn thuộc service.

## Đo lại

Chạy trong backend với APP_DATABASE_URL trỏ đến PostgreSQL test đã migrate và REDIS_TEST_URL trỏ đến Redis test riêng. Plugin chỉ được bật khi chỉ định bằng -p. Dùng cùng plugin cho hai phiên bản ứng dụng. Không ghi tham số, nội dung SQL hay nội dung hội thoại.

```bash
RUN_POSTGRES_INTEGRATION=1 RUN_REDIS_INTEGRATION=1 uv run --locked python -m pytest \
  -q -s -p tests.profile_session_sql tests/test_orchestrator_tool_loop_worker_integration.py \
  -k 'loads_completed_turns or (v16 and compact) or (worker_large_work_result and compact)'
```

Các kiểm thử xác nhận lịch sử đúng hội thoại, thứ tự kết quả song song, phiên bản v16 và khôi phục kết quả Work. Ca hồi quy riêng kiểm tra số truy vấn đọc chứng từ, thay đổi vai trò, thu hồi membership, sai user, sai tổ chức và mất quyền giữ job.

Bảy ca repository bị từ chối quyền đọc trên cả bản cũ và bản mới vì ID tài khoản giả lập khác ID gắn với membership trong PostgreSQL. Đã đồng bộ ID trong fixture, bao gồm cả thành viên khác cùng tổ chức, và giữ nguyên các kiểm tra cách ly. Cả 14 ca repository sau sửa đều đạt.
