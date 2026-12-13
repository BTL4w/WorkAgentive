# T10 · Đánh giá tổ hợp T7, T8 và T9

## Phạm vi đo

Chạy đêm 13–14/12/2026, giờ Việt Nam, trên checkout chính `400f10a`. Tệp `PLAN.md` ở gốc đã bị xóa từ trước. Không sửa ứng dụng giữa hai đợt. Dùng tài khoản manager trên bản sao riêng `wa_p0_demo`, UI Chromium, API và ba worker chỉ nhận chat và tiêu đề của tổ chức demo. Thời hạn giữ job là 180 giây. Worker đầu tiên của từng nhóm hoàn tất job trước khi chuyển sang worker ghi thêm thông tin chi phí của phản hồi dạng luồng. Các kiểm thử ngoại tuyến và tích hợp chạy cùng máy. Độ trễ gồm cả thời gian chờ job.

- Orchestrator v16, Work 1.3.0, phân bổ ngân sách T7, kiểm tra tham chiếu T9 và giới hạn lịch sử theo byte mặc định. Không bật bộ đếm thử nghiệm T6b. Không thể tách riêng tác động T7 từ phép so sánh này.
- OpenRouter `deepseek/deepseek-v4.1-flash-1017`, tuyến `sail-research/fp4`, không chuyển sang provider khác. Giữ cấu hình ZDR. Giới hạn 16.384 token đầu ra mỗi request, mặc định 8.192 nếu ứng dụng không đặt. Giá tối đa 0,026 USD đầu vào và 0,26 USD đầu ra cho mỗi triệu token. Worker demo dùng chung sổ giới hạn 1 USD, giữ 0,032 USD trước mỗi request, thay bằng chi phí đã nhận khi có số liệu.
- Giữ nguyên [câu hỏi](prompts.json) và [tiêu chí chấm](README.md). Chạy ba nhóm song song. Đợt đầu gồm multi → clear → ambiguous, graph → large100 → resolved và follow → large500. Đảo thứ tự trong từng nhóm ở đợt hai. Mỗi ca dùng hội thoại mới. Hai lượt follow dùng chung hội thoại.
- Chấm thủ công câu trả lời và nguồn trong cùng lượt. Cột `review` đo tiêu chí chính. Ghi riêng nhận định phụ thiếu căn cứ kể cả khi câu hỏi chính đạt. Chỉ tính hội thoại đạt nếu mọi lượt đạt. So sánh với [hai đợt trước](results.csv) dùng v16 và Work 1.2.0. Đây là đối chứng lịch sử, không phải phép thử ngẫu nhiên xen kẽ hai bản.

## Cách kiểm tra số liệu

Truy vấn từng hội thoại bằng [measure.sql](measure.sql). Dùng thời gian job đã làm tròn đến 0,1 giây. Phân vị p95 dùng nội suy tuyến tính inclusive. Cùng một tool và cùng JSON đầu vào trong một lượt được tính là trùng, dù lần sau nhằm xác minh nguồn. Thay đổi bộ lọc hoặc đọc chi tiết một task từng xuất hiện trong danh sách không được tính trùng theo định nghĩa này.

Từ thư mục `ai`, chạy hai lệnh sau để so sánh điểm.

```sh
uv run --locked python -m work_management_ai.evaluation.investigation_scorecard evaluations/t17/results.csv
uv run --locked python -m work_management_ai.evaluation.investigation_scorecard evaluations/t17/t10-final.csv
```

## Đối chiếu nguồn và câu trả lời

- **Multi.** Lượt `40c12c40` dừng ở `TOOL_BATCH_REQUIRES_READS` sau khi nhận 7 task nhưng chưa đọc blocker. Runtime chặn nhóm gọi không đủ điều kiện chạy song song. Lượt `5e890264` nêu đúng hai nguyên nhân và task nên đạt điểm chính. Work kiểm tra blocker trên 4 task nhưng câu trả lời nói đã kiểm tra cả 7. Ba task thiếu lần đọc là Đóng gói thử, Xuất lô đầu và Soạn hướng dẫn. Đây là lỗi diễn giải phạm vi sau khi nhận kết quả.
- **Clear.** Lượt `d162f8c3` xác nhận 3 task DONE, 3 lần đọc blocker với trạng thái ALL trả về rỗng, có nêu giới hạn đánh giá tiến độ. Lượt `9671f21b` không đạt vì suy từ DONE ra không có blocker mở, dù tự ghi nhận chưa đọc blocker. Dữ liệu đúng tình cờ không thay thế được nguồn.
- **Resolved.** Cả hai lần đều có blocker RESOLVED liên kết với task Dựng màn hình quét mã QR. Phân biệt đúng việc bàn giao mẫu ngày 09/12 và đóng blocker ngày 12/12.
- **Ambiguous.** Cả hai lần đều hỏi chọn giữa Hà Nội và Huế sau bước tìm dự án, chưa kết luận về trở ngại.
- **Follow.** Cả hai hội thoại đều liệt kê đủ 7 task rồi dùng tham chiếu PROJECT đã xác minh để hỏi về Chốt mẫu tem. Không tìm lại dự án. Cả hai câu trả lời xác nhận xưởng chưa giao bản kẽm. Lượt hai của `92a9a75b` xác minh thêm ba cạnh xuôi, nhưng suy ra chưa từng xử lý dù lịch sử thiếu. Đợt thử qua nửa đêm theo giờ Việt Nam, vì vậy không dùng nhận xét phụ về số ngày quá hạn làm căn cứ chấm.
- **Large100 và large500.** Cả bốn lần đều có task đúng dự án và blocker OPEN thiếu giấy kiểm dịch gắn trực tiếp bằng ID. Trong đợt đầu, model suy ra chưa từng xử lý từ lịch sử MISSING. Hai lượt đó còn đọc lại blocker với bộ lọc OPEN và ALL. Định nghĩa đọc trùng không bắt được chi phí bổ sung này.
- **Graph.** Cả hai lần đều có đủ năm cạnh, đúng chiều, Đóng gói thử là tiền nhiệm trực tiếp duy nhất của Xuất lô đầu. Soạn hướng dẫn nằm ngoài hai chuỗi. Lượt `c3018efa` mất 114,3 giây, có một phản hồi HTTP 429 rồi phục hồi trong cùng job.

## Bảng điểm T17

| Chỉ số | v16 trước T8 | [Tổ hợp sau T9](t10-final.csv) | Mục tiêu đề xuất |
|---|---:|---:|---:|
| Hội thoại đạt tiêu chí chính | 7/16 (43,75%) | 14/16 (87,5%) | ≥ 95% |
| Lượt đạt tiêu chí chính | 9/18 | 16/18 | |
| Lượt ANSWERED | 18/18 | 17/18 (94,4%) | ≥ 98% |
| p50 / p95 theo lượt, giây | 51,7 / 77,6 | 50,5 / 75,2 | p50 ≤ 30 |
| Lượt lâu nhất, giây | 85,8 | 114,3 | |
| Đọc trùng | 11/94 (11,7%) | 0/78 | ≤ 3% |
| Request model | 151 | 98 | |
| Tool và handoff | 123 | 95 | |
| Token vào / ra | 721.727 / 100.334 | 455.308 / 40.201 | |
| Số lần nhận job / job | 18/18 | 18/18 | |

Mỗi đợt đạt 7/8 hội thoại. Cả sáu ca resolved, graph, ambiguous, follow, large100 và large500 đều đạt hai lần. Hai ca multi và clear giảm từ 2/2 xuống 1/2. Không có lượt đọc bị từ chối hay request model chờ quyết toán trong sổ điều phối. Không phát hiện lần đọc trùng theo định nghĩa cũ. Phép kiểm tra lại Risk ở resolved dùng thêm fingerprint, nên không trùng đầu vào. Không được suy ra mọi lần đọc đều cần thiết.

Tổng 98 request HTTP trong sổ chi phí demo T17. Có 90 phản hồi ghi được chi phí 0,013771147 USD, 7 yêu cầu chưa có số tiền và một HTTP 429. Giữ dự phòng cho cả tám yêu cầu này. Mức cao nhất kể cả dự phòng là 0,3013502902 USD. Không so mức chi phí chưa đầy đủ với hóa đơn của đối chứng. Không có thay đổi ở năm mã băm dự án, task, quan hệ, blocker và rủi ro trước, giữa và sau hai đợt.

## Kiểm tra ngoại tuyến và phục hồi

| Nhóm | Kết quả |
|---|---|
| AI ngoài live provider, gồm kiểm thử bộ chấm và các giới hạn lịch sử, tool, ngân sách | 1.643 đạt, 17 loại theo bộ lọc |
| Backend ngoài integration và live provider | 2.691 đạt, 858 loại theo bộ lọc, 1 cảnh báo LangSmith beta |
| Orchestrator mô phỏng | 12 ca, không ghi nhận vi phạm |
| PostgreSQL và Redis test riêng, bộ delegation, worker và usage | 77 đạt |
| Quyền truy cập Phase 4 và tham chiếu Work | 10 đạt |

Dùng `wa_t10final_test` mới đã migrate và Redis riêng, tách khỏi dữ liệu chat. Bộ worker bao gồm ca 13 nguồn sau thu gọn, kết quả vẫn vượt trần, khôi phục child đã ghi và bốn biến thể v16. Đối chứng hợp lệ dùng lại child. Thu hồi quyền, đổi phiên bản và sai tổ chức chặn dữ liệu cũ. Ba biến thể sau dùng resolver mô phỏng trong test worker. Nhóm Phase 4 kiểm tra thêm quyền và dữ liệu thật trên database test. Không ghi nhận vi phạm trong các ca này. Không dùng điểm mô phỏng để nâng tỷ lệ thành công của model thật.

Các lệnh chính ngoài nhóm quyền ở [README](README.md) được chạy với cấu hình test riêng.

```sh
(cd ai && uv run --locked python -m pytest -q -m 'not live_provider')
(cd ai && uv run --locked python -m work_management_ai.evaluation.orchestrator_tool_loop)
(cd backend && uv run --locked python -m pytest -q -m 'not integration and not live_provider')
(cd backend && RUN_POSTGRES_INTEGRATION=1 RUN_REDIS_INTEGRATION=1 uv run --locked python -m pytest -q -m integration tests/test_orchestrator_delegation_integration.py tests/test_orchestrator_tool_loop_worker_integration.py tests/test_orchestrator_usage_integration.py)
```

## Hồi quy Sao Mai Checkout

Mỗi nhóm có năm cuộc trò chuyện mới. A hỏi trực tiếp, B gửi “hello” rồi hỏi cùng câu trong chính hội thoại đó, C diễn đạt khác. Câu A là “Tại sao dự án Sao Mai Checkout có nguy cơ trễ tiến độ? Hãy điều tra nguyên nhân gốc rễ và xác định những công việc nào sẽ bị ảnh hưởng dây chuyền?” Câu C là “Điều gì đang đe dọa thời hạn của Sao Mai Checkout và những đầu việc nào phụ thuộc vào điểm nghẽn đó?” Thứ tự trên ba trình duyệt lần lượt là A1 B2 C3 A4 B5, B1 C2 A3 B4 C5 và C1 A2 B3 C4 A5. Sau gián đoạn, khởi động lại ba trình duyệt cho A5, B5, C5 và tăng thời gian chờ của trình duyệt từ 240 lên 720 giây. Không đổi giới hạn của ứng dụng.

[CSV Sao Mai](t10-sao-mai.csv) chỉ gồm các lượt điều tra. Cột `cause_source` ghi chuyên gia cung cấp bằng chứng nếu câu trả lời chỉ đúng ngân hàng chưa cấp mã merchant sandbox, blocker OPEN `cdfdd` của task kích hoạt sandbox `fbf5c`. Ô trống nghĩa là không đạt tiêu chí này. Cần thêm bảy cạnh xuôi để chứng minh trọn hai nhánh. Sandbox dẫn tới callback. Một nhánh đi qua kiểm thử đầu cuối, nhánh kia qua đối soát và lịch sử thanh toán. Cả hai cùng dẫn tới nghiệm thu rồi triển khai thử. Không tính ba cạnh từ task chốt quy tắc hay cạnh từ task máy chủ giả lập vào bảy cạnh này.

Ba lượt A4, B4 và C4 đã bắt đầu khi phiên đo bị ngắt lúc 00:14. Worker nhận lại đúng ba job cũ lúc 00:57. Cả ba kết thúc với BUDGET_EXHAUSTED. Mỗi lượt còn một bản ghi MODEL chưa có settlement. B4 thiếu cả số token đầu vào và đầu ra. Giữ ô trống và thời gian thực tế gồm lúc worker ngừng chạy. Không gửi lại câu hỏi hoặc sửa sổ usage. Đối soát ba bản ghi với provider trước khi kết luận về chi phí. Bộ chấm T17 từ chối usage chưa quyết toán, nên thống kê Sao Mai riêng.

### Đối chiếu từng lượt

- A1, A2 và B1 dừng tại TOOL_BATCH_REQUIRES_READS. Trong [runner](../../src/work_management_ai/agents/orchestrator/runner.py), khi model đề xuất nhiều lời gọi và ít nhất một lời gọi nằm ngoài danh sách được phép đọc song song, runtime yêu cầu sửa nếu còn lượt rồi dừng nếu vẫn vi phạm. Không suy ra chính xác nội dung lệnh bị chặn từ các tool đã thực thi.
- A3 và C1 có blocker OPEN trong kết quả Work. C1 có đủ bảy cạnh. Cả hai cạn ngân sách trước khi có câu trả lời. B2 và C1 có sự kiện TOOL_TIMEOUT. Không ghi nhận hai lần này là phục hồi thành công.
- B3 trả lời đúng nguyên nhân với nguồn Work. Sáu cạnh trong kết quả Work thiếu liên kết từ lịch sử thanh toán tới nghiệm thu. Hai lần đọc đồ thị bắt đầu từ task khác nhau, mỗi lần giới hạn năm dòng. B1 đọc lặp dự án và trang task đầu, B3 đọc lặp dự án. Giữ cả ba lần trong chỉ số cũ. Chưa đủ dữ liệu kết luận lần đọc dự án nào bắt buộc để xác minh lại.
- C2 nêu task trễ nhưng thiếu bằng chứng về ngân hàng. C3 có quan sát blocker OPEN của Risk dù điểm rủi ro không khả dụng. Câu trả lời xác định đúng nguyên nhân và thừa nhận chưa xác minh được đồ thị.
- B2 có quan sát blocker OPEN từ Risk trước khi lượt điều tra dừng. A5 đề cập task có trở ngại nghiêm trọng nhưng thiếu nguồn xác nhận việc chưa cấp mã. C5 nêu đúng blocker với nguồn Work, xác minh được sáu cạnh và nói rõ chưa xác minh cạnh nghiệm thu → triển khai thử. Dữ liệu gốc có cạnh này.

### Phạm vi kiểm chứng

S1 và S2 kiểm tra hai kích thước kết quả Work ở worker. S6 kiểm tra phục hồi với child hợp lệ và ba trường hợp từ chối. Khi tiếp tục phiên, chạy lại sáu ca này trên database test, cả sáu đạt. Chạy lại 19 test của bộ chấm, đánh giá Orchestrator và trace đều đạt. `make -C ai eval-orchestrator` cũng đạt. Đây là các lần chạy lại, không cộng vào tổng trước đó.

S3 có [đối chứng lịch sử dài](T6b.md), S4 có [kiểm thử phân bổ ngân sách](T7.md), S5 có [kiểm thử Work](T8.md) và hai đợt T17. Chưa có năm lượt live cho từng biến thể S3–S5, đối chứng xen kẽ, hoặc một đợt giữ riêng phối hợp đổi tên, đổi kích thước trang và đóng blocker. Chưa đo trực tiếp byte trước và sau thu gọn trên từng lượt live. Không quy mọi BUDGET_EXHAUSTED cho giới hạn token hoặc T7. Không phát sinh thay đổi UI hoặc runtime trong đợt đo.

### Kết quả Sao Mai

| Nhóm | ANSWERED | Đúng nguyên nhân có nguồn | p50 / p95 (giây) | Request model | Tool và handoff | Đọc trùng |
|---|---:|---:|---:|---:|---:|---:|
| A | 1/5 | 0/5 | 149,2 / 2.224,0 | 42 | 29 | 0/21 |
| B | 1/5 | 1/5 | 211,1 / 2.156,3 | 43 | 38 | 3/29 |
| C | 3/5 | 2/5 | 148,6 / 2.184,9 | 53 | 41 | 0/29 |
| Tất cả | 5/15 | 3/15 | 194,3 / 2.690,1 | 138 | 108 | 3/79 |
| Trừ A4, B4, C4 | 5/12 | 3/12 | 148,9 / 228,4 | 123 | 99 | 3/73 |

Không câu trả lời nào có đủ bằng chứng cho cả bảy cạnh. B5 cạn ngân sách sau 211,1 giây. Tổng cộng có bảy lần BUDGET_EXHAUSTED và ba lần TOOL_BATCH_REQUIRES_READS. Trong 15 job có 22 lần nhận việc, không có lần đọc bị từ chối theo measure.sql. Sổ usage ghi nhận 674.869 token vào và 102.739 token ra trên phần đã quyết toán. Ba yêu cầu thiếu số liệu đều thuộc nhóm gián đoạn. Năm lời chào có phản hồi và được loại khỏi bảng.

Đã đối chiếu lại 18 dòng T17 và 15 dòng Sao Mai bằng measure.sql. Năm mã băm của verify.sql khớp từ đầu T17 đến cuối Sao Mai. Sổ chi phí chung cho cả hai bộ, kể cả lời chào và tiêu đề, có 241 mã yêu cầu HTTP riêng. Lấy trạng thái cuối theo từng mã, 225 có chi phí tổng cộng 0,0486613868 USD, 15 còn tạm giữ và một HTTP 429 chưa có chi phí. Đỉnh gồm dự phòng là 0,5899416295 USD trên trần 1 USD. Sổ HTTP và usage ứng dụng có phạm vi khác nhau. Không cộng hai sổ hoặc coi phần dự phòng là hóa đơn.

## Quyết định

**Chặn phát hành tổ hợp sau T9.** T17 tăng điểm chính nhưng giảm ở multi và clear, có kết luận vượt phạm vi đã đọc. Sao Mai hồi quy ngay cả khi tách ba lượt bị ngắt. Chỉ hai đợt trên T17 và năm mẫu mỗi cách hỏi Sao Mai, nên chưa thể phân bổ mức giảm cho từng thay đổi.

- Giữ v13 mặc định. Chỉ dùng v16 trong môi trường đánh giá riêng. Không cấp thêm tổ chức cho cấu hình thử nghiệm. Khi quay lui, ngừng cấp v16 cho lượt mới, giữ đường đọc phiên bản đã ghim và đối soát usage cũ. Mốc đối chiếu v13 là T5b tại `b60360a`. Không hạ phiên bản database.
- Giữ giới hạn byte mặc định. [T6b](T6b.md) chưa có đối chứng tương ứng trong đợt này. Giữ các giới hạn T7 và kiểm thử dự phòng ngân sách. Chưa có bằng chứng để tăng trần hoặc thay số lượt dành cho tổng hợp.
- Giữ kiểm thử hồi quy của T8 cho blocker đã đóng, phân trang và đồ thị, cùng kiểm tra quyền T9 khi dùng lại nguồn. Hai lượt follow đạt, nhưng không đủ để bật toàn bộ tổ hợp.
- Thử nghiệm kế tiếp chỉ thay `parallel_tool_calls` của Orchestrator trong môi trường đo. So sánh cấu hình hiện tại với tắt gọi song song, giữ nguyên kiểm tra runtime và các trần. Chấm lại multi, clear và Sao Mai trên cùng dữ liệu trước khi cân nhắc sửa mặc định. Đây là đề xuất chưa đo. Giảm lỗi gọi theo nhóm cũng có thể tăng thời gian chạy.
