# Sao Mai Checkout · Phục hồi theo phạm vi và phân tích phụ thuộc

Ngày 21/12/2026, nền `9ba3036`. Kế tiếp [đánh giá P0](work-1.5-sao-mai-evidence-recovery.md).
Giữ nguyên manifest Work 1.5.0, giới hạn thực thi và hợp đồng kết quả của agent.

## Phạm vi đủ để sử dụng

Work đối chiếu nguồn mô hình yêu cầu với các lần đọc đã xác minh. Một phạm vi gồm tên
công cụ và toàn bộ bộ lọc đã chuẩn hóa ngoài số trang. Hai truy vấn cùng công cụ có
thể có phạm vi khác nhau. Để hỗ trợ câu trả lời một phần, ít nhất một phạm vi được
yêu cầu phải có bản ghi và đủ mọi trang. Không còn yêu cầu riêng về công cụ đọc
đồ thị khi một nguồn bổ sung chưa xác minh. Nếu khai báo có nguồn sai, mọi trang
quan sát được vẫn phải đầy đủ. Khi khai báo hợp lệ, chấp nhận các khoảng trống
do còn trang tiếp theo, giới hạn độ sâu hoặc giới hạn phân trang.

Work kiểm tra lại quyền và tham chiếu trước khi chuyển bản ghi. Trạng thái
`WORK_VERIFIED_EVIDENCE_ONLY` vẫn kèm phạm vi, giới hạn và danh sách kết luận trống.
Nguồn ngoài yêu cầu không thể tự kích hoạt phục hồi. Không dùng dữ liệu do mô hình
tự khai báo để bổ sung quan hệ, suy ra điểm rủi ro hoặc chứng minh không có blocker.

Trong cùng lượt điều tra, nếu đã đọc đủ blocker dự án với trạng thái ALL, Work
hướng mô hình về nguồn đó khi được yêu cầu đọc tiếp tập con theo trạng thái.
Truy vấn theo việc chỉ được bỏ qua khi có bằng chứng việc thuộc cùng dự án và
bộ lọc đã bao phủ trạng thái cần đọc. Kiểm tra quyền và phạm vi chạy trước bước
này. `WORK_SCOPE_ALREADY_READ` không tạo thêm trang hay ghi nhận một nguồn mới.
Yêu cầu vẫn chịu hạn mức đề xuất công cụ của vòng lặp. Các lần gọi đồng thời
chưa có kết quả của nhau có thể vẫn đọc trùng.

## Phân tích đồ thị cho Orchestrator

Chỉ tính trên đồ thị dự án đã xác minh, không chu trình, đủ trang và đầu mút.
Theo thứ tự tô pô, mỗi nút gốc có một đường tới chính nó. Với mỗi nút tiếp theo,
cộng số đường của các tiền nhiệm và cộng riêng số đường qua từng tổ tiên. Mỗi
đường có đúng một cạnh cuối nên phép cộng không đếm trùng. Một tổ tiên nằm trên
mọi đường khi số đường qua nó bằng tổng số đường tới đích. Các tiền nhiệm trực
tiếp cần hoàn thành vẫn có thể nằm trên những đường khác nhau.

Trong dữ liệu dành cho mô hình, `unfinished_reachability` nhóm số việc chưa xong
theo `predecessors` và `successors`. Mỗi nhóm có `direct`, `indirect_only` và
`total`. Việc nối trực tiếp và đồng thời tới được qua đường vòng chỉ tính vào nhóm
trực tiếp. Số việc chịu ảnh hưởng không chứng minh nguyên nhân chậm tiến độ.
Bỏ phần chi tiết số đường khi vượt giới hạn tóm tắt. Bản ghi gốc vẫn được giữ.

## Kiểm thử

- Đối chiếu số đường, các nút xuất hiện trên mọi đường và hai chiều phụ thuộc
  bằng cách liệt kê đường đi trên 63 tập cạnh khác rỗng của bốn nút có thứ tự.
- Fixture Sao Mai kiểm tra hai thứ tự đọc, 2/3 đường qua callback tới nghiệm thu
  và triển khai. Sau sandbox có 1 việc trực tiếp và 5 việc chỉ gián tiếp.
  Sau callback có 2 việc trực tiếp và 3 việc chỉ gián tiếp.
- Kiểm tra phân trang theo bộ lọc, khôi phục từ danh sách việc hoặc blocker,
  khai báo thiếu nguồn, trang trống, thu hồi quyền và ngân sách cạn.

## Ba hội thoại live qua OpenRouter

Dùng API ASGI, worker và manager demo trên bản sao PostgreSQL riêng. Ngày báo cáo
của môi trường là 20/12 theo UTC. Hai lượt đầu dùng các trường đếm riêng lẻ.
Sau đó nhóm số liệu theo chiều quan hệ, giữ nguyên phép tính, rồi chạy câu hỏi
tập trung vào số việc và các đường đến triển khai. Không gộp thành tỷ lệ đạt.

| Run | Giây | Gọi model | Token vào | Token ra | USD |
|---|---:|---:|---:|---:|---:|
| 23dfe523 | 44,47 | 5 | 40.668 | 4.405 | 0,0041090184 |
| 397eb785 | 35,69 | 6 | 48.821 | 5.112 | 0,0036082068 |
| 7cba516d | 36,86 | 6 | 49.478 | 6.038 | 0,0042895848 |

- Tổng quan dự án, `23dfe523`. Work đọc danh sách việc, đồ thị và blocker,
  mỗi nguồn một lần. Trợ lý vẫn gọi nhầm 5 việc sau callback là gián tiếp.
- Câu hỏi về nghiệm thu, `397eb785`. Trợ lý nêu đúng 3 đường, chỉ 2 qua
  callback. Phân biệt chuỗi dài nhất 6 cạnh với đường găng theo lịch và
  xác định giả lập không đáp ứng yêu cầu 30 giao dịch cùng nhật ký sandbox.
- Bản cuối, `7cba516d`. Hỏi riêng số việc trực tiếp và chỉ gián tiếp sau
  sandbox, callback và liệu cả 6 việc trễ có nằm trên mọi đường đến triển
  khai. Trợ lý trả đúng hai nhóm số và liệt kê đúng ba đường. Nghiệm thu là
  việc trễ duy nhất nằm trên cả ba đường. Work có thêm ba lần tìm kiếm công
  việc sau khi đã đọc danh sách. Chưa đánh giá lợi ích của các lần tìm này.

Tổng 17 lần gọi model, 0,0120068100 USD đã đối soát. Chỉ một hội thoại dùng
cách nhóm số mới, với câu hỏi khác lượt tổng quan. Chưa đủ dữ liệu để khẳng
định lỗi diễn giải đã hết hoặc mức tiết kiệm trung bình. Cả ba lần Work xác
minh đầy đủ. Cơ chế phục hồi theo phạm vi và chặn đọc blocker trùng đã được
kiểm tra bằng tình huống mô phỏng.

## Kết quả kiểm tra tự động

- Trước khi nhóm lại số liệu, chạy `uv run --locked python -m pytest -q -m 'not live_provider'`
  trong `ai`. Có 1.878 bài đạt và 17 bài bị loại theo bộ lọc.
- Trên bản cuối, chạy cùng bộ lọc cho `src/work_management_ai/agents/orchestrator/tests`,
  `src/work_management_ai/agents/work_intelligence/tests`, `tests/test_work_live.py`
  và `tests/test_orchestrator*.py`. Có 431 bài đạt và 14 bài bị loại theo bộ lọc.
  Pyright, Ruff và kiểm tra định dạng đều đạt.
