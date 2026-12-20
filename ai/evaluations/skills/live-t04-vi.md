# Thử Skill tiếng Việt ngày 14/12/2026

**Giữ cấu hình hiện tại.** Bản rút gọn trả lời tốt hơn khi đã có dữ liệu,
nhưng bỏ sót toàn bộ liên kết trong ba lượt Work tự thu thập bằng chứng.
Một bài đồ thị và ba lần lặp chưa đủ để quy nguyên nhân cho ngôn ngữ.

## Trả lời từ bằng chứng có sẵn

| Hướng dẫn | Câu Việt đạt nội dung | Câu Anh đạt nội dung | Đạt cả nội dung và ngôn ngữ | Token đầu vào | Trung vị (giây) | USD |
|---|---:|---:|---:|---:|---:|---:|
| A · Không dùng Skill | 5/9 | 8/9 | 13/18 | 2.607 | 3,495 | 0,002839 |
| B · Tiếng Anh 1.0.1 | 6/9 | 9/9 | 15/18 | 9.627 | 5,45 | 0,004414 |
| C · [Tiếng Việt đầy đủ](investigation-vi.md) | 7/9 | 7/9 | 13/18 | 20.319 | 3,95 | 0,003839 |
| D · [Tiếng Việt rút gọn](investigation-vi-short.md) | 8/9 | 9/9 | 15/18 | 14.379 | 4,71 | 0,004527 |

D đạt nội dung 17/18. Lỗi duy nhất là bỏ qua lời báo của kho khi đối chiếu
với bản ghi đã mở lại. C và D mỗi bản trả lời bằng tiếng Việt trong hai lượt
hỏi tiếng Anh. Một lượt của C đồng thời thiếu lời báo của kho. Trong
[dữ liệu](live-t04-vi.jsonl), trường `pass` của phần content chỉ chấm nội dung,
`language_ok` chấm riêng ngôn ngữ. Mỗi câu trả lời được lưu dưới dạng mã băm.

Dùng lại [phương pháp T04](live-t04.md), model và cấu hình gọi trực tiếp, gồm
ba [tình huống](investigation.md) × hai ngôn ngữ × ba lần lặp. Giữ nguyên
lời dẫn hệ thống và dữ liệu bằng tiếng Anh để tách ảnh hưởng của hướng dẫn.
A, B, C chạy xen kẽ với tối đa ba yêu cầu đồng thời. D chạy bổ sung với tối đa
hai yêu cầu đồng thời sau khi phát hiện C dài 3.084 byte, vượt giới hạn
2.000 byte UTF-8 của bộ nạp. D dài 1.988 byte. Không dùng độ trễ để xếp hạng.
Một người chấm là trợ lý thực hiện thử nghiệm, ẩn nhãn nhóm A/B/C khi đọc
câu trả lời. D được chấm riêng. Mã nhóm chỉ áp dụng trong báo cáo này.

## Chọn Skill

Dùng quy trình chọn một ứng viên như lần trước, thay mô tả bằng bản sau.

> Điều tra vì sao công việc trong dự án bị chậm, trở ngại đã ghi nhận có còn tồn tại hay việc chậm tiến độ có thể ảnh hưởng đến những cam kết nào. Bỏ qua yêu cầu chỉ liệt kê công việc hoặc trở ngại thông thường, chỉ giải thích điểm rủi ro đã lưu hoặc chỉ thay đổi kế hoạch.

Đạt 27/27 lượt tiếng Việt và 25/27 lượt tiếng Anh. Hai lần bỏ sót đều ở
`investigation_reopened_en@1`. Bài đo này độc lập với Work.

## Work tự thu thập dữ liệu

Dùng đồ thị và công cụ giả lập của T04, đổi locale thành vi và yêu cầu thành

> Hãy lần ngược cả hai nhánh phụ thuộc của Milestone trong dự án Orchid. Những gói công việc chưa hoàn thành nào có thể khiến mốc này bị trễ? Dẫn từng liên kết phụ thuộc.

A dùng Work 1.3. B dùng Work 1.4 với bản tiếng Anh cố định. D dùng Work 1.4
với gói thử nghiệm riêng, cập nhật mô tả, nội dung rút gọn, kích thước và
SHA-256 rồi nạp qua bộ kiểm tra hiện có. Không thay gói phát hành. Thứ tự
ABD, BDA, DAB. Mỗi lượt phải lấy đủ 8 việc và 7 liên kết. Không chấm câu
trả lời cuối trong bài này. Chưa chạy toàn tuyến qua trình duyệt và Orchestrator.

| Nhóm | Đủ bằng chứng | Lượt gọi model | USD |
|---|---:|---:|---:|
| A | 3/3 | 7 | 0,0003468816 |
| B | 3/3 | 9 | 0,0003478111 |
| D | 0/3 | 12 | 0,0014948011 |

D không gọi `work.read_dependency_graph` ở cả ba lượt. Một lượt trả về
8 việc và hai lượt chỉ có 1 việc. Cả ba đều báo hoàn tất với bằng chứng
đã xác minh. Kết quả này cho thấy cần chấm độ đầy đủ riêng với trạng thái chạy.

## Chi phí

135 lượt thử tương ứng 154 lần gọi model gồm 72 lần trả lời, 54 lần chọn
và 28 lần trong Work. Tổng phí 0,0179976628 USD khớp với 154 khoản đã
thanh toán trong sổ theo dõi. Không còn khoản giữ mới của đợt này.
