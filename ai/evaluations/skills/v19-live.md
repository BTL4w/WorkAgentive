# Đối chứng live v18 và v19 trên Sao Mai Checkout

27/12/2026 · [Kế hoạch và điều kiện phát hành](dynamic-context-budget-implementation-plan.md) · [Kiểm tra ngoại tuyến](v19-replay.md) · [24 lượt](v19-live-runs.csv) · [200 yêu cầu](v19-live-attempts.csv)

**Giữ v18 và v19 tắt mặc định.** V18 xuất được cả ba báo cáo cho Ban Giám đốc nhưng cả ba còn lỗi. V19 không xuất được báo cáo nào. Hai lần dừng trước khi kiểm tra, một lần hết token trong bước kiểm tra. Cả hai bản đạt **0/3 báo cáo đúng** so với yêu cầu 3/3.

## Kết quả chính

Mỗi bản có chín lượt tính điểm, gồm ba lần cho mỗi ca 5, 7 và 8. Kết quả tính cả lượt thất bại. V19 thiếu một biên nhận ở ca 8 nên token và chi phí chỉ là phần đã xác nhận.

| Chỉ số | v18 | v19 |
|---|---:|---:|
| Trạng thái `ANSWERED` | 9/9 | 6/9 |
| Có nội dung giải quyết yêu cầu, kể cả một phần | 9/9 | 4/9 |
| Đúng / một phần / thất bại | 0 / 9 / 0 | 0 / 4 / 5 |
| Trung vị giây/lượt | 82 | 92 |
| Lượt có `compacted_calls > 0` ở lần ghi cuối | 2/9 | 3/9 |
| Đọc / trong đó trùng công cụ và đối số / xác minh riêng | 96 / 0 / 51 | 77 / 4 / 36 |
| Lần gửi HTTP / có biên nhận | 62 / 62 | 70 / 69 |
| Token vào / ra | 792.267 / 108.440 | 757.114 / 127.567 |
| Token reasoning trong đầu ra | 68.755 | 91.966 |
| Chi phí đã xác nhận (USD) | 0,057298881 | 0,063866496 |

| Ca | Trung vị giây v18 → v19 | HTTP v18 → v19 | USD đã xác nhận v18 → v19 |
|---|---:|---:|---:|
| 5 · Phân công, điểm đã lưu và dự báo | 69 → 91 | 21 → 23 | 0,016261345 → 0,023889780 |
| 7 · Điểm nghẽn và kế hoạch ba ngày | 117 → 6 | 21 → 13 | 0,022379722 → 0,009313424 |
| 8 · Báo cáo Ban Giám đốc | 90 → 115 | 20 → 34 | 0,018657814 → 0,030663292 |

Trung vị 6 giây của v19 ở ca 7 phản ánh hai lượt chỉ hỏi lại tên dự án, không thể dùng để kết luận lập kế hoạch nhanh hơn.

## Vì sao kết quả chưa đạt

**Ca 5 thiếu dữ liệu từ bước đọc.** Cả sáu lượt đều thấy 10 việc đã phân công, đọc chín đánh giá cũ và xác minh fingerprint của đúng chín mã việc. Năm lượt thiếu triển khai thử, một lượt thiếu sandbox. Mỗi lượt Work dùng 3–4 lần đọc khác, 9 lần đọc Risk và 9 lần xác minh. Với 22 lượt công cụ, không còn đủ hai lượt để đọc và xác minh việc cuối. Bốn kết quả ghi rõ thiếu độ phủ Risk. Không suy ra cả sáu lần model đều chọn kiểm tra toàn bộ.

**H3 sửa được một số nhận định.** Trong chín ca chính của v19, năm lần gọi kiểm tra tiêu tốn 59.221 token vào, 32.727 token ra, 111,230 giây HTTP cộng dồn và 0,012803473 USD. Bốn lần trả quyết định với tổng cộng tám chỉnh sửa. Áp dụng lại các chỉnh sửa vào bản nháp cho kết quả khớp văn bản đã xuất ở cả bốn lần. Có bốn chỉnh sửa về đường đi, hai về trạng thái, một về phạm vi và một về nhận định thiếu căn cứ. Chưa thấy chỉnh sửa nào biến dữ kiện đúng thành sai trong mẫu này. Vẫn có lỗi bỏ sót và chưa có duyệt độc lập.

**H3 cũng có thể làm mất ngữ cảnh cho lượt sau.** Trong ba lượt mở hội thoại của v19, lần đầu tốn 7.327 token đầu ra để giữ nguyên bản nháp. Lần hai dùng cả 8.192 token cho reasoning và lần ba hết thời gian. Hai lần sau không có câu trả lời để ca 7 tham chiếu. Ở ca 8 lần hai, cả 8.192 token kiểm tra cũng dành cho reasoning.

**Ưu tiên tiếp theo** là kiểm tra ngoại tuyến cách dành đủ lượt cho danh sách việc và Risk trước các lượt đọc tùy chọn, sau đó thử giảm lượng đầu ra cần cho H3. Tách lỗi thu gọn sau nhiều bàn giao khỏi lỗi kiểm tra bản nháp. Giữ kiểm tra quyền, xác minh fingerprint và giới hạn hiện tại. Chưa có căn cứ để tự động công bố bản nháp khi H3 thất bại.

## Đối chiếu câu trả lời

| Ca và lần | v18 | v19 |
|---|---|---|
| 5 · 1 | Một phần. Mở đầu phủ định điểm dùng được cho cả dự án, sau đó thừa nhận chưa kiểm tra triển khai. | Một phần. H3 sửa đường đi qua callback. Còn thiếu sandbox và mô tả ba việc đã xong như chưa ghi nhận rủi ro dù Work trả `STALE`. |
| 5 · 2 | Một phần. Suy ra triển khai chưa từng được đánh giá và các việc khác chắc chắn sẽ trượt tiếp. | Một phần. H3 sửa nhận định về mọi đường đi và phân biệt chưa kiểm tra triển khai với không có bản ghi. Vẫn thiếu một việc. |
| 5 · 3 | Một phần. Gọi việc triển khai chưa kiểm tra là chưa có dữ liệu. | Một phần. H3 làm rõ hai đường vào nghiệm thu và giới hạn nhận định về ngày mục tiêu trong dữ liệu đã đọc. Work chưa kiểm tra triển khai. |
| 7 · 1 | Một phần. Nêu đúng 2/3 đường và có kế hoạch ba ngày, nhưng giới hạn khả năng làm song song ở kiểm thử và đối soát dù kiểm thử còn có thể song song với hiển thị lịch sử. | Một phần. H3 phân biệt ngày bàn giao mẫu QR 09/12 với ngày đóng blocker 12/12 và sửa mô tả nhánh dài nhất. Vẫn nói cả sáu việc đều bị chặn dù chỉ có bằng chứng về quan hệ phụ thuộc. |
| 7 · 2 | Một phần. Dùng ngày đến hạn làm ngày hoàn thành bộ kiểm thử, báo trễ 9–17 ngày thay vì 5–17 ngày. | Thất bại. Chỉ hỏi lại tên dự án sau khi ca 1 chạm trần đầu ra trong H3. |
| 7 · 3 | Một phần. Nêu đúng một việc trực tiếp và năm gián tiếp, nhưng đề xuất đóng callback bằng kiểm thử giả lập khi sandbox chưa sẵn sàng. Phần sau đếm hai việc đã xong thay vì ba. | Thất bại. Hỏi lại tên dự án sau khi ca 1 dừng với `MODEL_UNAVAILABLE` do timeout khi kiểm tra. |
| 8 · 1 | Một phần. Đúng hạn và hai nhánh. Quy toàn bộ chậm trễ cho ngân hàng và coi 12/12 là ngày hoàn thành bộ kiểm thử. | Thất bại. Gọi Work hai lần. Lịch sử 29.749 byte vượt trần 24.869 byte sau khi thu gọn. Dừng `HISTORY_LIMIT` trước H3. |
| 8 · 2 | Một phần. Loại trừ nguyên nhân kỹ thuật thiếu căn cứ, nói các việc khác chưa bắt đầu dù callback đang làm. | Thất bại. Bản nháp 5.736 ký tự. H3 chạm trần 8.192 token, dừng `MODEL_INVALID_OUTPUT`. |
| 8 · 3 | Một phần. Nêu đúng 2/3 đường, nhưng đếm 5 thay vì 6 việc sau sandbox và nhầm ngày đóng blocker QR. | Thất bại. Sau ba lần bàn giao, yêu cầu tổng hợp bị hủy. Lượt dừng `BUDGET_EXHAUSTED` sau 183 giây, trước H3, dù còn đủ 10 việc, 11 cạnh và 2 blocker. |

Hai lượt hỏi lại ở ca 7 là phản ứng thận trọng khi thiếu ngữ cảnh. Hệ thống ghi `ANSWERED` cho cả hai. Người dùng vẫn chưa nhận được phân tích và kế hoạch ba ngày trong hội thoại đó.

## Đối soát cả đợt

Phiên đầu gián đoạn giữa cặp thứ ba. Giữ hai cặp hoàn tất và chạy lại cả cặp thứ ba trên hai bản sao mới để không tính thời gian gián đoạn. Các dòng `3-interrupted` chỉ có trong CSV từng yêu cầu và chỉ tính vào ngân sách.

| Nhóm | Yêu cầu | HTTP 200 | Thiếu biên nhận | USD đã xác nhận |
|---|---:|---:|---:|---:|
| 18 lượt tính điểm | 132 | 131 | 1 | 0,121165377 |
| 6 lượt mở hội thoại | 40 | 39 | 1 | 0,036790613 |
| Cặp bị ngắt | 28 | 25 | 3 | 0,023962130 |
| Tổng | 200 | 195 | 5 | 0,181918120 |

Ba yêu cầu mất biên nhận khi phiên cũ bị ngắt. Hai yêu cầu bị hủy ở lần chạy lại là bước kiểm tra ca 1 và tổng hợp ca 8 của v19. Giữ dự phòng 0,30 USD cho cả năm, đưa tổng chi phí đã biết cộng dự phòng lên **0,481918120 USD**. Chưa xác định chi phí chính xác của từng yêu cầu thiếu biên nhận. Lúc 01:59 ngày 27/12 theo giờ Việt Nam, OpenRouter báo mức dùng trong ngày của khóa là 0,183931252 USD và hạn mức còn 0,809554755 USD. Số liệu theo khóa có thể gồm hoạt động khác.

## Cách đo và giới hạn

- Chạy trên `main` tại `9a4b39b`, cùng mã runtime. Dùng câu hỏi UI gốc [T9](work-t9-release.md) qua API ASGI và worker thật với quyền quản lý demo, tiếng Việt, múi giờ Asia/Ho_Chi_Minh. Mỗi cặp chạy hai phiên bản đồng thời. Mỗi bản mở ca 1 và 8 trong hai hội thoại riêng, sau đó nối ca 7 vào ca 1 và mở mới ca 5. Giữ cả kết quả lỗi. Sáu lượt mở hội thoại chỉ dùng làm ngữ cảnh.
- Cùng mẫu PostgreSQL Sao Mai Checkout, mỗi bản sao dùng namespace Redis riêng. Đối chiếu phiên bản prompt ở API và worker, chính sách `smaller-prompt-v1`, hồ sơ `1214-auto-observe-v1` và release `work-investigation-v4`. Kiểm tra digest trước và sau trên sáu bản sao hoàn tất cho 1 dự án, 10 việc, 11 cạnh, 2 blocker và 90 bản ghi Risk.
- OpenRouter `deepseek/deepseek-v4.1-flash-1214`, Morph FP8, ZDR, không chuyển tuyến, không streaming. Trần 8.192 token đầu ra ở Orchestrator, 8.000 ở Work. Giữ 0,06 USD cho mỗi yêu cầu thiếu biên nhận. Ngưỡng dừng 0,95 USD cho cả đợt trong ngân sách 1 USD. Không thay đổi cấu hình mặc định của ứng dụng.
- [CSV từng lượt](v19-live-runs.csv) ghi thời gian từ tạo đến hoàn tất, làm tròn đến giây, kể cả lượt lỗi. `reads` gồm các công cụ gốc ngoài bàn giao và lượt đọc của chuyên gia, tách lượt đối chiếu fingerprint. `work_distinct_risk` chỉ đếm mã việc có bằng chứng Risk do Work trả về. `visible_*` và `compacted_calls` lấy từ lần ghi lịch sử cuối. `review_seconds` là thời gian HTTP của riêng bước H3. Ô trống biểu thị thiếu phép đo hoặc không áp dụng.
- [CSV từng yêu cầu](v19-live-attempts.csv) nối bằng `run`. `root` là Orchestrator ngoài bước kiểm tra, `WorkAnswerReview` là H3. `other` bằng đầu ra trừ reasoning, có thể chứa đối số công cụ. Chi phí lấy từ `usage.cost`. Cả hai phiên bản tự chọn lượt đọc và tự viết bản nháp. Lịch sử, bộ nhớ đệm và độ trễ có thể khác. Chỉ phần chi phí HTTP gắn trực tiếp với H3 đo được riêng.
- Chấm theo [tiêu chí live](dynamic-context-live.md) trên văn bản đã xuất, đối chiếu dữ liệu và nhật ký. Đúng khi đáp ứng đủ và có căn cứ, một phần khi hữu ích nhưng thiếu hoặc suy diễn, thất bại khi dừng hoặc không đáp ứng mục tiêu chính. Chưa có người duyệt độc lập. Mẫu live đã qua hạn triển khai và các bản ghi Risk đọc được ở ca 5 đã cũ. Cần kiểm tra riêng tình huống trước hạn và đủ 10 điểm còn hiệu lực trước khi mở rộng.
