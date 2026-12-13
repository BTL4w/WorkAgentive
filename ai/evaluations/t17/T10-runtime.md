# T10 · Phân tích thời gian thực thi trên demo ngày 13/12/2026

Xem [kết quả sau khi tối ưu Risk và nhật ký session](T10-optimized.md).

**Giữ T6b trên demo và ưu tiên tối ưu truy vấn Risk.** Trong 8 lượt bật T6b, thời gian đếm token trung vị là 111 ms, cao nhất 201 ms. Ở ba lượt hỏi tiếp qua Risk, khoảng chờ giữa hai lần gọi model cuối kéo dài 9,30–12,22 giây. Hai trong ba lượt này dùng đối chứng. Cùng câu hỏi đi qua Work mất 3,82 giây ở đoạn tương ứng.

## Bốn đợt chạy lại trên UI

Mỗi cột là trung vị của 8 lượt, tính bằng giây. Các bước có thể lồng nhau. Tổng các trung vị không bằng trung vị tổng thời gian.

| Chỉ số | Đối chứng | T6b |
|---|---:|---:|
| Toàn bộ job | 52,21 | 53,40 |
| Chờ worker bắt đầu claim | 0,53 | 0,33 |
| Request trước vòng điều phối | 0,93 | 0,99 |
| HTTP trong vòng điều phối | 28,55 | 31,74 |
| Trong đó chờ header | 15,53 | 17,93 |
| Phần worker ngoài HTTP model | 20,00 | 17,77 |
| Trong đó thời gian SQL ngoài HTTP model | 15,16 | 12,76 |
| Chuẩn bị bước model | 2,22 | 2,70 |
| Chiếu lịch sử | 1,29 | 1,47 |
| Đếm token theo chính sách T6b | 0 | 0,11 |
| Kiểm tra quyền và tham chiếu qua assert_refs | 1,29 | 1,38 |
| Ghi checkpoint | 1,59 | 1,38 |
| Xử lý delegation ngoài HTTP model | 5,32 | 4,54 |

Cả 16 job hoàn tất ở lần nhận việc đầu tiên. Mã băm T17 khớp sau mỗi đợt. Tất cả 25 lần gọi root ở hai đợt T6b đều nằm trong biên sai số. Tính theo tổng thời gian, các khoảng SQL chiếm 73% phần worker ngoài model ở đối chứng và 70% ở T6b. Một lượt multi đối chứng chờ worker 8,06 giây, các lượt khác dưới một giây. Chênh lệch giữa đồng hồ job và phép đo worker khoảng 0,81–2,47 giây mỗi lượt, nên thận trọng với mức chênh trung vị 1,19 giây.

Trong vòng điều phối, đối chứng có 51 lần gọi, T6b có 58 lần tính cả hai lỗi HTTP 429 ở pilot2. Multi và graph chờ lần lượt 13,96 và 11,75 giây tới khi nhận 429 rồi thử lại thành công. Hai lần này chiếm 25,71 trong 56,96 giây tăng thêm của tổng thời gian HTTP. Thông lượng quan sát là 175 và 141 token đầu ra/giây. Đợt T10 ban đầu không có 429. Số lần gọi, lựa chọn specialist và tốc độ provider đều thay đổi, nên chưa thể gán chênh lệch cho T6b.

Log ghi 123 khoản đã thanh toán với tổng 0,0252937321 USD cho bốn đợt, gồm 16 request tiền xử lý. Hai phản hồi 429 không trả usage. Giữ nguyên 0,064 USD đã giữ chỗ trong sổ ngân sách demo. Tổng lũy kế kể cả giữ chỗ là 0,5765352751 USD trên trần 1 USD.

## Vì sao lượt hỏi tiếp ban đầu mất 81,6 giây?

Đối chiếu timestamp Docker, bảng orchestration_usage và sự kiện trong PostgreSQL của [đợt T10 ban đầu](T10.md). Cả 116 lần gọi model trong vòng điều phối khớp duy nhất theo thời gian và token vào/ra. Lượt hỏi tiếp đối chứng dùng Work, còn T6b dùng Risk. Vì vậy đây cũng là so sánh hai đường thực thi khác nhau.

| Khoảng đo trong lượt hỏi tiếp | Đối chứng (giây) | T6b (giây) |
|---|---:|---:|
| Root trước lần tổng hợp | 6,37 | 10,08 |
| Model chuyên trách | 21,00 | 10,89 |
| Root tổng hợp cuối | 4,47 | 24,58 |
| Phần còn lại của job | 14,55 | 36,06 |
| Tổng | 46,39 | 81,61 |

Lần tổng hợp cuối chờ 23,57 giây tới khi HTTP transport nhận header, sau đó khoảng 1,01 giây tới khi ghi usage. Header có thể đến sau khi provider đã sinh nội dung. Thời gian này gồm cả mạng và xử lý phía provider. Log không tách được hàng đợi ở provider hay tốc độ giải mã thực.

Khoảng 14,62 giây từ lần gọi model cuối của Risk tới lần tổng hợp thuộc phần còn lại của job. Bảng dưới dùng giờ UTC ngày 13/12/2026. Các mốc là sự kiện, chưa đủ để gán toàn bộ khoảng cách cho một hàm.

| Mốc | Sự kiện |
|---|---|
| 09:40:06.072 | Nhận usage cuối của Risk |
| 09:40:08.165 | Hoàn tất lần đọc risk.read tiếp theo |
| 09:40:08.378 | Kết thúc agent Risk |
| 09:40:12.007 | Ghi sự kiện tool.completed |
| 09:40:13.139 | Ghi payload checkpoint |
| 09:40:20.543 | Ghi nhận bước MODEL tiếp theo |
| 09:40:20.695 | Bắt đầu request tổng hợp |

## Cách đo lại

Dùng demo, model và dữ liệu như T10. Chạy ba phiên trình duyệt đồng thời cho multi, graph và follow (hai lượt) trên ba worker. Thứ tự bốn đợt là control1, pilot1, pilot2, control2. Mỗi đợt dùng hội thoại mới. Chọn các ca có chênh lệch lớn nhất ban đầu để chẩn đoán, nên không ngoại suy ra toàn bộ T17. Không dùng trạng thái hoàn tất để chấm chất lượng câu trả lời.

[CSV theo lượt](t10-runtime.csv) dùng giây, các cột có đuôi `_n` là số lần. Đo tạm bằng perf_counter trong process demo, giữ phạm vi job qua ContextVar. Chỉ lưu thời lượng và số đếm, không lưu câu hỏi, câu trả lời, câu SQL hay tham số. Các chỉ số lồng nhau được tính bằng hợp khoảng thời gian trong từng nhóm. Không cộng các nhóm lồng nhau.

- `seconds` là thời gian job theo PostgreSQL. `queue` ước tính từ lúc tạo đến khi bắt đầu claim. `worker` đo từ khi bắt đầu claim đến khi run_once trả về. `clock_delta` là phần chênh giữa seconds và queue + worker, giữ riêng do dùng hai đồng hồ và mốc kết thúc khác nhau.
- `provider` đo từ HTTP transport tới usage trong generate_step. `headers` đo tới header. `final_call` là lần gọi cuối. `handoff_gap` là khoảng giữa hai request cuối. `preflight` đo request trước vòng điều phối. `local` là worker trừ hợp các khoảng gọi provider kể cả preflight, bao gồm cả chờ I/O.
- `tokenize` đo toàn bộ count_input của chính sách, gồm dựng payload SDK, render template và encode. Phép đo chéo sau khi gateway trả về chạy cho cả hai cấu hình và không tính vào tokenize.
- `prepare_step` bao gồm chiếu lịch sử (`project`) và kiểm tra dữ liệu liên quan. `assert_refs` bao gồm xác minh quyền và nguồn. `execute` đo BackendDelegationTool.execute, `delegate_local` loại thời gian provider bên trong. `read`, `append` và `checkpoint` đo các phương thức của PostgreSQLToolLoopRecorder.
- `sql` lấy từ before_cursor_execute đến after_cursor_execute của SQLAlchemy, gồm thời gian chờ driver và lập lịch. `sql_local` loại phần giao với request provider. Đếm mọi câu lệnh hoàn tất, kể cả thiết lập phạm vi giao dịch. Các cột `*_sql_n` đếm câu lệnh trong cửa sổ tương ứng và có thể trùng nhau.
- `throttled` là thời gian đến header của request 429, đã tính trong provider. `gap_*` là phần giao của mỗi nhóm với handoff_gap. Tỷ lệ output_tokens / provider là thông lượng quan sát toàn lượt, bao gồm chờ phản hồi và thử lại.

### Hiệu chỉnh cách hạch toán

Ở đợt T10 đầu, có 134 lần thanh toán OpenRouter, trong đó 116 thuộc vòng điều phối và 18 lần còn lại đều trả 6 token trước khi tạo runner. Các lượt hỏi tiếp cũng có request này. Lần đo mới ghi nhận một request như vậy ngay trong mỗi job chat, trước generate_step. Theo [worker](../../../backend/app/worker.py#L747), candidate_context gọi [resolve_assignment](../../../backend/app/modules/assistant/adapters/assignment_tools.py#L595) cho manager để kiểm tra yêu cầu giao việc. Job tiêu đề chạy riêng. Đã sửa nhãn chi phí T10, tổng USD giữ nguyên. Không nên gộp bước tiền xử lý vào thời gian SQL hoặc suy ra số lần gọi tiêu đề từ chênh lệch này.

### Tại sao kiểm tra nguồn Risk tốn thời gian?

[CandidateAccess.assert_refs](../../../backend/app/modules/assistant/adapters/candidate_access.py#L69) xác minh quyền và từng tham chiếu. Với RISK_CONTEXT, [worker](../../../backend/app/worker.py#L725) yêu cầu RiskReadService đọc lại và so fingerprint. Khi người dùng là manager, [RiskRepository](../../../backend/app/modules/risk/adapters/repository.py#L85) dựng lại các đầu vào. Trong [load_remaining_work](../../../backend/app/modules/risk/adapters/repository.py#L350), mỗi task thỏa điều kiện của người được giao phát sinh một lần đọc effective_observation. Số truy vấn phụ thuộc vào tải công việc của người đó trên nhiều dự án, ngay cả khi câu hỏi chỉ liên quan đến một task.

[Hàm current](../../../backend/app/modules/risk/adapters/repository.py#L675) đã gọi inputs trước khi read_context_source gọi lại inputs. Với task Chốt mẫu tem, hai lượt quét 611 task cộng hai lần đọc task chính tạo ra 1.224 lần gọi effective_observation trong một lần đọc Risk. Khi đọc lại nguồn nhiều lần, chi phí này lặp lại. Ba job qua Risk có 10.462–12.794 câu lệnh SQL mỗi job. Riêng khoảng giữa hai request cuối của pilot1 follow lượt 2 mất 12,22 giây, trong đó assert_refs chiếm 6,47 giây và đếm token chiếm 0,049 giây.

## Kiểm chứng phương án đọc theo lô

Chạy riêng trong tiến trình Python trên demo sau khi hoàn tất UI. Đọc RiskReadService.read với cùng manager và task Chốt mẫu tem. Trong bản thử, chỉ thay vòng gọi effective_observation theo task trong load_remaining_work bằng một SELECT nối task_actual_projections với bảng observation theo tổ chức và ID observation, lọc theo tổ chức và tập task đã chọn. Tra kết quả theo ID trong thứ tự task ban đầu, giữ điều kiện kiểm tra chủ sở hữu. Vẫn dựng inputs hai lần. Đảo thứ tự sau mỗi cặp và truyền fingerprint lần đọc đầu làm điều kiện cho các lần tiếp theo.

| Cặp | Hiện tại (ms) | Đọc theo lô (ms) |
|---|---:|---:|
| 1 | 1.228,3 | 73,1 |
| 2 | 1.217,1 | 72,9 |
| 3 | 1.231,4 | 69,7 |
| 4 | 1.234,3 | 61,0 |
| 5 | 1.096,3 | 51,0 |
| 6 | 1.129,7 | 51,7 |
| **Trung vị** | **1.222,7** | **65,35** |

Cả 12 lần đọc cho cùng fingerprint. Số SELECT mỗi lần giảm từ 1.248 xuống 28, thời gian trung vị giảm 94,7%. Kết quả chỉ áp dụng cho lần đọc Risk trên dữ liệu này. Chưa đo cải thiện toàn bộ hội thoại sau tối ưu.

Ưu tiên kiểm thử truy vấn theo lô với trường hợp đổi người phụ trách, thiếu observation, task ngoài phạm vi và dữ liệu đổi trong lúc chạy. Sau đó đo lại trên UI, giữ kiểm tra quyền và độ mới ở mỗi ranh giới. Phép thử không thay đổi mã nghiệp vụ. Đã gỡ bộ đo tạm khỏi worker demo.
