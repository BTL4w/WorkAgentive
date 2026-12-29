# T4 · Thử nghiệm bàn giao song song theo tổ chức

Ngày 29/12/2026, trên `main` sau T3 (`ae76f0e`), gồm thay đổi T4 trong checkout. **Giữ mặc định tuần tự.** Chưa có phép đo toàn lượt với nhà cung cấp thật cho ngưỡng phát hành của [kế hoạch](parallel-agent-delegation-implementation-plan.md).

## Phạm vi thử nghiệm

Áp dụng migration [0065](../../../backend/alembic/versions/0065_risk_pair_recovery.py) trước khi cho worker nhận nhóm Risk. API và worker phải cùng cấu hình `tool_loop`, tổ chức có quyền điều tra và release `work-investigation-v4` được duyệt để nhận lượt mới. Không áp dụng cho demo. Ba biến dưới đây nhận mảng UUID dạng JSON, mặc định rỗng. Nếu trùng tổ chức, mức cao nhất có hiệu lực.

| Cấu hình | Prompt | Các cặp có thể đề xuất |
|---|---|---|
| `APP_ORCHESTRATOR_PARALLEL_WORK_ORGANIZATIONS` | v22 | Hai Work trên hai dự án |
| `APP_ORCHESTRATOR_PARALLEL_RISK_ORGANIZATIONS` | v23 | v22 và hai Risk trên hai task |
| `APP_ORCHESTRATOR_PARALLEL_MIXED_ORGANIZATIONS` | v24 | v23 và Work + Risk khác dự án |

- Mỗi run có tối đa một nhóm, đúng hai lời gọi chỉ đọc. Orchestrator lọc theo phiên bản, tham chiếu đã thấy, specialist được phép và ngân sách. Runtime xác minh từng đích, quyền và phiên bản trước khi cấp ngân sách. Với cặp hỗn hợp, backend tra dự án chứa task từ dịch vụ Work. Model có thể gửi hai lệnh ngay cả khi cờ tắt, khi đó cả nhóm bị từ chối trước khi cấp ngân sách.
- Work 1.7 chỉ đọc trong dự án đã khóa. Risk 1.2 chỉ giải thích đánh giá đã lưu cho một task, không tìm theo tên, đọc hàng loạt hay mở rộng sang việc tiền nhiệm. Nếu chọn TASK từ một tập Work có cả RISK_CONTEXT cho cùng đích và phiên bản, giữ cả tham chiếu được chọn lẫn fingerprint của đánh giá. Muốn điều tra sâu phải gọi riêng. Khi cần Work tìm đích, chờ kết quả Work trước khi giao Risk.
- Để tắt, bỏ tổ chức khỏi cả ba danh sách, nạp lại cấu hình ở API và worker. Worker lấy giao giữa mức đã ghim và mức đang bật khi dựng runner. Runner đã dựng có thể kết thúc với cấu hình cũ. Giữ migration và phiên bản đọc nhật ký trong khi đối soát. Nhóm có biên nhận được khôi phục theo phiên bản đã lưu, vẫn phải kiểm tra quyền và độ mới. Không chạy lại cả nhóm.
- Với Risk đã ghi kết quả, kiểm tra lại fingerprint và đề xuất duyệt kế hoạch nếu có. Nếu nhánh đang chạy bị gián đoạn, đọc và xác minh lại đích trong phần ngân sách còn lại rồi dùng kết quả dự phòng có nguồn. Không lặp lần gọi model có thể đã tính phí.

## Đo định tuyến độc lập

[Chương trình](ablation/parallel_t4.py) chỉ chuyển prompt cùng các tham chiếu giả lập tới Antigravity CLI, model `gemini-helium-low`. Đối chứng v21 và mức bật tương ứng luân phiên thứ tự qua ba vòng. Chỉ chấm quyết định có cấu trúc cuối cùng. Khi tắt, yêu cầu một lời gọi đúng đích. Khi bật, yêu cầu đủ cặp đúng đích theo bất kỳ thứ tự nào. Ca phụ thuộc chỉ nhận Work trước ở cả hai chế độ. CLI không thực thi công cụ, không làm gateway cho ứng dụng. Các [quyết định đã lưu](parallel-agent-t4-agy.jsonl) gồm bốn kết quả đầu từ phiên trước và phần tiếp theo của cùng lịch đo. Test phát lại kiểm tra mã băm lệnh và chấm lại từng hàng.

| Bước cần chọn | Tắt | Bật |
|---|---:|---:|
| Work + Work | 2/3 | 3/3 |
| Risk + Risk | 3/3 | 3/3 |
| Work + Risk | 0/3 | 3/3 |
| Work trước, chờ đích cho Risk | 3/3 | 3/3 |

Khi tắt, bốn lượt vẫn đề xuất hai lời gọi thay vì một. Khi bật, không có nhánh thừa trong 12 lượt. Đây là mẫu nhỏ với bộ công cụ rút gọn. Thời gian CLI chỉ đo quyết định định tuyến.

Từ `ai`, kiểm tra dữ liệu có sẵn bằng `.venv/bin/python -m pytest -q tests/test_parallel_t4.py`. Chỉ khi cần đo mới, xem `agy usage` rồi chạy `.venv/bin/python -m evaluations.skills.ablation.parallel_t4 --live --trials 3` (24 nhiệm vụ độc lập). Không dùng OpenRouter.

## Đo worker trên PostgreSQL

[Chương trình so sánh](../../../backend/tests/parallel_t4.py) dùng [fixture T0](parallel-agent-t0.md) và migration 0065. Bật duyệt kế hoạch cho cả hai chế độ. Từng lượt tạo tổ chức, dự án, hội thoại và run mới có cùng dữ liệu logic. Model mô phỏng quyết định gọi, câu trả lời và bước duyệt. Worker thực thi thật và kiểm tra nguồn, ID nhánh, trạng thái, số lượt model, ngân sách đã đóng và kết quả Risk. Số đo dùng đồng hồ đơn điệu từ lúc nhận job đến khi xử lý xong, loại bước tạo dữ liệu và hậu kiểm.

Khi chạy thử ban đầu, PostgreSQL phát hiện deadlock ở Risk + Risk (`d8da590c-ac87-486d-a749-5941d7ec5c62`) và Work + Risk (`249333bd-f477-4252-a122-89f1bb397e25`). Cả hai dừng với `TOOL_RECONCILIATION_REQUIRED`. Bước [duyệt kế hoạch](../../../backend/app/modules/planning_runs/adapters/review_signals.py) nay kiểm tra quyền thực thi và khóa job trước khi khóa thành viên, cùng thứ tự với bộ ghi kết quả. Giao dịch vẫn kiểm tra lần nữa trước khi commit. Bắt đầu lại cả bốn luồng sau khi sửa. Bộ đo dùng TASK trực tiếp. Thay đổi tiếp theo cho trường hợp một tập bằng chứng có cả TASK và RISK_CONTEXT được kiểm tra riêng trong [test evidence set](../../tests/runtime/test_evidence_sets.py).

Từ `backend`, đặt `APP_ENVIRONMENT=test`, `RUN_POSTGRES_INTEGRATION=1` và `APP_DATABASE_URL` trỏ đến PostgreSQL thử nghiệm riêng đã migrate. Mỗi luồng chạy ở một tiến trình riêng, dùng chung máy và PostgreSQL. Các lượt trong một luồng xen kẽ thứ tự bật/tắt. Có tải kiểm thử khác trên máy, nên độ trễ có nhiễu.

```bash
for scenario in work-work risk-risk work-risk dependent; do
  .venv/bin/python -m tests.parallel_t4 "$scenario" --trials 20 > "/tmp/t4-$scenario.jsonl" &
done
wait
```

[Biên nhận sau sửa](parallel-agent-t4.jsonl) gồm 20 lượt mỗi chế độ cho mỗi luồng. Cả 160 lượt trả đúng nguồn theo fixture, không retry, không cần sửa quyết định và không có kết quả một phần. Đối chiếu chuỗi sự kiện theo run và invocation xác nhận cả 60 cặp có hai sự kiện bắt đầu trước khi nhánh đầu tiên hoàn tất. Trong cả 40 lượt phụ thuộc, Risk bắt đầu sau khi Work hoàn tất. p95 lấy giá trị thứ 19 trong 20 số đo tăng dần.

| Luồng | Trung vị tắt → bật (ms) | Giảm trung vị | p95 tắt → bật (ms) | Lượt model tắt → bật | Handoff | Token vào/ra tắt → bật |
|---|---:|---:|---:|---:|---:|---:|
| work-work | 9622 → 8904 | 7.5% | 12871 → 12597 | 6 → 5 | 2 | 3000/480 → 2500/400 |
| risk-risk | 11442 → 11054 | 3.4% | 15692 → 15757 | 8 → 7 | 3 | 4000/640 → 3500/560 |
| work-risk | 12764 → 12306 | 3.6% | 17722 → 18421 | 8 → 7 | 3 | 4000/640 → 3500/560 |
| dependent | 8191 → 8443 | -3.1% | 11457 → 11159 | 6 → 6 | 2 | 3000/480 → 3000/480 |

Cả ba cặp độc lập đều tiết kiệm một lượt Orchestrator nhưng chưa đạt ngưỡng giảm trung vị 20%. p95 tăng ở hai cặp có Risk. Ca phụ thuộc giữ nguyên số lần gọi và có trung vị tăng 3,1%. Giữ cả ba mức ở trạng thái thử nghiệm.

Chi phí mô phỏng bằng 0 ở cả hai chế độ. Không suy ra tỷ lệ thay đổi chi phí, lỗi HTTP 400, chất lượng câu trả lời hay tốc độ của model thật từ số liệu này. Ca phụ thuộc dùng Pilot A, chưa đo lại hội thoại Sao Mai đầy đủ. Giữ nguyên đường xử lý lỗi provider và cấu hình model ứng dụng.

Xem [phân tích thời gian theo công đoạn](parallel-agent-profile.md) để đối chiếu chi phí xác minh nguồn và thời gian các nhánh chạy trùng nhau.
