# Sao Mai Checkout · Đối chứng ngày 20/12/2026

**9/9 câu tìm đúng nguyên nhân, 8/9 câu trình bày đủ hai nhánh đến triển khai thử.** Trong cả 8 lượt đọc đủ, Work chuyển về đủ 7 liên kết và câu trả lời trình bày đúng hướng. Lượt thiếu liên kết đã thiếu từ bước đọc.

## Kết quả live

| Cấu hình Work 1.4.0 | Đúng nguyên nhân | Đủ hai nhánh | Trung vị giây | Gọi model | Phí USD |
|---|---:|---:|---:|---:|---:|
| A · Không chèn văn bản Skill | 3/3 | 3/3 | 34,6 | 25 | 0,0131680779 |
| B · Chèn trực tiếp | 3/3 | 3/3 | 36,6 | 27 | 0,0149236671 |
| C · Nạp gói đã ghim | 3/3 | 2/3 | 48,3 | 30 | 0,0194318439 |

Trung vị chỉ tính câu điều tra. Chi phí và số lần gọi tính cả ba lời chào. [Số đo](matched-measurements-20261220.jsonl) ghi đủ 12 lượt ANSWERED, 82 lần gọi, 601.096 token vào và 70.792 token ra, tổng 0,0475235889 USD. Không còn khoản chờ đối soát của đợt này. A, B, C lần lượt có 0, 16, 17 yêu cầu mang hướng dẫn. C có 6 biên nhận nạp gói. Trong quá trình chạy, gateway báo 9 lần model tạo lệnh công cụ sai định dạng và 2 lần chạm trần đầu ra. C có một lần đọc lặp.

**Giới hạn khi kết luận.** Với cùng trần đầu vào và hướng dẫn chung mới, A cũng đạt 3/3. Mỗi cách hỏi chỉ thử một lần mỗi cấu hình. Chưa đủ cơ sở kết luận Skill có lợi hay gây hại. So với [P0](p0-results.md), phiên bản Work của A, cách chọn bằng chứng và hướng dẫn chung đều đã đổi. Không suy ra tác động riêng của từng thay đổi bằng so sánh hai đợt.

**Lượt thiếu liên kết.** Trong [bảng đối chiếu](matched-sao-20261220.csv), `8599785e3655` đọc trang 1 theo cả hai hướng từ sandbox, rồi trang 1 ngược từ nghiệm thu. Cả hai còn trang 2. Hai lượt đọc thông tin dự án và danh sách việc, hai lượt đọc quan hệ cùng bốn lượt kiểm tra blocker dùng hết tám lượt đọc. Work giữ đủ sáu quan hệ đã đọc. Chưa xác minh được nghiệm thu → triển khai. Không có căn cứ quy lỗi cho cách nạp gói.

**Lỗi ngoài hai tiêu chí.** Lượt `d1a375890b3b` nói các hạn phía sau đã qua, dù vào ngày 20/12 mốc triển khai 22/12 vẫn ở phía trước. Lượt `ceaa16a0915c` nói đã đọc hết 8/8 việc trong khi dự án có 10. Lượt `476f83a0a8ba` cũng tự mâu thuẫn về số việc quá hạn. Cần kiểm tra riêng cách báo tổng số và so sánh ngày trước khi xem xét phát hành.

## Vì sao trước đây bị mất liên kết?

Ở Sao Mai, nhiệm vụ kích hoạt sandbox bị chặn vì ngân hàng chưa cấp mã merchant cho 5 cửa hàng. Sau sandbox là tích hợp callback, rồi có hai đường phụ thuộc cần trình bày.

- Callback → kiểm thử giao dịch QR → nghiệm thu.
- Callback → xuất bảng đối soát → hiển thị lịch sử thanh toán → nghiệm thu.

Cả hai cùng đi tiếp từ nghiệm thu đến triển khai thử. Đó là các quan hệ đã lưu trong dự án. Phép thử chỉ điều tra và giải thích, không tạo kế hoạch.

**Chọn bằng chứng.** Một lượt có thể chứa hơn 16 bản ghi. Cách cũ ưu tiên các liên kết đọc gần nhất, kể cả những việc đứng trước sandbox. [Work](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) nay ưu tiên những liên kết đi từ việc có blocker tới các việc phía sau theo khoảng cách, luôn giữ cả hai đầu liên kết. Khi bằng điểm, thứ tự đọc vẫn quyết định. Giới hạn 16 bản ghi vẫn có thể làm mất đường dài hoặc nhiều đường cạnh tranh.

**Kiểm tra trên dữ liệu cũ.** Với 45 lượt Sao Mai trong [đợt trước](p0-results.md), dựng lại các bản ghi theo thứ tự đọc thành công và chọn lại ở 31 gói chạm trần 16 mục. Cách chọn cũ tái hiện đúng tập mã bằng chứng ở cả 31 gói. Giữ nguyên những gói còn lại. Gộp các liên kết theo lượt rồi đối chiếu với bảy quan hệ trong [đáp án](work-cases.json).

| Số lượt chuyển đủ 7 liên kết | A | B | C | Tổng |
|---|---:|---:|---:|---:|
| Công cụ thực sự đọc đủ | 3 | 9 | 9 | 21 |
| Work chuyển đủ trước sửa | 2 | 5 | 5 | 12 |
| Chọn lại với cùng dữ liệu | 3 | 9 | 9 | 21 |

[18 lượt thay đổi](matched-replay-20261220.csv) gồm 9 lượt khôi phục đủ bảy liên kết và 9 lượt khôi phục phần đã đọc trong chuỗi chỉ có sáu liên kết. Phép thử này giữ nguyên các lần đọc và không gọi lại model. Không dùng số lượt khôi phục để tính điểm câu trả lời.

**Chọn hướng đọc.** Truy ngược từ nghiệm thu tìm được các việc đầu vào nhưng không xác minh được bước triển khai phía sau. Work nay phân biệt truy ngược để tìm nguyên nhân và truy xuôi để xem ảnh hưởng. Khi thấy nhiều việc cùng đi vào điểm bắt đầu của truy vấn ngược, Work có thể nhắc model kiểm tra tiếp theo hướng xuôi nếu còn lượt đọc và không còn trang chờ. Gợi ý chỉ dùng mã nhiệm vụ quan sát được trong phạm vi cho phép. Model vẫn chọn các lần đọc.

**Diễn giải.** [Orchestrator](../../src/work_management_ai/agents/orchestrator/prompts/conversation_v1.py) được hướng dẫn đối chiếu từng mũi tên với liên kết trực tiếp, nêu điểm tách, điểm hội tụ, bước kế tiếp và khoảng trống.

## Kiểm tra riêng bước tổng hợp

Dùng cùng câu hỏi Sao Mai C và cùng gói 16 bản ghi của lượt cũ `0142946e0d69`. Gói này có đủ bảy liên kết với tên hai đầu, nhưng câu trả lời lịch sử từng đặt sai điểm tách. Dựng lại phần dữ liệu hiển thị qua `WorkEvidenceProjection`, đưa vào một cặp gọi và trả kết quả Work, tắt công cụ ở bước trả lời, trần đầu ra 4.096 token. Không đưa câu trả lời cũ hoặc đáp án vào yêu cầu. Đây là phép thử có kiểm soát trên một gói, không tái tạo toàn bộ lịch sử phiên.

[Ba cặp thử](matched-synthesis-20261220.csv) đổi thứ tự bằng seed 712. Hướng dẫn cũ ở `505cd01` đạt **1/3**, hướng dẫn mới đạt **3/3**. Một câu cũ chỉ liệt kê công việc mà không nêu rõ điểm tách. Câu còn lại thiếu liên kết từ lịch sử thanh toán đến nghiệm thu. Một câu mới vẫn đếm sai thành bảy việc sau sandbox dù chỉ có sáu. Mẫu nhỏ, cùng một tình huống, chưa đo được mức cải thiện trên dự án khác.

Sáu lần gọi riêng tiêu tốn 39.951 token vào, 9.417 token ra và 0,0037793838 USD. **Tổng đợt mới là 0,0513029727 USD cho 88 lần gọi** tính cả 12 lượt live. Phép chọn lại dữ liệu cũ không phát sinh phí.

## Cách đo

- Dùng [lịch đối chứng](README.md#đối-chứng-sao-mai-với-cùng-ngân-sách) trên bản sao PostgreSQL riêng của cùng bộ demo, Chromium và worker cục bộ. Giữ model `deepseek/deepseek-v4.1-flash-1017` và endpoint `sail-research/fp4`. Mỗi cấu hình nhận ba cách hỏi gồm hỏi trực tiếp, chào rồi hỏi và diễn đạt khác. Không đưa đáp án hay nhãn cấu hình cho model.
- Kiểm tra cùng phiên bản Work 1.4.0, trần đầu vào 508.000 token cho mỗi lần giao việc, Orchestrator v16 và dữ liệu trước và sau mỗi lượt. A dùng cùng chính sách và quyền với B/C nhưng không mang văn bản Skill. B chèn nội dung đã kiểm tra. C nạp gói. Trình chạy cục bộ đặt 16.384 token đầu ra cho yêu cầu thiếu trần và kiểm tra trước khi gửi. Đây là thiết lập riêng của lần chạy, không có trong mã băm worker. Khi chạy lại phải kiểm tra giá trần theo thiết lập thực.
- Chấm bằng câu trả lời và nguồn cùng lượt, ẩn nhãn cấu hình và xáo trộn trong các nhóm đã hoàn tất. Người thực hiện thử nghiệm cũng là người chấm. Một câu đạt tiêu chí hai nhánh khi cả câu trả lời và dữ liệu đọc cùng chứng minh đủ bảy quan hệ đúng hướng. Điểm này không kiểm tra tất cả phát biểu về ngày hạn, trạng thái hay mức độ chắc chắn.
- Dự phòng 0,10 USD trước từng lần gọi trong trần chung 0,16 USD, giữ riêng 0,21 USD cho yêu cầu cũ. Tính phí theo biên nhận, gồm cả lần gọi không trả về kết quả hợp lệ. Lịch ngắn không chạy T17, không chấm phát hành và không thay đổi cấu hình triển khai.
