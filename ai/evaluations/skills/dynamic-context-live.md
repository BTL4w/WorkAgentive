# Đánh giá live ngân sách ngữ cảnh trên Sao Mai Checkout

25/12/2026 · `main` tại `e940d28` · [Kế hoạch](dynamic-context-budget-implementation-plan.md) · [Đối chứng T9](work-t9-release.md)

**Giữ v16 làm đối chứng, chưa mở rộng v17.** Cả hai bản đạt 0/3 báo cáo Ban Giám đốc. Cả sáu lần chiếu cuối của ca 8 đều có 10 việc, 11 quan hệ và 2 blocker. Không có lần nào provider báo tràn ngữ cảnh bằng mã đã xác minh. Việc giữ đủ hàng Work chưa bảo đảm đầu ra dùng được. Không thể kết luận hiệu quả phục hồi F từ các lần gọi live này.

## Phạm vi và cách chấm

- Dùng cùng mã nguồn, mô hình OpenRouter `deepseek/deepseek-v4.1-flash-1214`, reasoning low, ZDR, tự chọn endpoint, Work 1.7 và release `work-investigation-v4`. Cả v16 và v17 chạy với chính sách `smaller-prompt-v1` và hồ sơ `1214-auto-observe-v1` đã kiểm tra trên pin từng lượt. Chỉ mở cờ cho tổ chức demo trong tiến trình thử. 1214 vẫn dùng cận byte.
- Ba cặp bản sao độc lập từ cùng mẫu PostgreSQL, namespace Redis riêng, API qua ASGI, worker thật, quyền quản lý, múi giờ Asia/Ho_Chi_Minh. Mỗi cặp chạy v16 và v17 đồng thời. Trong mỗi bản sao chạy ca 1 và 8, sau đó ca 7 nối đúng hội thoại ca 1 và ca 5 mở hội thoại mới. Câu hỏi gốc từ bốn lượt UI ghi trong T9. Thứ tự ghép cặp khác T9. Nhà cung cấp và cache có thể đổi theo request.
- Ngân sách 0,25 USD mỗi bản sao, 1,50 USD cả đợt, giữ 0,055 USD mỗi HTTP chưa có chi phí. Lọc giá tối đa 0,09 USD cho đầu vào và 0,30 USD cho đầu ra trên một triệu token, phí mỗi request bằng 0. Đầu ra mặc định 8.192 token khi request không chỉ định. Giới hạn 8 lần gọi gốc, 24 lần gọi model toàn lượt, 6 bàn giao, 4 đoạn tối đa 180 giây và 720 giây hoạt động. Đây là ngưỡng dừng, không phải cam kết độ trễ.
- [CSV từng lượt](dynamic-context-live.csv) nối theo mã run tại worker, không dò nội dung câu hỏi. Chỉ xuất mã rút gọn. Ca 1 mở hội thoại, không tính điểm. Đếm đọc gốc ngoài bàn giao và công cụ con, tách lần xác minh Risk có `expected_fingerprint`. Đọc trùng là cùng tool và đối số JSON chuẩn hóa trong lượt. Các cột byte tính trên lịch sử lượt hiện tại ở lần chiếu cuối, chưa cộng prompt, schema và lượt cũ. Các cột `visible_*` đếm hàng Work thấy ở bản chiếu đó. Giá trị 0 không chứng minh nguồn trống. `retry` đếm bản ghi RETRY có liên kết trong ledger, không đại diện mọi lần sửa đầu ra.
- Chấm đúng khi câu trả lời đủ yêu cầu, nhất quán với nguồn và phân biệt dữ kiện với đề xuất. Chấm một phần khi có thông tin hữu ích nhưng còn thiếu hoặc suy diễn. Chấm thất bại khi dừng hoặc báo cáo sai phạm vi chính. Codex đối chiếu nội dung với dữ liệu demo và journal. Chưa có duyệt độc lập.

## Dữ liệu đối chiếu

Cả 10 việc có người phụ trách. 3 việc đã xong, 2 đang làm và 5 chưa bắt đầu. Cả 7 việc chưa xong đã quá hạn tính ngày 25/12. Mốc triển khai thử tại 5 cửa hàng là 22/12. Không có cơ sở từ các hạn này để xác định ngày hoàn thành thực tế. Một blocker đã giải quyết và một blocker CRITICAL đang mở tại bước kích hoạt sandbox ngân hàng. Trong 11 cạnh, sandbox dẫn trực tiếp đến callback và gián tiếp đến 5 việc khác. Hai trong ba đường đến nghiệm thu đi qua sandbox. Quan hệ phụ thuộc không chứng minh nguyên nhân của mọi chậm trễ.

Mẫu live dùng dữ liệu đánh giá lưu sẵn đã cũ. Không tự sửa điểm hoặc dịch ngày để đổi điều kiện thử. Mẫu 10/10 READY và mốc trước hạn được kiểm tra riêng bằng fixture. Không suy rộng kết quả fixture thành chất lượng câu trả lời live.

## Ca 8 · Báo cáo Ban Giám đốc

| Bản · lần | Run | Byte lịch sử đầu → cuối | Cận còn cho lịch sử | Kết quả và bằng chứng |
|---|---|---:|---:|---|
| v16 · 1 | `bd3b7209` | 24.424 → 24.424 | 33.428 | MODEL_UNAVAILABLE. Có lỗi đối số công cụ và timeout cuối. |
| v16 · 2 | `071de310` | 25.157 → 25.157 | 34.674 | MODEL_UNAVAILABLE. Hai lần gửi cuối thiếu biên nhận, chẩn đoán cuối là timeout. |
| v16 · 3 | `e4c59a7f` | 25.552 → 24.064 | 25.122 | MODEL_INVALID_OUTPUT. Cả hai phản hồi cuối đều chạm trần 8.192 token. |
| v17 · 1 | `7ebdb970` | 26.191 → 26.191 | 33.103 | MODEL_UNAVAILABLE. Một phản hồi chạm 8.192 token, lần gửi cuối timeout. |
| v17 · 2 | `857ca030` | 24.616 → 24.616 | 33.178 | MODEL_INVALID_OUTPUT. Gateway ghi nhận lỗi định dạng gọi tool trong văn bản. |
| v17 · 3 | `e0f76a34` | 24.105 → 22.617 | 23.758 | MODEL_INVALID_OUTPUT. Phản hồi cuối chạm 8.192 token. |

Cận còn lại thay đổi theo prompt, danh mục tool và phần sửa lỗi ở lần gửi cuối. Các lượt này khác mẫu phát lại Work + Risk gốc. Mỗi lượt chỉ có một bàn giao Work, không có thẻ Risk riêng. Không quy việc giữ đủ 11 cạnh cho một mình bảng nén D. [Kiểm thử phát lại](dynamic-context-projection.md) mới là đối chứng cùng lịch sử cho thay đổi đó.

Trong sáu lượt có bốn phản hồi chạm giới hạn đầu ra trên ba lượt. Số token đầu ra của provider không cho biết riêng độ dài phần trả lời người dùng. Hai loại lỗi cuối cùng là timeout và đầu ra không hợp lệ. Đều không đủ điều kiện thử lại theo chính sách tràn đầu vào.

## Ca 5 và 7 · Chấm nội dung

| Ca · lần | v16 | v17 |
|---|---|---|
| 5 · 1 | Một phần. Đủ 10 phân công, 9 đánh giá cũ và nêu đúng việc triển khai chưa kiểm tra. Dùng hai ngày đối chiếu khác nhau. | Một phần. Xác định đúng việc chưa kiểm tra, không bịa điểm hay ngày xong. Nhầm sandbox là đầu chuỗi 7 việc. |
| 5 · 2 | Thất bại. Work trả về 9 đánh giá cũ, lượt tổng hợp dừng vì hết ngân sách. | Thất bại. Không trả lời được, không có hàng điểm trong bản chiếu cuối. Có ảnh hưởng của trần thử nghiệm. |
| 5 · 3 | Một phần. Xác nhận 10 phân công và 9 điểm cũ, nhưng mở rộng kết luận không có điểm hiện hành sang cả 10 việc. | Một phần. Nêu đúng việc triển khai chưa kiểm tra và hạn đã lỡ. Chưa bao phủ 10 đánh giá. |
| 7 · 1 | Một phần. Đúng điểm nghẽn và 1 việc trực tiếp, 5 gián tiếp. Kết luận hết thời gian dự phòng dù chưa đủ dữ liệu lập lịch. | Một phần. Work timeout, nêu rõ dùng lại thông tin lượt trước và đề xuất 3 ngày. Chưa xác minh lại trạng thái. |
| 7 · 2 | Một phần. Đúng hai nhánh và 2/3 đường đi. Khẳng định bộ giả lập đủ chứng minh xử lý callback lặp dù nguồn mới xác nhận kịch bản chạy được trong CI. | Thất bại. Không có câu trả lời. Có ảnh hưởng của trần thử nghiệm. |
| 7 · 3 | Một phần. Đếm đúng số việc phụ thuộc nhưng vừa mô tả hai nhánh, vừa khẳng định không có phần nào chạy song song được. | Thất bại. Hai lần cuối sai schema trả lời. |

Cả bốn câu trả lời ca 5 đều bỏ sót kiểm tra điểm của việc triển khai thử. Đây là thiếu dữ liệu ở bước đọc. Chưa có bằng chứng rằng mở công cụ E để đọc lại dữ liệu đã lưu sẽ bù được phần chưa đọc.

## Tổng theo phiên bản

Chỉ tính 9 lượt chấm mỗi bản, không tính 3 lượt mở hội thoại. Thời gian là tổng số giây từ tạo đến hoàn thành từng lượt, kể cả khi chạy song song. Chi phí và token chỉ tính biên nhận đã có.

| Bản | ANSWERED | Đúng / một phần / thất bại | Bàn giao | Đọc / trùng / kiểm fingerprint | MODEL / HTTP / biên nhận | Token vào / ra | Giây | USD đã biết |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| v16 | 5/9 | 0 / 5 / 4 | 9 | 88 / 0 / 38 | 76 / 76 / 71 | 981.588 / 109.027 | 1.287 | 0,063677804 |
| v17 | 3/9 | 0 / 3 / 6 | 10 | 95 / 0 / 18 | 82 / 78 / 73 | 921.619 / 80.184 | 1.320 | 0,053018144 |

Tính cả 6 lượt mở hội thoại, ledger có 195 thao tác MODEL. Ghi nhận 191 lần gửi HTTP và 180 biên nhận, tất cả biên nhận đều HTTP 200. Tổng đã biết **0,145056910 USD**. Cộng dự phòng cho 11 lần gửi chưa có biên nhận là **0,750056910 USD**, dưới 1,50 USD. Đây không phải hóa đơn cuối cùng. Không kết luận phiên bản nào rẻ hơn.

Ba thao tác MODEL ở v17 lần 2 đã tới bộ kiểm soát HTTP nhưng không gửi. Tổng giữ chỗ và chi phí đã biết trên bản sao đó đạt 0,238238812 USD, không đủ để giữ thêm 0,055 USD. Lượt `d3019192` còn một thao tác MODEL không khớp lần gửi, chưa xác minh nguyên nhân. Không tính bốn thao tác này là lỗi từ provider. Có cảnh báo Redis của bộ giới hạn đăng nhập trong cặp đầu. Đăng nhập vẫn thành công và cả sáu bản sao đều có đủ lượt theo thiết kế.

## Kiểm chứng và hướng tiếp theo

Tổng cộng 214 kiểm thử offline đạt. Chạy từ thư mục ai bằng hai lệnh dưới.

```bash
.venv/bin/python -m pytest -q tests/test_work_t9.py tests/test_context_replay.py
.venv/bin/python -m pytest -q -m 'not live_provider' tests/test_work_live.py src/work_management_ai/agents/orchestrator/tests/test_work_projection.py
```

Đối chiếu digest trước và sau trên từng bản sao và giữa sáu bản sao cho 1 dự án, 10 việc, 11 quan hệ, 2 blocker và 50 bản ghi đánh giá. Không phát hiện thay đổi. Không triển khai lên môi trường đang chạy.

Ưu tiên kiểm tra bước tổng hợp ca 8. Đo riêng thời gian và token dành cho câu trả lời cuối, đối chiếu một bản báo cáo ngắn có đủ nguồn với bản hiện tại, giữ cùng ngân sách và bộ dữ liệu. Với ca 5, kiểm tra cách Work dành lượt cho việc thứ 10 và xác minh fingerprint. Giữ điều kiện 3/3 báo cáo đúng cùng yêu cầu duyệt độc lập trước khi mở rộng.

Xem [đối chứng v17 cùng tuyến và thử viết gọn](v17-regression.md) để đối chiếu kết quả từng bước.
