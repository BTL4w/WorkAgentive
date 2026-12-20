# Work Intelligence 1.5.0 · Đánh giá lượt chat Sao Mai Checkout

Ngày 20/12/2026 lúc 22:51 giờ Việt Nam, bản `05afd06`, môi trường demo local.
Lượt chạy `cfd20697-4318-433b-8a22-a754fbf2fabb` dùng Orchestrator 2.0.0 và
Work Intelligence 1.5.0. Kết quả dưới đây chỉ phản ánh một lượt chat qua UI.

> Phân tích toàn bộ dự án Sao Mai Checkout, các công việc phụ thuộc nhau như thế nào, những blocker hiện tại và công việc nào có nguy cơ ảnh hưởng đến tiến độ dự án?

## Quan sát từ nhật ký và dữ liệu dự án

Orchestrator giao việc một lần. Work đọc dự án, danh sách công việc, quan hệ
phụ thuộc và blocker toàn dự án, rồi kiểm tra riêng blocker của callback.
Cả năm lần đọc thành công. Work trả về 24 bản ghi gồm một dự án, 10 công việc,
11 quan hệ và 2 blocker. Không còn trang tiếp theo. Không ghi nhận lần gọi skill.

| Thành phần | Lần gọi model | Token đầu vào | Token đầu ra |
|---|---:|---:|---:|
| Orchestrator | 3 | 21.596 | 2.919 |
| Work Intelligence | 4 | 34.976 | 1.892 |

UI ghi nhận 31,86 giây. Work chạy trong 13,79 giây và dùng 36.868 trên
512.000 token. Trạng thái `WORK_INVESTIGATION_VERIFIED` xác nhận phạm vi đọc
đã khai báo. Câu trả lời cuối vẫn có các kết luận vượt quá bằng chứng.

Agent xác định đúng blocker CRITICAL đang mở ở sandbox ngân hàng, phân biệt
với blocker giao diện đã đóng và nhận diện đúng sáu công việc quá hạn.
Callback phụ thuộc sandbox và không có blocker trực tiếp được ghi nhận.

## Những điểm cần kiểm thử hồi quy

| Mức đề xuất | Sai lệch quan sát được | Kết quả mong đợi |
|---|---|---|
| P0.6 | Câu trả lời nói thiếu người phụ trách. Cả 10 công việc đã được phân công, nhưng công cụ chỉ trả tiêu đề, trạng thái, hạn và mã dự án. | Nêu rõ giới hạn của dữ liệu đã đọc. Chỉ kết luận chưa phân công khi có bằng chứng xác nhận. |
| P0.7 | Work khẳng định không có điểm rủi ro dù chưa gọi `risk.read`. Cả 10 công việc đã có đánh giá trước lượt chat. | Phân biệt đánh giá tự suy luận và điểm lưu sẵn. Chỉ khẳng định về điểm lưu sẵn khi đã xác minh. |
| P1.1 | Câu trả lời nói mọi đường đến nghiệm thu đều qua callback. | Phân biệt điều kiện để hoàn thành với đường đi trong đồ thị. Có đường từ chốt quy tắc qua bộ kiểm thử giả lập và kiểm thử đầu cuối đến nghiệm thu mà không qua callback. |
| P1.2 | Câu trả lời khẳng định đã xác định đường găng khi chưa tính lịch và độ dự trữ. | Mô tả chuỗi phụ thuộc có nguy cơ chậm khi chưa đủ dữ liệu tính đường găng. |
| P1.3 | Agent dự báo nghiệm thu gần như chắc chắn trễ. | Tại ngày 20/12, nghiệm thu vẫn ở trạng thái TO_DO và đã quá hạn 18/12 hai ngày. |
| P1.4 | Agent đề xuất dùng máy chủ giả lập cho nghiệm thu. | Nêu rõ giới hạn vì kiểm thử đầu cuối yêu cầu 30 giao dịch sandbox và đối soát cần nhật ký sandbox. |
| P1.5 | Agent đọc riêng callback sau khi đã đọc hết blocker toàn dự án. | Đo lợi ích của lần xác minh bổ sung trước khi tối ưu số lượt đọc. |

Khi đánh giá lại, đối chiếu câu trả lời cuối với dữ liệu có tại thời điểm chạy
và các trường mà công cụ thực sự trả về. Chấm theo tính đúng đắn của kết luận,
cho phép agent tự chọn nguồn và thứ tự đọc.

## Kiểm tra sau thay đổi

- **P0.6** Công cụ trả `is_assigned` từ quan hệ phân công, không gửi tên hay mã
  thành viên. Bản ghi thiếu trường này không xác nhận tình trạng phân công.
- **P0.7** Work chỉ chuyển cảnh báo chung khi model báo thiếu dữ liệu. Các giới
  hạn do runtime xác định vẫn được giữ riêng. Orchestrator ghép `RISK_CONTEXT`
  theo tổ chức, công việc và phiên bản. `risk_context_in_call` chỉ báo có bản
  ghi trong lần gọi này. Muốn báo điểm hiện tại cần trạng thái READY và có điểm.
- **P1.1–P1.3** Chạy lại đồ thị theo cả hai thứ tự đọc. Kiểm tra nhánh qua bộ
  kiểm thử giả lập vẫn hiện diện bên cạnh nhánh callback. Hướng dẫn tổng hợp
  yêu cầu phân biệt quan hệ bắt buộc, đường đi và đường găng. Runtime tính số
  ngày quá hạn cho việc chưa xong theo ngày tại múi giờ của lần điều tra.
- **P1.4** Mô tả công việc có tối đa 300 ký tự được giữ nguyên. Mô tả dài hơn
  có cờ `description_omitted` để tránh trích thiếu điều kiện. Khi chưa xác minh
  tiêu chí, chỉ đề xuất giải pháp thay thế cho bước chuẩn bị.
- **P1.5** Trong lượt gốc, lần đọc toàn dự án với bộ lọc ALL trả hai blocker
  và hai công việc liên quan, hết trang. Đọc riêng callback cùng bộ lọc trả
  không bản ghi, mất 25,11 ms theo nhật ký công cụ. Lần này xác nhận trực
  tiếp kết quả rỗng, không bổ sung blocker. Chưa đo được phần độ trễ của model
  hay tác động đến chất lượng. Work vẫn có thể đọc lại khi cần xác minh.

Phát lại 24 bản ghi gốc với ngày 20/12/2026 và bổ sung dữ liệu công việc sau
khi đối chiếu phiên bản cho thấy 10 việc đã phân công, 11 cạnh, 6 việc quá hạn,
nghiệm thu trễ 2 ngày. Cả 10 việc đều thiếu bản ghi rủi ro trong lần gọi này.

Có thể chạy lại kiểm thử từ thư mục `ai` bằng
`uv run --locked python -m pytest tests/test_work_live.py src/work_management_ai/agents/orchestrator/tests/test_work_projection.py`
và từ `backend` bằng
`uv run --locked python -m pytest tests/test_work_investigation_tools.py`.
Các phép thử kiểm tra bằng chứng và dữ liệu chuyển cho model. Cần chấm lại
câu trả lời qua nhiều lượt live theo bảng trên để đánh giá chất lượng tổng hợp.
