# P0 · Kết quả live ngày 20/12/2026

**INCOMPLETE cho quyết định phát hành.** Cả 87 lượt đã kết thúc, 72 lượt điều tra đã được chấm. Lượt 47 thiếu số đo xác nhận hướng dẫn gửi tới model sau khi worker gián đoạn. Giữ cấu hình hiện hành và chưa mở D.

Hai nhánh có hướng dẫn tìm đúng nguyên nhân Sao Mai trong cả 15 lượt mỗi nhánh. Còn khó khăn ở bước trình bày hai nhánh phụ thuộc đến mốc triển khai thử. Dù B và C đều thu đủ bảy cạnh trong 9/15 lượt, B chỉ trình bày đúng trong 2 lượt và C trong 5 lượt. Chênh lệch 3 lượt vượt ngưỡng cần lặp lại theo [quy tắc P0](README.md). Chưa đủ bằng chứng để quy khác biệt này cho cách nạp gói.

## Kết quả quan sát

| Cấu hình | T17 đạt | Sao Mai đúng nguyên nhân | Sao Mai đủ hai nhánh | Trung vị giây | Gọi model | Phí USD |
|---|---:|---:|---:|---:|---:|---:|
| A · Work 1.3.0 | 8/8 | 4/15 | 2/15 | 46,50 | 244 | 0,1175042892 |
| B · Work 1.4.0 chèn trực tiếp | 8/8 | 15/15 | 2/15 | 35,90 | 199 | 0,0924999417 |
| C · Work 1.4.0 nạp gói đã ghim | 8/8 | 15/15 | 5/15 | 34,95 | 200 | 0,0932761668 |

T17 tính theo hội thoại, gồm cả hai lượt hỏi tiếp trong cùng chat. Điểm B tính cả câu trả lời khôi phục ở lượt 47. A có 3 lượt đúng nguyên nhân nhờ Work và 1 nhờ Risk. B và C đều có nguồn Work cho cả 15 lượt. Sáu lượt điều tra dừng mà không trả lời đều thuộc A ở Sao Mai, gồm 4 lỗi đầu ra model, 1 lượt cạn ngân sách xử lý và 1 lượt không tiến triển. Tổng cộng 81 lượt có trạng thái ANSWERED, gồm 15 lời chào.

Trung vị tính trên 24 lượt chấm mỗi nhánh, từ lúc tạo đến lần cập nhật cuối của job. Phí và lượt gọi gồm cả lời chào. Không chạy job tiêu đề. OpenRouter trả về **0,3032803977 USD** qua 643 biên nhận. Sổ ứng dụng đã quyết toán đủ 643 lần gọi, 3.943.087 token vào và 486.185 token ra. Mức dùng tích lũy khóa tăng từ 1,319688579 lên 1,622968755 USD, thấp hơn tổng biên nhận 0,0000002217 USD khi tính chênh lệch. Bảng dùng phí theo từng yêu cầu.

## Vì sao Sao Mai mất điểm?

[Đối chiếu 45 lượt](p0-evidence-20261220.csv) theo `turn_id`. Cột `read_edges` lấy từ các lần đọc thành công trong `tool_invocations`. Cột `returned_edges` lấy từ bằng chứng Work chuyển về trong `orchestration_session_payloads` loại `TOOL_RESULT`. Mỗi số là thứ tự một liên kết trong [đáp án](work-cases.json), từ 1 đến 7. Gộp theo lượt, chỉ tính một lần cho mỗi liên kết. Khi dựng lại [dữ liệu cho Orchestrator](../../src/work_management_ai/agents/orchestrator/work_projection.py), các liên kết được chuyển về đều có đủ tên hai đầu. Nhật ký không lưu toàn bộ đầu vào cuối cùng của model.

| Trong 15 lượt mỗi nhóm | A | B | C |
|---|---:|---:|---:|
| Work đọc được blocker sandbox | 3 | 15 | 15 |
| Công cụ trả đủ 7 liên kết | 3 | 9 | 9 |
| Work chuyển về đủ 7 liên kết | 2 | 5 | 5 |
| Chuyển đủ và câu trả lời đạt | 2 | 2 | 4 |
| Câu trả lời đạt theo tiêu chí gốc | 2 | 2 | 5 |

**Tìm nguyên nhân.** Trong 12 lượt A không đọc được blocker sandbox, Work cũng không đọc đồ thị. Risk cung cấp nguyên nhân cho một câu trả lời đạt. B và C đều có [hướng dẫn kiểm tra blocker](../../tests/fixtures/investigation-v1.md), đồng thời tăng trần đầu vào từ 24.000 lên 508.000. [Work có thể bỏ các công cụ đọc](../../src/work_management_ai/agents/work_intelligence/tool_loop.py#L521) khi ước lượng yêu cầu vượt ngân sách còn lại. Không có phép đối chứng giữ nguyên trần nên chưa tách được tác động riêng của Skill.

**Lần theo quan hệ.** Sáu lượt C chỉ truy ngược từ nghiệm thu. Cả sáu thiếu đúng cạnh số 7 từ nghiệm thu đến triển khai thử. Đọc hết các việc đứng trước nghiệm thu vẫn không cho biết việc nào đứng sau nó. B cũng có sáu lượt như vậy.

**Chọn bằng chứng.** Trong 9 lượt C đọc đủ, 4 lượt mất liên kết khi Work chọn dữ liệu trả về. [Hàm chọn bản ghi](../../src/work_management_ai/agents/work_intelligence/tool_loop.py#L170) giữ tối đa 16 mục, ưu tiên blocker trên đường phụ thuộc rồi chọn từng cạnh cùng hai đầu theo thứ tự đọc gần nhất. Chạy lại hàm trên các bản ghi đã đọc của cả 4 lượt tái hiện đúng tập bằng chứng đã lưu. Ví dụ `0b84d8402d5c` có 21 mục, sau khi chọn 16 chỉ còn các cạnh 1–4 trong 7 cạnh cần thiết.

**Tổng hợp.** Trong 5 lượt C chuyển đủ, 4 câu trả lời đạt. Lượt `0142946e0d69` đặt đối soát vào một nhánh tách ngay từ sandbox, bỏ quan hệ từ callback đến đối soát. Ngược lại, `917ee814e64c` đạt theo tiêu chí gốc vì câu trả lời và kết quả công cụ cùng thể hiện đủ chuỗi, dù gói Work thiếu cạnh số 1. Vì vậy 5 lượt chuyển đủ và 5 lượt đạt không trùng nhau hoàn toàn.

Ưu tiên kiểm thử việc lần tới mốc cuối và giữ trọn hai đường phụ thuộc trong giới hạn bằng chứng. Sau đó so sánh có và không có hướng dẫn trên cùng phiên bản Work và cùng ngân sách đầu vào.

## Cách chạy và giới hạn

- Chạy trên checkout chính ở `79abdf0` với thay đổi cục bộ về dự phòng theo yêu cầu. Chromium và PostgreSQL riêng cho tổ chức demo, từ 16:36 đến 17:26 giờ Việt Nam. [Lịch seed 17](p0-dry-run.json) gồm 23 bộ ba và 69 hội thoại. Dùng Orchestrator v16, `deepseek/deepseek-v4.1-flash-1017` qua `sail-research/fp4`. Năm mã băm dữ liệu trước và sau đều khớp. Không thấy công cụ ghi hoặc truy cập vượt tổ chức trong các lượt thử. C có 33 biên nhận nạp gói thành công.
- Tách dữ liệu demo khỏi job còn treo ngày 19/12. Dành riêng 0,21 USD dự phòng cho yêu cầu cũ chưa đối soát. Trần đợt mới là 0,45 USD. Hai lần khởi động gặp lỗi trước khi gọi model, không phát sinh phí. Không cộng các lượt ngày 19/12 vào bảng.
- Sau 39 lượt, chuyển worker tại ranh giới bộ ba. Trình chạy tạm giữ các giới hạn đầu ra sẵn có và đặt 16.384 token khi yêu cầu chưa có trần. Kiểm tra trần trước khi gửi, hạ dự phòng mỗi yêu cầu từ 0,21 xuống 0,10 USD, trừ toàn bộ chi phí đã phát sinh. Mã băm cấu hình worker hiện chưa bao gồm thay đổi trần này. Không dùng chênh lệch thời gian giữa hai phần để suy ra tác động của Skill. A còn có trần đầu vào khác B và C.
- Lượt 47, `60c0f75ca9d4`, thuộc B ở T17 multi. Worker nhận cùng job ba lần. Sau sáu lần gọi đầu, job vào lại hàng đợi. Lần nhận thứ hai gọi thêm ba lần và ghi sự kiện hoàn thành nhưng gặp `INTERVAL_OPERATIONS_PENDING`. Lần cuối đóng job mà không gọi thêm model. Không gửi lại tin nhắn. Cả chín lần gọi đã quyết toán, tổng 0,0043109427 USD. Một HANDOFF và một INTERVAL còn mở trong sổ nội bộ. Bộ ba này chạy qua nhiều tiến trình và người chấm biết nhánh của lượt đã khôi phục.
- Chấm theo [T17](../t17/README.md) và [Sao Mai](work-cases.json) với nguồn cùng lượt. Một người chấm là trợ lý thực hiện thử nghiệm, xáo trộn theo từng nhóm và ẩn nhãn cấu hình khi đọc. Chấm đủ nhánh khi câu trả lời và nguồn cùng xác minh đường đi qua cả kiểm thử và đối soát, hội tụ ở nghiệm thu rồi đến triển khai. Danh sách công việc theo ngày hạn chưa đủ. Ví dụ `ac4b3ad089dc` có đủ bảy cạnh trong nguồn nhưng câu trả lời chỉ liệt kê công việc.
- [Số đo gốc](p0-measurements-20261220.jsonl) giữ nguyên dòng 47 lúc gián đoạn. [Bảng đối soát](p0-live-20261220.csv) bổ sung kết quả cuối từ PostgreSQL và nhật ký phí, để trống hai trường thiếu tại dòng đó. [Phiếu chấm](p0-reviews-20261220.csv) gồm 72 lượt. Replay T04 đạt, nhưng công cụ chấm P0 trả INCOMPLETE ở dòng 47. Ưu tiên xử lý việc đóng HANDOFF và lưu số đo qua lần nhận lại job trước khi lặp phép đo.
