# R1.1 · Độ lặp lại của Risk Agent v2 trên Sao Mai

Ngày 21/12/2026, mã ứng dụng `12d24eb`. **27/30 lượt có điểm, 3 lượt từ chối chấm**.
Cần lưu ý ca triển khai thử dao động 33 điểm và đổi mức ưu tiên. Chưa đủ căn cứ
để tự động xếp thứ tự công việc theo chênh lệch điểm nhỏ.

## Ba lần chấm trên cùng dữ liệu

Dùng đúng 10 snapshot READY trong [R0](risk-r0-sao-mai.md), theo thứ tự hạn
tháng 12/2026. Kiểm tra lại từng `input_hash` và model gốc trước khi gọi
[RiskAssessmentAgent.assess](../../src/work_management_ai/agents/risk/assessment.py)
bằng OpenRouter, `deepseek/deepseek-v4.1-flash-1017`, tiếng Việt. Ngày đánh giá
trong dữ liệu là 21/12 theo Asia/Ho_Chi_Minh. Mỗi vòng gọi một lần mỗi việc,
tối đa ba việc đồng thời. Không ghi kết quả vào bảng đánh giá. R0 là điểm
đã lưu từ trước. Cột Δ là cao nhất trừ thấp nhất trong ba lần v2 có điểm,
bỏ qua ô trống (—). Điểm dưới 30 thuộc mức thấp, từ 60 thuộc mức cao.

| Hạn | Công việc | R0 | Lần 1 | Lần 2 | Lần 3 | Δ |
|---|---|---:|---:|---:|---:|---:|
| 08 | Quy tắc giao dịch | 10 | 15 | 15 | — | 0 |
| 09 | Màn hình quét QR | 25 | — | 15 | 20 | 5 |
| 10 | Sandbox ngân hàng | 72 | 74 | 78 | 78 | 4 |
| 11 | Callback thanh toán | 72 | 68 | 72 | 68 | 4 |
| 12 | Kiểm thử máy chủ giả lập | 16 | 10 | 12 | 12 | 2 |
| 15 | Kiểm thử QR đầu cuối | 72 | 60 | 62 | 60 | 2 |
| 16 | Xuất bảng đối soát | 70 | 72 | 62 | — | 10 |
| 17 | Lịch sử thanh toán | 75 | 62 | 62 | 70 | 8 |
| 18 | Nghiệm thu QR | 78 | 68 | 62 | 72 | 10 |
| 22 | Triển khai thử tại 5 cửa hàng | 70 | 62 | 68 | 35 | 33 |

Sáu việc giữ nguyên mức ưu tiên qua cả ba lượt. Ba việc đổi giữa có điểm
và thiếu căn cứ. Việc triển khai thử đổi từ cao sang trung bình dù hạn
22/12 và tiền nhiệm quá hạn giữ nguyên. Không thể suy ra nguyên nhân đổi
điểm chỉ từ thứ tự nguồn. Cả ba lần sandbox đứng trên nghiệm thu QR,
ngược thứ tự R0. Cần dữ liệu kết quả thực tế để đánh giá độ chính xác.

## Kiểm tra căn cứ

- Cả 155 quan sát đều trỏ về nguồn có trong snapshot của đúng việc, không
  lặp ID trong một kết quả. Cả 30 lần đều dẫn nguồn năng lực. Đối chiếu
  bốn trường của từng quan sát với dữ liệu gốc cho kết quả 30/30 khớp.
- Trong 24 lượt có `overload=null`, cả 24 hiển thị quá tải chưa rõ.
  Ở nghiệm thu QR và sandbox, cả 6 lượt đều ghi 40 giờ khả dụng,
  0 giờ công còn lại đã biết và 2 việc chưa ước lượng. Không thể dùng
  số 0 này để suy ra không có việc hoặc không còn năng lực.
- Ở lượt đầu của nghiệm thu QR, model xếp năng lực vào nhóm yếu tố rủi ro.
  Hai lần sau xếp vào nhóm chưa chắc chắn. Cả ba giữ nguyên số liệu.
  Một số khuyến nghị vẫn nhắc lại thực trạng, ví dụ tiền nhiệm quá hạn
  ở ca triển khai thử, dù prompt chỉ yêu cầu đề xuất hành động. Trình
  kiểm tra nguồn không xác minh ngữ nghĩa của toàn bộ lời khuyên.
- Không đổi công thức phân mức, chính sách chấm hoặc quyền đọc. R2 cần
  giữ riêng các trạng thái chưa có điểm khi đọc nhiều việc.

## Chạy lại

Dùng bản xuất JSONL riêng từ dữ liệu demo được phép gửi đến model. Mỗi dòng
gồm `snapshot` từ `payload.input_snapshot`, `hash` từ `input_hash` và `model`
từ `payload.model_ref`. Giữ thứ tự trên và cùng tệp giữa các lần chạy.
Không đưa dữ liệu đầu vào, nội dung chat hay định danh vào Git.

Từ thư mục gốc, lệnh đầu chỉ kiểm tra dữ liệu. Lệnh sau gọi model có tính
phí tối đa 30 lần ở cấp ứng dụng. Công cụ chạy tuần tự và chỉ xuất chỉ số
đã lược nội dung. Để kiểm tra chi tiết văn bản như đợt này, đối chiếu trực
tiếp kết quả riêng của agent với từng nguồn trước khi lược nội dung.

```sh
PYTHONPATH=backend backend/.venv/bin/python -m app.scripts.evaluate_risk_replay < "$SNAPSHOTS"
PYTHONPATH=backend backend/.venv/bin/python -m app.scripts.evaluate_risk_replay --live < "$SNAPSHOTS"
```

## Thẻ Risk sau khi khởi động lại môi trường kiểm thử

Trong phiên Playwright 18:34, đánh giá mẫu 83 dùng Asia/Ho_Chi_Minh. Lúc
18:36:57 một worker chạy với UTC tạo bản ghi mới thiếu căn cứ. Hai snapshot
khác trường múi giờ nên mã băm khác nhau. Repository kiểm tra bản ghi gần
nhất. Khi chuyển lại múi giờ ban đầu, API vẫn trả `RISK_CONTEXT_UNAVAILABLE`
cho hội thoại cũ. Không phát lại điểm đã mất hiệu lực.

Cấu hình Playwright mặc định dùng cùng múi giờ với Compose cho API, worker
và script tạo dữ liệu. Có thể đặt `APP_REPORTING_TIMEZONE` trước khi chạy.
Chỉ chạy một worker trên mỗi cơ sở dữ liệu thử nghiệm, vì mỗi lần chạy
dùng bộ phản hồi báo cáo riêng. Kiểm tra thẻ mới qua tải lại trang và
qua lần khởi động lại API và worker với cùng múi giờ.
