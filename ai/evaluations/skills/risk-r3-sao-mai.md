# R3 · Giải thích điểm đã lưu và kiểm tra đường dự phòng

Ngày 21/12/2026, mốc trước thay đổi `0b2f9e4`. Trên hai việc được thử,
**5/6 lượt cuối có lựa chọn bằng chứng hợp lệ, 1/6 dùng lại quan sát đã lưu**.
Điểm và mức ưu tiên giữ nguyên trong cả sáu lượt. Cần phân biệt kết quả
này với [R1.1](risk-r1-1-sao-mai.md), nơi worker đề xuất điểm mới.

## Điều kiện và kết quả

Dùng Risk Agent 1.2.0, quyền quản lý Sao Mai, Asia/Ho_Chi_Minh, OpenRouter
`deepseek/deepseek-v4.1-flash-1017`. Ghim một RISK_CONTEXT từ
[đường đọc R2](risk-r2-sao-mai.md) cho mỗi lượt. Yêu cầu bằng tiếng Việt
giải thích điểm đã lưu, năng lực còn lại và dữ liệu thiếu. Mỗi đợt chạy ba
vòng, mỗi vòng một lượt cho sandbox ngân hàng (72) và một cho nghiệm thu
QR (78). Ngân sách mỗi lượt là 5 lần gọi model, 8 lần gọi công cụ,
24.000 token đầu vào, 4.000 token đầu ra và 90 giây.

| Đợt | Sandbox có lựa chọn hợp lệ | Nghiệm thu QR có lựa chọn hợp lệ | Dùng lại bản lưu | Lần gọi model |
|---|---:|---:|---:|---:|
| Trước sửa | 0/3 | 0/3 | 6/6 | 14 |
| Điều chỉnh giới hạn từng bước và hướng dẫn chọn quan sát | 1/3 | 1/3 | 4/6 | 11 |
| Phân biệt ID nguồn và ID đánh giá | 3/3 | 2/3 | 1/6 | 8 |

Mỗi đợt dùng cùng điểm, phiên bản và nguồn đã lưu. Ngoài bảng có hai cặp
chạy chẩn đoán riêng để ghi nhận mã lỗi và loại nguồn. Phép thử gọi
[RiskHarness](../../src/work_management_ai/agents/risk/harness.py) trực tiếp,
dùng bộ phân giải actor, RiskToolAdapter và PostgreSQL thật. Bộ kiểm tra
tham chiếu của phép thử đối chiếu phạm vi, phiên bản và fingerprint bằng
cách đọc lại ngữ cảnh với quyền hiện hành. Không tạo job hội thoại hay
chạy toàn bộ Orchestrator. Sau mỗi lượt, kiểm tra lại kết quả bằng
`revalidate_goal_result`, đối chiếu toàn bộ trường gốc và xác minh không
có yêu cầu chuyển sang lập kế hoạch.

- Trước sửa, nhiều phản hồi sai định dạng ở đúng 1.400 token. Năm lựa
  chọn thành công ở đợt cuối dùng 1.499–1.961 token đầu ra mỗi lượt.
  [Vòng lặp](../../src/work_management_ai/agents/risk/tool_loop.py)
  giới hạn mỗi bước theo ngân sách đầu ra còn lại và trần trong manifest.
  Một bước có thể tiêu hết ngân sách, khi đó không còn lượt sửa.
- Trong lần chẩn đoán, model đưa ID đánh giá vào danh sách nguồn của
  quan sát. Thẻ đã có điểm, mức và trạng thái. Hướng dẫn mới yêu cầu chỉ
  chọn nguồn gắn với quan sát và giữ kiểu JSON gốc. Lượt QR cuối bị từ
  chối khi một khẳng định mâu thuẫn với nguồn và không sửa được.
- [Bộ kiểm tra](../../src/work_management_ai/agents/risk/evaluators/grounding.py)
  đối chiếu ID, tên trường, kiểu và giá trị. Khi hiển thị toàn văn một
  quan sát, ứng dụng gắn đủ nguồn của nó dù model chỉ chọn một phần.
  Nếu một nguồn của quan sát bị thiếu, đường dự phòng cũng từ chối.
  Đã kiểm tra lại cả sáu kết quả cuối sau khi dùng chung bước xác minh này.

## Dữ liệu thiếu và giới hạn

Khi không cung cấp gateway cho vòng lặp, 10/10 việc trả về đúng điểm R0
qua `STORED_RATIONALE_FALLBACK`, mỗi lượt đọc hai lần và không gọi model.
Đây là đường trả lại dữ liệu đã lưu. Nó không xác nhận độc lập từng câu
trong bản cũ hay trong khuyến nghị tự do. Đặc biệt, lời giải thích v1 của
nghiệm thu QR vẫn chứa nhầm lẫn về năng lực đã ghi ở R0. Thẻ tách phần lý
do đã lưu khỏi số liệu nguồn gồm 40 giờ khả dụng, 0 giờ công còn lại đã
biết, 2 việc chưa ước lượng và tình trạng quá tải chưa rõ. Không sửa dữ liệu
lịch sử. Khi tích hợp Work, cần dùng giá trị có cấu trúc để trả lời về tải.

Kiểm thử tổng hợp bao phủ PENDING, STALE, UNAVAILABLE, điểm 0, thiếu một
trong nhiều nguồn, đổi quyền và thay đổi fingerprint. Khi chưa có điểm,
giao diện tránh thông báo rằng đã có lý do lưu sẵn và không in JSON thô
của quan sát dự phòng. Chạy các bài sau trong thư mục tương ứng.

```sh
# ai
.venv/bin/python -m pytest -q src/work_management_ai/agents/risk/tests tests/test_phase4_risk_evaluation.py src/work_management_ai/agents/orchestrator/tests/test_work_projection.py
# backend, với APP_DATABASE_URL trỏ đến PostgreSQL thử nghiệm đã chạy migration
RUN_POSTGRES_INTEGRATION=1 .venv/bin/python -m pytest -q tests/test_assistant_risk_integration.py tests/test_risk*.py
# frontend
pnpm test src/features/assistant/blocks/risk-block.test.tsx src/features/risk
```
