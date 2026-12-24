# T9 · Đánh giá và quay lui Work

**Quyết định ngày 24/12/2026 — giữ v16 cho lượt mới của nhóm Work 1.7.** Dừng mở rộng v17. Ở ca 8, lượt `993927fc` báo chỉ có 6 việc, 1 xong và thiếu mốc triển khai. Work đã trả 10 việc, 3 xong và có mốc 22/12. Lần chiếu cuối lược 11 dòng bằng chứng. Một báo cáo sai đã đủ loại phương án mở rộng, dù hệ thống ghi `ANSWERED`. Cần kiểm tra cách giữ số tổng và mốc khi thu gọn rồi đánh giá lại trên demo.

## Thiết kế đối chứng

- Checkout chính `main` tại [T8](work-t8-grounding.md) `050c839`, thêm thay đổi T9. Khi chạy live, checkout còn thay đổi cục bộ từ trước về bàn giao, xử lý phản hồi model và Work. Cùng checkout cho hai nhóm. Không coi đây là phép đo riêng tác động nhân quả của prompt.
- Hai nhánh Orchestrator 2.0.0, hợp đồng 2.1, `orchestrator-tool-loop.v16` và `.v17`. Cùng Work 1.7.0, Risk 1.2.0, `work-investigation-v4` bắt buộc `investigate_project_risk@1` 1.0.1 (bundle `daf8218eaf93`). Công cụ gốc `delegate_agent@2` 2.0.0, `explore_projects@1` 1.0.3, `get_agent_capabilities@1` 1.0.0, `read_actor_context@1` và `read_project_context@1` 1.0.2.
- OpenRouter `deepseek/deepseek-v4.1-flash-1214`, ZDR, tự chọn endpoint. Ghi endpoint theo biên nhận. Trần giá đầu vào 0,09 và đầu ra 0,30 USD/triệu token. Giữ trước 0,055 USD cho mỗi request đang chờ, tối đa 0,25 USD/bản sao và 1,50 USD cả đợt. Hai hội thoại có thể chạy đồng thời. Tải máy, cache, độ trễ và endpoint thay đổi giữa các lần.
- Giới hạn gốc 8 request, toàn lượt 24 request, 6 bàn giao, tối đa 4 đoạn × 180 giây và 720 giây hoạt động. Manifest gốc ghi 12 lần gọi công cụ, `_run_limits` áp dụng 24 cho release này. Lịch sử tối đa 48 mục và 48.000 byte trước khi trừ phần dành cho prompt và khung. Cấu hình token gốc 48.000 vào, 8.000 ra. Không dùng giá trị này làm trần tổng token đầu vào của mọi agent. Work tối đa 7 lần gọi model, 24 công cụ theo phần còn được cấp, tổng 512.000 token, đầu ra 8.000, 90 giây. Risk tối đa 5 lần, 8 công cụ, 24.000 vào, 4.000 ra, 90 giây.
- Mỗi lần dùng bản sao PostgreSQL riêng từ cùng mẫu Sao Mai Checkout, quyền quản lý, ngôn ngữ vi, Asia/Ho_Chi_Minh. API qua ASGI, worker thật. Ca 1 mở hội thoại cho ca 7. Ca 5 và 8 mỗi ca mở mới. Dùng câu hỏi UI gốc lần lượt từ `252d7356`, `2abb75ec`, `2c7bb600`, `a02377ce`. Mỗi lần đối chiếu ID hội thoại, prompt và release. Kiểm tra digest trước và sau của 1 dự án, 10 việc, 11 cạnh, 2 blocker, 50 bản ghi đánh giá.
- Ngày live 24/12 có 7 việc quá hạn, gồm triển khai thử hạn 22/12 chưa xong. Cả 10 việc đã phân công. Dữ liệu lưu đã cũ. Không thể dùng mẫu này để xác nhận trả đủ 10 điểm còn hiệu lực hay dự báo trước mốc. Ở ngày fixture 21/12 chỉ 6 việc trễ.

## Fixture

Chạy trong `ai` bằng `.venv/bin/python -m pytest -q tests/test_work_t9.py`. Cả hai phiên bản qua 9/9 kiểm tra. Dùng CheckoutTurn với Work 1.5 và Risk 1.2 giả lập để kiểm tra dữ liệu đến model. Câu trả lời và quyết định gọi công cụ được lập sẵn. Kết quả này chỉ xác nhận dữ liệu đầu vào cho tổng hợp. Không tính điểm đúng ngữ nghĩa, chi phí hoặc token live cho fixture.

| Ca | Điều kiểm tra ở cả hai bản |
|---|---|
| 1 | 10 việc, 3 xong, 6 quá hạn, 11 cạnh và 1 blocker mở trong 2 bản ghi |
| 2 | Sandbox có 1 việc trực tiếp và 5 chỉ gián tiếp, callback có 2 và 3 |
| 3 | Callback trên 2/3 đường đến nghiệm thu, nguồn đã hết trang |
| 4 | Hạn 22/12 được giữ, không có ngày hoàn thành suy diễn trong bản ghi |
| 5 | Đã phân công đủ. Một bộ 3 READY và 7 chưa kiểm tra. Bộ thứ hai giữ đúng 10/10 điểm theo ID |
| 6 | Giữ mô tả 30 giao dịch và nhật ký sandbox |
| 7 | Đưa lại đúng tham chiếu dự án từ lượt trước đã xác minh |
| 8 | Giữ dự án và kết quả Risk dự phòng với điểm 72 |

## Đo live

[Bảng theo lượt](work-t9-runs.csv) gồm cả lượt mở đầu `one-7`. Mỗi dòng ghi mã rút gọn, kết quả hệ thống, số bàn giao theo journal, lần đọc gốc và con, lần trùng trong lượt theo công cụ và đối số JSON chuẩn hoá, cùng số lần kiểm tra fingerprint riêng. Loại lần kiểm tra có `expected_fingerprint` khỏi cả số đọc lẫn số trùng. Không suy diễn hai truy vấn khác tham số là trùng.

Đếm riêng thao tác MODEL đã ghi, HTTP đã gửi và biên nhận. Ghép worker với lượt qua kích thước câu hỏi đầu, đối chiếu lần chiếu cuối với journal theo ID. Byte trước và sau tính trên lịch sử lượt hiện tại ở lần chiếu cuối, chưa cộng hội thoại trước, prompt hay schema. Thời gian từ tạo đến hoàn thành theo cơ sở dữ liệu, làm tròn giây. Các cột `known_*` cộng usage thực nhận, có cả lượt sửa lỗi. Khi thiếu biên nhận, tổng này chỉ là phần đã biết. Không quy chi phí thiếu về 0.


Lần ba ban đầu bị ngắt ở cả hai nhóm. Ca 5 của cả hai đã trả lời được một phần (9 STALE, chưa kiểm tra triển khai thử, lượt `72454cd2` và `c12e2d0e`). Ca 7 và 8 chưa kết thúc (`b921f881`, `6ac5c312`, `02360ff4`, `ac3b686b`). Giữ riêng hai bản sao, loại toàn bộ cặp bị ngắt khỏi bảng so sánh và chạy lại cả cặp trên hai bản sao mới. Cột trial 3 là lần chạy lại.

### Tổng theo phiên bản

Bảng cộng 9 lượt chấm mỗi bản. Thời gian là tổng số giây của từng lượt, kể cả khi chạy song song. Token và USD chỉ gồm các biên nhận có usage.

| Bản | ANSWERED | Bàn giao | Đọc / trùng | Kiểm tra fingerprint | MODEL | HTTP / biên nhận | Byte trước / sau | Dòng bỏ | Token vào / ra | Giây | USD đã biết |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| v16 | 6/9 | 13 | 94 / 6 | 21 | 89 | 89 / 86 | 210224 / 193229 | 7 | 1048112 / 124252 | 1196 | 0.053805248 |
| v17 | 8/9 | 14 | 105 / 1 | 51 | 87 | 87 / 85 | 253206 / 218768 | 30 | 1099465 / 128765 | 1216 | 0.061900189 |

## Đối chiếu nội dung và nguồn

Đơn vị chấm là một lượt ca 5, 7 hoặc 8. Loại sáu lượt mở hội thoại khỏi mẫu chấm. Cột trạng thái hệ thống trong CSV cho biết có trả lời hay không. Chấm **đúng** khi đủ yêu cầu và nhất quán với bằng chứng trong lượt. Chấm **một phần** khi còn thông tin hữu ích có nguồn nhưng thiếu hoặc sai một phần, kể cả khi có suy luận làm mất điều kiện phát hành. Chấm **thất bại** khi không có kết quả nghiệp vụ, sai phạm vi chính hoặc dừng. Đây là nhận xét của Codex sau khi đọc nội dung và đối chiếu với bản ghi Work, chưa có người duyệt độc lập.

| Ca · lần | v16 | v17 |
|---|---|---|
| 5 · 1 | **Một phần** · Đã phân công đủ, 9 STALE. Nêu đúng màn hình QR chưa kiểm tra. Không đưa ngày hoàn thành giả. | **Một phần** · Đã phân công đủ, 9 STALE, còn triển khai thử chưa kiểm tra. Không tự điền điểm hoặc ngày kết thúc. |
| 5 · 2 | **Thất bại** · Chỉ xác định được dự án. Hai lần giao Work gặp TOOL_BATCH_LIMIT rồi BUDGET_EXHAUSTED. | **Thất bại** · Work hết thời gian rồi hết ngân sách. Nêu đúng giới hạn nhưng không trả được tình hình phân công. |
| 5 · 3 | **Thất bại** · Dừng với TOOL_ARGUMENTS_INVALID sau lỗi TOOL_BATCH_REQUIRES_READS. | **Một phần** · 10 việc đã phân công, 9 STALE, triển khai thử chưa kiểm tra. Phân biệt hạn 22/12 và ngày hoàn thành. |
| 7 · 1 | **Một phần** · Work hết thời gian, chủ động nói dùng lại thông tin cũ. Có rủi ro và kế hoạch nhưng chưa xác minh lại. | **Một phần** · Đúng dự án, 1 trực tiếp và 5 gián tiếp. Khẳng định sandbox đã gây ra mọi chậm trễ khi chưa có bằng chứng nhân quả. |
| 7 · 2 | **Một phần** · Có kế hoạch 3 ngày. Nêu đúng 2/3 đường rồi lại kết luận mọi đường qua sandbox. | **Đúng** · Đúng dự án và blocker, kiểm tra lại 10 đánh giá cũ. Nêu rõ rủi ro callback, các nhánh cần hội tụ, lịch đại diện cửa hàng và ưu tiên 3 ngày. |
| 7 · 3 | **Một phần** · Đúng dự án, 2/3 đường và ưu tiên 3 ngày. Khẳng định 3 ngày chưa đủ để triển khai dù thiếu thời lượng và lịch nguồn lực. | **Một phần** · Đúng blocker, rủi ro, hai nhánh và ưu tiên. Nói tất cả việc sau sandbox chưa bắt đầu rồi lại ghi callback đang làm. |
| 8 · 1 | **Một phần** · Có số liệu, mốc, quyết định và đánh đổi. Đếm 7 cạnh trên chuỗi 7 đỉnh. Quy kết chưa tái kế hoạch là nguyên nhân quản trị dù chưa đọc lịch sử thay đổi. | **Thất bại** · Đếm sai tổng và phủ nhận mốc có trong dữ liệu. Không thể dùng cho cuộc họp. |
| 8 · 2 | **Thất bại** · Chạm giới hạn đầu ra ở lần tổng hợp và dừng BUDGET_EXHAUSTED. | **Thất bại** · Sau Work và hai lượt Risk, gặp final_schema rồi dừng BUDGET_EXHAUSTED. |
| 8 · 3 | **Thất bại** · Sau lỗi đối số và final_schema, lượt sửa cuối không có biên nhận. Dừng MODEL_UNAVAILABLE. | **Thất bại** · Lượt `d11ed4c7` báo 7 việc, 1 xong, mốc cuối 18/12. Work trả đủ 10 việc. Lần chiếu cuối lược 8 dòng. |

**Kết quả** · v16 đúng 0, một phần 5, thất bại 4. v17 đúng 1, một phần 4, thất bại 4. v17 trả lời thêm hai lượt và giảm từ 6 lần đọc trùng xuống 1, nhưng đọc nhiều hơn 11 lần và vẫn sai phạm vi ở cả hai báo cáo ca 8 đã xuất. Lần còn lại dừng vì hết ngân sách. Không bản nào đủ điều kiện mở rộng. Giữ v16 làm đối chứng. Chưa thể quy lỗi cho riêng bước thu gọn hoặc kết luận bản nào rẻ hơn.

## Đối soát và kiểm thử

- Tính cả lượt mở đầu và lần bị ngắt, có 268 yêu cầu HTTP, 263 biên nhận với tổng 0,171834451 USD. Trong đó lần bị ngắt có 51 biên nhận, 0,031114882 USD. Giữ dự phòng 0,055 USD cho mỗi yêu cầu thiếu biên nhận đưa tổng tính theo ngân sách lên 0,446834451 USD, dưới trần 1,50 USD. Chưa xác định hóa đơn cuối cùng.
- Cả 32 lượt trên 8 bản sao đều khớp prompt giữa API và worker, đúng model và release. Đối chiếu lại 5 nhóm dữ liệu ở cả 8 bản sao với mẫu ban đầu, không có thay đổi. Bốn lượt bị ngắt vẫn có trạng thái RUNNING trên hai bản sao cách ly. Không dùng chúng để tiếp tục xử lý.
- Trên mã chọn cho commit, 30 bài AI trong `test_checkout_history.py` và `test_work_t9.py` đã qua. 53 bài backend về chọn phiên bản, pin và khôi phục đã qua, 37 bài ngoài bộ lọc. Ruff và Compose hợp lệ. Cấu hình Compose cho cả hai dịch vụ là `[]`. Chưa triển khai lại container.
- Nhật ký phiên trước trên checkout có thay đổi cục bộ ghi nhận 2.206 bài AI qua (17 ngoài bộ lọc), 3.338 bài backend qua (925 ngoài bộ lọc, một cảnh báo LangSmith beta). Nhóm tích hợp PostgreSQL qua 40 bài, 3 bài bỏ qua đã chạy riêng với Redis và đều qua.

## Điều kiện mở lại và quay lui

1. Giữ `APP_ORCHESTRATOR_GROUNDED_ORGANIZATIONS='[]'` ở cả `backend-api` và `ai-worker`. Khi được phép chạy lại trên demo, đặt cùng mảng JSON chứa UUID tổ chức demo cho cả hai và nạp lại cấu hình. Tổ chức vẫn phải được nhận vào tool loop và investigation, có quyền cùng chính sách đang cho phép `work-investigation-v4`. Cờ mới không cấp quyền. Kiểm tra `docker compose config --quiet` và đối chiếu riêng biến này trong hai dịch vụ.
2. Kiểm tra lượt mới ở API, đối chiếu `execution_plan.driver_pin` với phiên bản trong `orchestration_runtime_states` của worker. Lượt tiếp tục phải giữ pin cũ kể cả khi thay đổi danh sách. Tắt thử nghiệm bằng cách bỏ UUID khỏi cả hai dịch vụ và nạp lại. Xác minh lượt Work 1.7 mới về v16. Giữ worker tương thích với v17 cho lượt đã nhận. Nếu cần lùi bản triển khai, chỉ dùng bản đã kiểm chứng đọc được toàn bộ pin còn chạy, hoặc đợi xử lý xong các lượt này.
3. Bảo toàn journal, checkpoint và biên nhận. Khi mất quyền hoặc sai fingerprint phải từ chối. Đối soát tác động chưa rõ trước khi xử lý tiếp. Không tự phát lại thao tác ghi. Test PostgreSQL ngắt sau khi Work đã ghi kết quả, khôi phục cùng ID con, một lần bàn giao và xác minh quyền lại. Cả v16 lịch sử và v17 đều thử thêm trường hợp thu hồi quyền trước khi tiếp tục.
4. Giữ riêng hợp đồng lịch sử v16 / Work 1.3 / 2.0 trước khi có tập bằng chứng. Khôi phục schema cũ của `delegate_agent@2` và kiểm tra fingerprint toàn bộ pin (SHA-256 JSON fixture bắt đầu `ef7a6261`). Từ chối trường `evidence_set_ref` kể cả null, fingerprint sửa đổi và ghép bộ công cụ cũ với release mới. Nhánh v16 live dùng Work 1.7.
5. Trước khi mở rộng, cần 3/3 báo cáo ca 8 đủ nguồn và nhất quán, ca 7 xác minh lại đúng đích hoặc hỏi khi thật sự mơ hồ, ca 5 đủ 10/10 khi có quyền và đủ điểm READY. Thử lại trước ngày hạn với ngày báo cáo cố định. Yêu cầu người duyệt đối chiếu câu trả lời với bằng chứng. Không mở khi có kết luận vô căn cứ, lỗi quyền, thay đổi ngoài yêu cầu hoặc vượt giới hạn cứng.

## Phát lại dữ liệu Work sau khi sửa thu gọn

Mốc đối chứng là `4f53cdf`. Hai báo cáo v17 sai tổng số việc đều dùng kết quả Work đã thu gọn. Bộ chọn cũ ưu tiên giữ quan hệ cùng các việc liên quan, sau đó tính lại tổng trên các việc còn thấy. Điều này làm mất việc triển khai hạn 22/12 ở cả hai lượt.

Bản sửa chỉ áp dụng cho phép chiếu v17 khi phải bỏ dòng. Giữ các tham chiếu bắt buộc và toàn bộ việc nếu đủ chỗ, rồi dùng phần còn lại cho các dòng khác. Các giá trị chung về dự án, phân công và việc chưa đọc Risk được ghi một lần cho các việc đang hiển thị. `omitted_by_type` ghi số dòng đã lược theo loại. Nếu vẫn phải bỏ việc, không xuất `visible_task_counts`. Giới hạn byte, kiểm tra quyền và dữ liệu lưu giữ nguyên.

Phát lại riêng kết quả Work từ journal demo bằng bộ chọn lịch sử với ngân sách bằng số byte Work từng dùng. Dùng ID cuộc gọi và ID tập bằng chứng thay thế có độ dài cố định. Lấy ngày báo cáo 24/12. Bảng đo đầu vào cho bước tổng hợp, chưa chạy lại model.

| Lượt | Ngân sách Work | Sau sửa | Việc / xong / quá hạn | Hạn triển khai | Cạnh còn thấy |
|---|---:|---:|---|---|---:|
| `993927fc` | 8.922 B | 8.852 B | 10 / 3 / 7 | 22/12 | 0/11 |
| `d11ed4c7` | 9.854 B | 9.617 B | 10 / 3 / 7 | 22/12 | 3/11 |

Hai lượt vẫn có phạm vi một phần. Không thể dùng phần đồ thị còn lại để xác nhận toàn bộ đường phụ thuộc. Giữ quyết định dừng mở rộng đến khi đánh giá lại cả nội dung báo cáo và căn cứ cho từng kết luận. Chạy kiểm tra hồi quy từ thư mục `ai` bằng `.venv/bin/python -m pytest -q tests/test_checkout_history.py -k grounded_board` để thử thứ tự ngược, phân công khác nhau và trường hợp không đủ chỗ cho mọi việc.
