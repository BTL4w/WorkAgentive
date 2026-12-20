# Điều tra vì sao Work bỏ sót đồ thị phụ thuộc · 14/12/2026

[Kết quả P0 sau khi sửa bộ đo Orchid và chấm câu trả lời](orchid-p0.md)

**Giữ cấu hình hiện tại.** Chưa có bằng chứng rằng đổi ngôn ngữ hoặc sửa
riêng một câu trong Skill giải quyết được lỗi. Trong vòng kiểm chứng tiếng
Việt, 13/15 lượt thiếu đồ thị. Cả 13 đều có bước còn lượt đọc nhưng không
còn công cụ đọc. Trong 12 lượt, model vẫn đề xuất đọc đồ thị ở chính bước đó.
Đây là tên tool được đề xuất, chưa chứng minh các tham số hợp lệ.

## Cơ chế đã xác minh

[Work](../../../src/work_management_ai/agents/work_intelligence/tool_loop.py#L429)
so sánh ngân sách đầu vào còn lại với [ước lượng bảo thủ](../../../src/work_management_ai/agents/work_intelligence/tool_loop.py#L1134)
gồm kích thước JSON theo byte của yêu cầu, schema đầu ra và 512 đơn vị dự phòng.
Đây không phải số token thực mà nhà cung cấp sẽ tính. Khi yêu cầu vượt
ngưỡng, trước khi đọc được trang đồ thị đầu tiên, Work chuyển sang bước chỉ
trả lời. [Skill được thêm sau quyết định này](../../../src/work_management_ai/agents/work_intelligence/tool_loop.py#L354).
Dù bỏ Skill ở bước hiện tại, phần đã gửi ở các bước trước vẫn tiêu tốn ngân sách.

Ví dụ từ vòng kiểm chứng, cùng câu hỏi tiếng Việt, đọc dự án rồi tìm Milestone
trong hai bước. Cả hai đều còn một lượt đọc và cần 15.358 đơn vị theo ước lượng.

| Lượt | Đầu vào còn lại | Chênh lệch với ngưỡng | Tool đồ thị |
|---|---:|---:|---|
| A, lần 1 (đánh số từ 0) | 16.341 | +983 | Có |
| B, lần 1 | 15.033 | −325 | Bị loại |

Với danh sách 8 việc, ước lượng tăng lên 17.434. Ngay cả A cũng thiếu
1.093 đơn vị trong lượt 0. Nếu model yêu cầu một tool đã bị loại, gateway có
thể từ chối và yêu cầu sửa. Mã lỗi cuối có thể phản ánh bước sửa, không đủ
để xác định nguyên nhân đầu tiên. Trạng thái trả về bằng chứng đã xác minh
không đảm bảo đã tìm đủ liên kết.

## Vòng 1 · Cùng câu hỏi tiếng Việt, 5 lần mỗi nhóm

Các nhãn chỉ áp dụng cho [thử nghiệm này](arms.json). B là bản tiếng Việt
rút gọn từ [lần trước](../live-t04-vi.md), không phải bản tiếng Anh phát hành.
C, D, E đều xuất phát từ B, không cộng dồn thay đổi.

| Nhóm | Thay đổi | Đạt | Lần gọi model |
|---|---|---:|---:|
| A | Không Skill | 4/5 | 14 |
| B | Giữ nguyên | 1/5 | 18 |
| C | Bỏ hai câu hạn chế đọc và dừng | 0/5 | 19 |
| D | Phân biệt UPSTREAM và DOWNSTREAM | 1/5 | 18 |
| E | Tìm tiếp nếu thiếu cạnh và còn lượt đọc | 1/5 | 18 |
| F | [Viết lại phương pháp điều tra](redesign-vi.md) | 0/5 | 20 |

Cả 23 lượt trượt đều có bước mất tool khi còn lượt đọc trước khi sửa.
Vòng 1 chỉ ghi các đề xuất qua được kiểm tra schema. Không thể xác nhận tên
tool bị từ chối hoặc tính đúng đắn của mã dự án ở vòng này. Ba nhóm B, D, E
hòa điểm và số lần gọi. Chọn E và B theo tổng phí tăng dần (0,00160838,
0,00176746 và 0,00189214 USD lần lượt cho E, B, D), giữ A làm đối chứng.

## Vòng 2 · Đổi độc lập ngôn ngữ câu hỏi và hướng dẫn

Mỗi ô ghi số lượt đạt theo tiêu chí vòng 1, sau đó là số lượt đạt khi
kiểm tra thêm ID dự án trong lệnh tìm hoặc liệt kê công việc. Mỗi ô có 3 lượt.
B_en và E_en là bản dịch tiếng Anh của B và E. Đổi locale, câu hỏi và mô tả
kết quả mong đợi cùng nhau. Giữ nguyên prompt nền tiếng Anh của Work.

| Nhóm | Câu Việt, ban đầu → chặt hơn | Câu Anh, ban đầu → chặt hơn |
|---|---:|---:|
| A | 2 → 2 | 3 → 2 |
| B | 0 → 0 | 0 → 0 |
| B_en | 0 → 0 | 3 → 2 |
| E | 0 → 0 | 1 → 0 |
| E_en | 0 → 0 | 3 → 3 |

Ba lượt tiếng Anh nhận dữ liệu từ công cụ giả lập dù dùng sai ID dự án.
Kiểm tra chặt hơn loại cả ba khỏi số đạt và giữ nguyên mẫu số. Trong 5 lượt
tiếng Anh trượt theo tiêu chí ban đầu, 3 lượt gặp ngưỡng đầu vào khi còn lượt
đọc. Không quy mọi lỗi cho ngân sách. Chênh lệch giữa các ngôn ngữ còn chịu
ảnh hưởng của độ dài, cách diễn đạt và lựa chọn đọc danh sách hoặc tìm theo tên.

## Phạm vi và cách kiểm tra

- Checkout c19e598, Work 1.4.0 cho tất cả nhóm, cùng model, endpoint và
  [đồ thị Orchid của T04](../live-t04.md). Chỉ dùng dữ liệu giả lập. Mỗi lượt
  có 24.000 token đầu vào, 4.000 đầu ra, 3 lần gọi tool, 5 lần gọi model,
  60 giây. Các nhóm chạy xen kẽ. Dùng gói hướng dẫn cố định thay tại điểm
  nạp trong test, giữ kiểm tra quyền của Work. Không đo tự chọn Skill.
- Đạt khi trả đủ 8 việc, 7 cạnh và đã truy vấn UPSTREAM từ đúng Milestone,
  trang 1 với độ sâu ít nhất 4. Giống T04, công cụ giả lập trả toàn đồ thị
  trong một trang dù limit là 5. Chưa kiểm tra phân trang thật, câu trả lời
  cuối, browser hoặc Orchestrator. Một đồ thị lặp lại không đủ để đánh giá
  chất lượng chung của Skill.
- [Dữ liệu 60 lượt](trials.jsonl) lưu ngân sách từng bước, tool khả dụng,
  đề xuất đã qua kiểm tra, tool thực thi, yêu cầu sửa, lý do fallback nếu có
  và chi phí. Vòng 2 bổ sung ước lượng khi có tool, tên tool bị từ chối nếu
  gateway cung cấp, kiểm tra ID dự án. Có bước chuẩn bị kết thúc trước khi
  gọi model. Đếm phí theo request_usd. Tổng 205 lần gọi khớp sổ chi phí,
  gồm 107 lần ở vòng 1 (0,0101714587 USD) và 98 lần ở vòng 2 (0,0061285861 USD).
- Từ thư mục ai, chạy lệnh dưới đây với môi trường dev để tái hiện ngoại tuyến.
  Replay giữ cố định hai lần đọc, thay ngân sách còn lại quan sát được của A/B
  và lượng dữ liệu trả về. ID lệnh giả lập khác độ dài nên ngưỡng đo được
  là 15.282 và 17.358. Chỉ A với tìm theo tên còn công cụ đọc đồ thị.

```bash
uv run --locked --group dev python evaluations/skills/ablation/replay_budget.py
```

Thử nghiệm tiếp theo nên giữ nguyên giới hạn và đánh giá cách dành chỗ cho
lượt đọc kế tiếp trước khi thêm hướng dẫn. Kiểm tra với công cụ giả lập có
xác thực ID và phân trang trước khi cân nhắc thay đổi runtime.

[Xem kết quả chạy lại với ngân sách tổng 512K](budget-512k.md).

[So sánh giới hạn 3 và 8 lượt gọi tool với cùng ngân sách 512K](tool-limit.md).
