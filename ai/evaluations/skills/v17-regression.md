# Vì sao tỷ lệ trả lời của v17 giảm?

25/12/2026 · [T9](work-t9-release.md) · [Đợt tự chọn endpoint](dynamic-context-live.md)

**Không tái hiện được mức giảm từ 8/9 xuống 3/9 khi chạy cùng tuyến.** Mã cũ đạt 6/9 và mã mới 7/9. Chênh lệch một lượt nằm ở ca 7, nơi bản mới dùng lại lịch sử sau khi Work hết giờ. Chưa đủ căn cứ nói bản mới tốt hơn hay quy mức giảm trước đó cho thay đổi ngân sách ngữ cảnh.

Có hai yếu tố đã xác minh trong đợt trước. Trần riêng từng bản sao chặn 3 lần gửi ở v17 lần hai, ảnh hưởng ca 5 và 7. Cả ba lượt ca 8 của v17 đều thất bại ở bước tổng hợp dù còn đủ hàng Work. T9 từng ghi nhận hai báo cáo sai ở ca 8 là `ANSWERED`. So sánh 8/9 với 3/9 chỉ đo khả năng phát câu trả lời. Không thể phân bổ chính xác năm lượt chênh lệch cho từng nguyên nhân từ dữ liệu lịch sử.

## Kết quả trên cùng tuyến Morph FP8

| Mã | Ca 5 | Ca 7 | Ca 8 | Tổng ANSWERED | Trung vị giây/lượt | HTTP | Reasoning / tổng token đầu ra đã biết |
|---|---:|---:|---:|---:|---:|---:|---:|
| Cũ | 3/3 | 2/3 | 1/3 | 6/9 | 131 | 81 | 71.883 / 128.662 |
| Mới | 3/3 | 3/3 | 1/3 | 7/9 | 117 | 85 | 72.903 / 130.770 |

- Mỗi bản có 3 phản hồi chạm giới hạn đầu ra. Reasoning chiếm khoảng 56% tổng đầu ra đã biết ở cả hai bản. Không thấy mức tăng chung đủ giải thích sự sụt giảm. Không ghi nhận lỗi tràn ngữ cảnh đầu vào hoặc lần gửi bị chặn bởi trần chi phí chung.
- Ca 5 có 5, 9, 9 bản ghi Risk cũ ở ba lượt mã cũ và 9, 9, 8 ở mã mới. Cả sáu lượt đều thiếu ít nhất một đánh giá trong kết quả Work. Lượt mới cuối còn thiếu xác nhận phân công của hai việc. Gateway báo lỗi kích thước nhóm tool ở Work 6 lần trên mã cũ và 5 trên mã mới tính chung các ca chấm điểm.
- Ca 7 lần ba ở mã cũ có `TOOL_BATCH_LIMIT` tại Work, request gốc cuối bị hủy sau 32,479 giây, lượt dừng `BUDGET_EXHAUSTED`. Ở mã mới Work báo `SPECIALIST_TIMEOUT`, câu trả lời nêu rõ dùng lại dữ liệu lượt trước. Không tính đó là xác minh mới.

## Ca 8 · Đối chiếu từng báo cáo Ban Giám đốc

| Lần | Mã cũ | Mã mới |
|---|---|---|
| 1 | `8bd0f7a7` hết 8.192 token, sau đó yêu cầu nhóm công cụ không được phép chạy chung (`TOOL_BATCH_REQUIRES_READS`). | `777dd1b1` thấy 10 việc, 11 cạnh và 2 blocker. Hai phản hồi đều hết 8.192 token dù không còn tool. Reasoning chiếm 5.634 rồi 7.182 token. Dừng `MODEL_INVALID_OUTPUT`. |
| 2 | `7be932dd` hết 8.192 token hai lần với 3.824 và 4.143 token reasoning. Dừng `MODEL_INVALID_OUTPUT`. | `e859bb86` trả báo cáo sau 76 giây. Nêu đúng 10 việc, 3 đã xong, mốc 22/12 đã qua, vấn đề sandbox và hai nhánh hội tụ tại nghiệm thu. Phân biệt 3 đường đến nghiệm thu với 2 cạnh vào trực tiếp khi sử dụng báo cáo. |
| 3 | `4df054ff` ghi `ANSWERED` nhưng Work dừng `TOOL_OUTPUT_LIMIT`. Câu trả lời cho biết thiếu dữ liệu. Không có báo cáo dùng được. | `8cc3e7e7` có 3 bàn giao. Bản chiếu cuối lược 12 dòng, còn 6 việc, 3 cạnh và 2 blocker. Hai HTTP cuối đều 200 và `stop`, lần lượt 285 và 246 token đều thuộc reasoning, content rỗng. Gateway ghi `final_schema` hai lần. |

Ở lần 3 bản mới, dữ liệu bị lược và đầu ra rỗng cùng xuất hiện. Chưa xác định được quan hệ nhân quả. Đây là trường hợp cần giữ khi kiểm tra lại phép chiếu nhiều bàn giao. Ở lần 1, đủ hàng vẫn có thể hết ngân sách đầu ra. Không có cơ sở tăng cửa sổ đầu vào để xử lý hai loại lỗi này.

## Thử yêu cầu viết gọn trên cùng đầu vào

Lấy request Orchestrator ngay sau Work của `e859bb86` ở bản mới, gồm 10 việc, 11 phụ thuộc, 2 blocker và 5 định nghĩa tool. Phát lại ba cặp đồng thời theo từng cặp, đảo thứ tự khởi tạo ở cặp hai. Giữ nguyên dữ liệu và tùy chọn. Biến thể brief chỉ nối thêm vào cuối system prompt dòng sau.

> Keep the final user-facing report within 350 words. Lead with the decision and give each supporting fact once.

| Cặp | Gốc · kết thúc | Reasoning / tổng | Giây | Viết gọn · kết thúc | Reasoning / tổng | Giây |
|---|---|---:|---:|---|---:|---:|
| 1 | length | 5.954 / 8.192 | 34,391 | stop | 973 / 1.968 | 9,173 |
| 2 | tool_calls | 2.999 / 3.900 | 15,342 | stop | 1.033 / 2.084 | 9,829 |
| 3 | length | 5.237 / 8.192 | 35,643 | stop | 2.673 / 3.579 | 15,433 |

Trung vị reasoning giảm từ 5.237 xuống 1.033 token, thời gian từ 34,391 xuống 9,829 giây. Đây là sáu lần gọi riêng ở bước tổng hợp. Không thực thi tool tiếp, không chạy bộ duyệt đầu ra của ứng dụng. `tool_calls` có thể là bước trung gian hợp lệ. Chính lượt gốc `e859bb86` đã trả lời với 7.399 token, cho thấy biến động trên cùng đầu vào. Cache và tải dịch vụ không được cố định. Thử nghiệm này đo tác động của yêu cầu viết ngắn trên một mẫu, chưa tách được ảnh hưởng của từng câu trong prompt v17 hay so sánh v17 với v16.

Cả ba bản ngắn nhắc đến hạn 22/12, sandbox và 7 việc chưa xong. Vẫn có lỗi nội dung. Bản 1 đếm chuỗi từ sandbox dài nhất là 7 việc, trong khi 2 nhánh đi song song và đường dài nhất từ sandbox tới triển khai qua đối soát chỉ gồm 6 việc. Bản 3 loại trừ ảnh hưởng của năng suất nội bộ dù không có dữ liệu chứng minh. Không dùng `stop` để chấm đúng. Con số 350 là chỉ dẫn mềm, ba đầu ra có 461–505 đơn vị khi tách theo khoảng trắng.

## Thiết kế đối chứng

- So sánh cùng `orchestrator-tool-loop.v17` trên mã Python ở `4f53cdf` (old) và `e940d28` (new). Nạp các module cũ từ Git trong tiến trình riêng trên checkout chính. Dùng chung môi trường và lược đồ hiện tại. Đây là phép chạy lại theo commit gần T9, không tái tạo được các thay đổi chưa commit, thời điểm hay tuyến provider của T9.
- Git không ghi nhận thay đổi trong thư mục prompt Orchestrator giữa hai commit. Phần dữ liệu gửi thực tế còn phụ thuộc kết quả đọc, phép chiếu, danh mục công cụ và sửa lỗi. Nhiều thay đổi nằm giữa hai commit, gồm sửa quyết định gọi tool, chiếu Work và phục hồi ngữ cảnh. Bản mới bật `smaller-prompt-v1` với `1214-auto-observe-v1` cho tổ chức demo.
- Ba cặp PostgreSQL độc lập từ cùng mẫu Sao Mai Checkout, API qua ASGI và worker thật. Mỗi cặp chạy song song hai bản. Chạy ca 1 và 8 trước, sau đó ca 7 nối hội thoại ca 1 và ca 5 mở riêng. Mỗi bản có 9 lượt tính điểm, loại 3 lượt mở hội thoại. Kiểm tra dữ liệu dự án, việc, phụ thuộc, blocker và Risk trước và sau trên từng bản sao.
- Cố định OpenRouter `deepseek/deepseek-v4.1-flash-1214`, Morph FP8, ZDR, reasoning low, tắt chuyển tuyến. Giữ giới hạn gốc 8.192 token và tối đa 60 giây cho mỗi request của Orchestrator, Work 8.000 token. Giữ giới hạn lượt như [đợt trước](dynamic-context-live.md). Dùng chung 0,74 USD còn trong trần 1,50 USD. Giữ 0,055 USD cho mỗi HTTP cho tới khi có chi phí thực.
- [CSV lượt](v17-regression-runs.csv) ghi trạng thái cuối, lỗi gateway theo thứ tự, thời gian toàn lượt và tổng token có biên nhận. Các cột hàng Work trống khi bản cũ thiếu phép đo. [CSV HTTP](v17-regression-attempts.csv) nối theo `run`, `step` là thứ tự gửi trong lượt. `root` là Orchestrator, `InvestigationFinal` là các bước của Work. `tools` đếm định nghĩa được gửi. `response_format` chỉ ghi sự hiện diện của trường HTTP, ứng dụng vẫn có thể kiểm tra schema sau khi nhận.
- `sec` đo từ lúc gửi tới khi đọc phản hồi hoặc bị hủy. `completion` gồm `reasoning` do provider báo và `other` tính bằng hiệu hai số. Phần còn lại có thể gồm JSON và đối số tool. `chars` đo độ dài trường content trước khi kiểm tra. Không dùng các số này làm độ dài câu trả lời được duyệt. Không lưu nội dung reasoning trong báo cáo.

Năm lần gọi Risk không gửi trường effort và dùng giới hạn riêng. Cột `child_failures` ghi lý do dừng của tác vụ con thất bại kể cả khi lượt gốc có câu trả lời. Số liệu trong bảng loại trừ cả 6 lượt mở hội thoại và 6 lần phát lại prompt.

## Kiểm tra và quyết định

Đối soát 24 lượt ứng dụng và 6 lần phát lại với 213 lần gửi, 212 biên nhận HTTP 200 và một lần hủy chưa có biên nhận. Chi phí đã biết 0,180263780 USD, cộng dự phòng thành 0,235263780 USD. Cộng cả đợt trước và dự phòng là 0,985320690 USD. Digest của năm nhóm dữ liệu khớp trước và sau trên cả sáu bản sao. Hai nhóm kiểm thử ngoại tuyến trong [hướng dẫn đợt trước](dynamic-context-live.md) đạt 25 và 189 test.

Giữ v16 làm đối chứng, chưa mở rộng v17. Ưu tiên thử yêu cầu viết gọn qua toàn bộ worker trên nhiều mẫu, chấm riêng tính đúng của quan hệ, nguyên nhân và thời hạn. Kiểm tra thêm đường xử lý content rỗng và mất hàng sau nhiều bàn giao. Chưa thay prompt chạy thật, chưa có duyệt độc lập và chưa đạt điều kiện 3/3 báo cáo đúng.
