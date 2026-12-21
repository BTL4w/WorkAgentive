# T5 · Sửa nhóm đọc trước khi thực thi

Ngày 21/12/2026, mốc đối chiếu `1b71550`. Dùng model giả lập với dự án thanh toán QR và kiểm tra riêng đầu ra đã lưu từ [T4](work-t4-sao-mai.md). Không gọi nhà cung cấp.

## Hai trường hợp vượt số chỗ

Trước T5, vòng lặp dừng ngay khi số lệnh mới vượt số chỗ còn lại. Nếu chỉ vượt do chi phí xác minh Risk, Work có thể chạy một phần nhóm. T5 kiểm tra toàn bộ nhóm sau khi chuẩn hóa đối số và loại trùng, trước khi xếp lịch chạy.

| Ca | Trần | Đã tính | Còn | Đề xuất / lệnh mới | Chạy từ nhóm bị từ chối | Tổng số lần đọc sau sửa | Lượt model |
|---|---:|---:|---:|---:|---:|---:|---:|
| 7 | 8 | 5 | 3 | 4 / 4 | 0 | 6 | 5 |
| 3 | 4 | 3 | 1 | 2 / 2 | 0 | 4 | 5 |

Trong [kiểm thử Work](../../tests/test_work_live.py), câu hỏi tiếp nối dùng tham chiếu dự án của lượt trước. Model chọn lại lệnh cuối trong nhóm. Đầu ra gửi về Orchestrator chứa đúng 10 công việc, gồm việc kích hoạt sandbox ngân hàng, và các blocker của dự án. Đây là phép đo bằng chứng ở Work. Chưa chấm câu trả lời cuối do model thật viết.

- Lần sửa dùng chung hạn mức với sửa lỗi xác minh và đối số. Lịch sử chỉ thêm phản hồi tạm gồm mã lỗi và số đếm. Không đưa lệnh chưa chạy vào lịch sử thành công. Đề xuất lặp vượt mức dừng ở `TOOL_BATCH` sau hai lượt, đã tính 7.800 token đầu vào và 9.800 token đầu ra theo fixture. Lặp lại toàn lệnh đã thành công khi sửa dừng ở `NO_PROGRESS`.
- Một nhóm có ba đề xuất, hai lệnh mới và một lượt xác minh Risk cần ba chỗ khi chỉ còn hai. Sau khi sửa, chỉ đọc Risk và xác minh lại. Nếu đã có dữ liệu Risk, Work giữ chỗ xác minh trước khi tính số chỗ khả dụng tiếp theo.
- Số chỗ đã dùng trong vòng lặp gồm cả lệnh bị kiểm tra cục bộ từ chối sau khi xếp lịch. Sổ ngân sách tiếp tục kiểm soát từng yêu cầu thực tế. Không dùng số bản ghi gọi công cụ để suy ra số chỗ. Hết cơ hội sửa thì child thất bại, không công bố bằng chứng mới từ lần giao đó.
- [Vòng lặp](../../tests/runtime/test_specialist_tool_loop.py) kiểm tra tiếp tục với lượt sửa đã dùng, retry, hủy, hết hạn và mất quyền. [Orchestrator](../../src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py) kiểm tra riêng nhóm bị cấm chạy song song, kể cả nhóm có giao việc. [PostgreSQL](../../../backend/tests/test_orchestrator_delegation_integration.py) giữ mã dừng trong usage khi đọc lại bằng recorder mới. [Sổ ngân sách](../../../backend/tests/test_orchestrator_usage_integration.py) kiểm tra hạn mức còn lại và chặn phát lại cùng lần giữ chỗ.

## Lỗi kích thước đầu ra của T4

Bản sao T4 ghi Work hoàn tất với `REQUESTED_HANDOFF`, dùng ba lượt model và bảy lượt đọc, gồm hai lượt xác minh Risk. Nhánh đề nghị chuyển việc bỏ qua bước loại bản sao tham chiếu. Khi dựng lại kết quả qua adapter, 25 tham chiếu có mặt ở cả `artifact_refs` và `evidence`. Kích thước giảm từ 36.538 xuống 27.651 byte sau khi bỏ bản sao trùng khớp hoàn toàn, dưới trần 32.768 byte. Đối chiếu lại toàn bộ đầu ra qua adapter đã sửa xác nhận giữ nguyên yêu cầu chuyển việc và bằng chứng.

Work kiểm tra kích thước trước khi lưu kết quả hoàn tất, kể cả khi đề nghị chuyển việc. Nếu vẫn quá lớn, trả `TOOL_OUTPUT_LIMIT` và không kích hoạt sửa nhóm. [Kiểm thử giao việc](../../tests/runtime/test_delegate_agent_v2.py) giữ các tham chiếu khác nhau. Không thay đổi cơ chế xử lý hiệu ứng hoặc phát lại toàn bộ job T4. Chưa xác định riêng nguyên nhân worker dùng hết ba lần thử.
