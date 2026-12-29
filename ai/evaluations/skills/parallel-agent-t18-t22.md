# T18–T22 · Giảm dữ liệu đọc và tách lịch chạy khỏi quyết định bàn giao

Các số liệu dưới đây là kiểm tra từng bước ngày 29/12/2026. Mỗi lần thay đổi, chạy một Risk + Risk và một Work + Risk với cờ bật và độ trễ mô phỏng 0 ms. Cùng PostgreSQL riêng của [T17](parallel-agent-t17.md), bật cả hai bộ đo chi tiết. [Mười biên nhận](parallel-agent-t18-t22.jsonl) đều đúng ba nguồn, không retry hoặc sửa quyết định. Một mẫu mỗi ô chỉ giúp kiểm tra đường chạy. Không kết luận cải thiện độ trễ từ bảng này.

| Bước | Risk + Risk, lệnh SQL | Work + Risk, lệnh SQL | Dòng sổ trả về, Risk + Risk / Work + Risk | Chờ khóa job, ms | Worker, ms |
|---|---:|---:|---:|---:|---:|
| T17 trước thay đổi | 3959 | 4185 | 582 / 573 | 421 / 545 | 7267 / 9830 |
| T18 xác minh | 3919 | 4200 | 582 / 573 | 493 / 527 | 7484 / 8738 |
| T19 chuẩn bị câu lệnh | 3906 | 4185 | 582 / 572 | 369 / 387 | 8132 / 8433 |
| T20 giới hạn phạm vi sổ | 3906 | 4185 | 453 / 459 | 571 / 428 | 8434 / 9083 |
| T22 ghi nhật ký | 3884 | 4158 | 453 / 459 | 398 / 354 | 8541 / 10012 |

## T18 · Kiểm tra nguồn Risk

[CandidateAccess](../../../backend/app/modules/assistant/adapters/candidate_access.py) gom 2–20 tham chiếu RISK_CONTEXT trong một lần xác minh. [RiskToolAdapter](../../../backend/app/modules/assistant/adapters/risk_tools.py) dùng dịch vụ đọc nhiều task hiện có và so khớp từng quan sát theo tổ chức, ID, version và fingerprint, kể cả trùng ID. Mỗi lần kiểm tra kế tiếp đọc lại. Dịch vụ Risk vẫn xác minh thành viên và quyền trên từng task. Ngoài giới hạn lô giữ đường kiểm tra riêng. Kiểm tra chủ sở hữu job chỉ lấy trạng thái, người giữ, lần thử và thời hạn, vẫn khóa hàng rồi mới đọc đồng hồ.

Risk + Risk giảm từ 42 xuống 22 lần vào read_many trong kiểm tra quyền. Work + Risk có một nhánh Risk nên không kỳ vọng lợi ích tương tự. Số lần đọc phụ thuộc vào thứ tự hoàn thành và bằng chứng đang giữ. Xem [kiểm thử đổi nguồn](../../../backend/tests/test_batch_verification_integration.py).

## T19 · Phạm vi khóa

[Kho phiên](../../../backend/app/modules/assistant/adapters/session_repository.py) dựng trước cấu trúc truy vấn khóa job, đọc hoặc khóa phiên và lấy hạn lưu dữ liệu. Mỗi lần vẫn truyền ID mới và đọc dữ liệu hiện tại. Giữ thứ tự job → phiên → đồng hồ. Kiểm tra riêng trường hợp hàng bị giữ và lease hết hạn trước khi worker ghi. Chưa có bằng chứng thời gian giữ khóa giảm ổn định. Không bỏ lần kiểm tra trước commit.

## T20 · Phạm vi sổ ngân sách

[Kho ngân sách](../../../backend/app/modules/assistant/adapters/session_usage_repository.py) trả đúng hạn mức, các khoản của nhánh và ID cần kiểm tra xung đột. [Dịch vụ](../../../backend/app/modules/assistant/application/session_usage_service.py) dùng đường này cho số dư nhánh, giữ chỗ model/tool thông thường của nhánh và đối soát nhóm. Vẫn đọc đầy đủ khi tính số dư toàn run, xét cấp mới, mở khoảng thời gian hay thử lại. Các phép tính ngân sách vẫn ở lớp ứng dụng. Dòng sổ trả về giảm 22,2% và 19,8% so với T19. Kiểm thử đối chiếu cùng số dư với sổ đầy đủ, khác tổ chức, tranh chấp và nhánh dùng hết hạn mức.

## T21 · Chế độ B chỉ trong thử nghiệm

[ToolPipeline](../../src/work_management_ai/runtime/tool_pipeline.py) có tùy chọn nội bộ grouped_sequential, mặc định tắt. [Bộ đo](../../../backend/tests/parallel_t0.py) bật tùy chọn này sau khi chọn cùng chính sách chấp nhận cặp như C. Hai nhánh được giữ chỗ cùng nhau, chỉ bắt đầu nhánh tiếp theo sau khi nhánh trước trả kết quả. Nếu phải dừng, biên nhận chưa bắt đầu có thể bị từ chối. Kho lưu trữ chặn từ chối một lời gọi đã bắt đầu. Hủy giữa chừng vẫn để kết quả chưa rõ cho đối soát. Kiểm thử riêng [dừng nhóm](../../../backend/tests/test_parallel_t3_stops.py) và [tiếp quản sau khi ghi nhánh đầu](../../../backend/tests/test_parallel_t3_worker.py). Không thay đổi cấu hình ứng dụng hay prompt.

## T22 · Ghi sự kiện

Sự kiện riêng của phiên cần cho phục hồi, khác với thông báo UI. Giữ lần ghi sự kiện trước khi công bố và giữ nguyên giao dịch. Sau khi thêm sự kiện, kho cập nhật trực tiếp sequence của đúng tổ chức và run nếu sequence trước đó khớp. Không đọc lại toàn bộ trạng thái lần hai và không ghi đè lease. Trigger PostgreSQL vẫn kiểm tra khớp nhật ký. Hai mẫu sau thay đổi bớt 22 và 27 câu lệnh so với T20. Xem [kiểm thử thứ tự và khôi phục](../../../backend/tests/test_orchestrator_session_log_integration.py).

## Tái lập

Kiểm tra dữ liệu đã lưu từ backend bằng `.venv/bin/python -m pytest -q tests/test_parallel_t23.py -k staged`. Để lấy mẫu mới với code hiện tại, dùng môi trường T17 và lệnh dưới đây. Chỉ tái hiện phiên bản cuối. Đối chiếu hiệu năng cùng build ở T23.

```bash
.venv/bin/python - <<'PY'
import asyncio, os
from pathlib import Path
from tests.parallel_t0 import main

async def sample():
    for case, mode in (("risk-risk", "risk"), ("work-risk", "mixed")):
        await main(comparison=case, parallel=mode, profile=True, access_detail=True,
                   model_delay_ms=0, sql_log=Path(os.environ["PG_LOG"]))

asyncio.run(sample())
PY
```
