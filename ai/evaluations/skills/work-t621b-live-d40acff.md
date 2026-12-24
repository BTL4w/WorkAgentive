# Sao Mai Checkout · T6.2.1b · 24/12/2026

**12/12 lượt trả lời.** Hai lần Work dừng vì `NO_PROGRESS` vẫn bàn giao được bằng chứng. Độ phủ Risk giảm mạnh ở ca 5. Chưa có lần giao lại bằng mã tập để đo T6.2.1a.

## Thiết lập

Chạy `d40acff` trên main qua ASGI và worker, Work 1.7 với `work-investigation-v4`, OpenRouter `deepseek/deepseek-v4.1-flash-1017`, endpoint `sail-research/fp4`, tối đa 24 lượt tool và 8 lượt model gốc. Dùng bản sao PostgreSQL của cùng dữ liệu T5.y.6 và Redis riêng. Chạy ba lượt ca 5 song song rồi ba nhóm ca 3, 8, 7. Ca 7 giữ mốc lịch sử cũ. Các ca khác mở hội thoại mới. Ngày đánh giá muộn hơn [T6.2](work-t62-live-9581605.md) một ngày, vẫn có 7 việc quá hạn.

| Chỉ số | T6.2 | T6.2.1b |
|---|---:|---:|
| ANSWERED | 10/12 | 12/12 |
| Ca 8 trả lời | 1/3 | 3/3 |
| Trung vị thời gian job kể cả lỗi, giây | 81 | 64 |
| Lượt model | 111 | 105 |
| Lượt tool gồm bàn giao | 146 | 80 |
| Work đọc qua `work.*` | 65 | 52 |
| Lượt đọc trùng giữa các lần giao Work | 14 | 1 |
| Task phân biệt đã gọi risk.read trong từng lượt ca 5 | 7, 7, 9 | 1, 1, 2 |
| Token vào theo HTTP | 1.295.747 | 1.104.168 |
| Token ra theo HTTP | 114.595 | 125.454 |
| Chi phí ghi nhận, USD | 0,08037075480 | 0,08704393800 |

Đếm một lượt đọc trùng khi cùng tool và đối số JSON đã được gọi ở lần giao Work trước trong cùng run. Đếm Risk theo task ID phân biệt trong tool_invocations của tất cả agent ở cả hai đợt. Số lượt gọi giảm một phần vì kiểm tra ít task hơn. Mỗi ca chỉ chạy ba lần và model tự chọn công cụ nên chưa thể quy thay đổi cho riêng bản sửa.

## Nhật ký từng lượt

Cả 12 job đều COMPLETED với ANSWERED. Cột cuối là số nguồn hợp lệ sau khi đối chiếu fingerprint của payload và từng liên kết nguồn bằng verified_work.

| Ca | Run | Giây | Model gốc/tổng | Tool | Bàn giao | Nguồn Work |
|---|---|---:|---:|---:|---:|---:|
| 3 | 82f4e9dd | 48 | 3/6 | 4 | 1 | 23 |
| 3 | 266440ef | 77 | 3/9 | 9 | 1 | 24 |
| 3 | 35fac0d8 | 46 | 3/6 | 5 | 1 | 24 |
| 5 | bc258691 | 62 | 4/11 | 7 | 2 | 23 |
| 5 | 37fb42b5 | 66 | 5/10 | 8 | 2 | 24 |
| 5 | a04f1fc0 | 68 | 5/10 | 9 | 3 | 24 |
| 7 | 14a3f6f4 | 44 | 2/4 | 3 | 1 | 23 |
| 7 | 3034cc06 | 86 | 3/9 | 7 | 2 | 24 |
| 7 | 8e44cad8 | 55 | 2/6 | 3 | 1 | 23 |
| 8 | 14ba3329 | 62 | 4/9 | 7 | 2 | 24 |
| 8 | f7b3373c | 100 | 8/16 | 11 | 3 | 24 |
| 8 | 3ab0d297 | 67 | 4/9 | 7 | 2 | 24 |

## Đối chiếu kết quả

- T6.2.1b hoạt động trong `bc258691` và `3034cc06`. Cả hai ghi nhận NO_PROGRESS trong work_grounding và công bố WORK_VERIFIED_EVIDENCE_ONLY với 23 và 24 nguồn. Tổng cộng có 12 tập hợp lệ từ 13 lần giao Work. Không lần nào Orchestrator giao lại cho Work sau khi đã có tập hợp lệ. Chưa kiểm chứng được việc dùng lại tập hoặc sửa ID trên live.
- Ca 3 bác bỏ đúng nhận định mọi đường đến nghiệm thu đều qua callback trong cả ba lượt. Đường qua bộ kiểm thử giả lập tránh callback. Điều kiện hoàn thành kiểm thử đầu cuối vẫn đòi hỏi cả hai đầu vào.
- Ca 5 chỉ kiểm tra Risk qua agent Risk cho 1, 1 và 2 task. Các đánh giá này đều STALE. Cả ba lượt đều thiếu dữ liệu cho yêu cầu kiểm tra từng task.
- Ca 7 có ít nhất một lỗi suy luận. Run `14a3f6f4` nhận ra nhánh giả lập nhưng lại khẳng định mọi đường tới nghiệm thu đều qua callback. Theo 11 cạnh trong PostgreSQL, chỉ 2/3 đường đi qua callback.
- Ca 8 cả ba lượt nhận ra mốc 22/12 đã trượt. Run `f7b3373c` gặp WORK_SOURCE_INVALID ở lần giao Work đầu, sau đó đọc lại và trả lời ở lượt gốc thứ 8/8. Vẫn cần kiểm tra ngân sách sửa đầu ra cuối trong T6.2.1c. Chưa chấm toàn bộ khuyến nghị điều hành.

105/105 phản hồi HTTP có mã 200. Log ghi nhận một lỗi malformed_tool_call nhưng không có run thất bại. Không còn job chờ hay khoản MODEL, TOOL, HANDOFF chưa quyết toán. Dấu vân tay của dự án, 10 task, 11 quan hệ, 2 blocker và 50 đánh giá Risk khớp trước và sau chạy.
