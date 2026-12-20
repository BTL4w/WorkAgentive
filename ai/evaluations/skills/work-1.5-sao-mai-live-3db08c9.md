# Sao Mai Checkout · Kiểm tra sau sửa đồ thị và số việc quá hạn

Ngày 20/12/2026, dùng lại [ba lượt gốc và hai câu hỏi riêng](work-1.5-sao-mai-live-7a25d88.md)
trên bản sao PostgreSQL mới. Giữ nguyên manager demo, API ASGI, worker và cấu hình
OpenRouter của đợt trước. Mỗi lượt dùng hội thoại mới. Đối chiếu câu trả lời
với các bản ghi đã đọc và dữ liệu dự án. Các lần chạy có thể cho kết quả khác nhau.

## Thay đổi

- Bản `e3d49af` tính đường dài nhất theo số cạnh và số đường từ các gốc đến
  từng điểm hội tụ. Tại một điểm, hợp các tập tổ tiên cho biết những việc có
  thể dẫn đến đó. Giao các tập nút chung trên mọi đường của từng tiền nhiệm
  cho biết những nút không thể đi vòng. Phép tính dùng thứ tự tô pô và không
  cần liệt kê mọi đường. Chỉ bổ sung kết quả khi đồ thị dự án đã đọc đủ, các
  đầu mút cùng phạm vi, tiêu đề phân biệt được và không có chu trình. Giới hạn
  phần bổ sung ở 4.000 ký tự. Bằng chứng gốc được giữ nguyên.
- Work chặn việc đọc trang ngay sau trang cuối đã xác minh với cùng bộ lọc,
  từ chối dùng tiêu đề hoặc ID công việc đã biết làm ID tiêu chí. Các công cụ
  vẫn tự kiểm tra quyền và phạm vi. Orchestrator nhận thông tin về những nguồn
  chưa đọc, gồm điểm lưu, ngày hoàn thành và tiêu chí nghiệm thu chính thức.
- Bản `3db08c9` bổ sung tổng số việc từ các bản ghi nhìn thấy. Nếu thiếu hạn
  của việc chưa xong, có trạng thái lạ, trùng ID hoặc khác tổ chức thì bỏ bảng
  tổng. Số đếm của từng lần đọc không chứng minh đã đọc hết dự án.

## Ba lượt đầu trên e3d49af

| Run | Giây | Gọi model | Token vào | Token ra | USD |
|---|---:|---:|---:|---:|---:|
| 3f3649dd | 46,49 | 7 | 67.316 | 6.536 | 0,006021 |
| 0a9b2765 | 37,31 | 6 | 46.817 | 4.950 | 0,003345 |
| d0bb2d72 | 37,38 | 6 | 52.794 | 5.656 | 0,003682 |

Cả ba xác định đúng nhánh qua giả lập, chuỗi dài nhất qua đối soát, blocker
ngân hàng và nghiệm thu trễ hai ngày. Cả ba tránh suy ra ngày hoàn thành từ
hạn chót. Lượt đầu đọc hai đánh giá STALE và xác minh lại, hai lượt còn lại
nói rõ chưa kiểm tra điểm lưu. Không còn lần đọc trang 2 sau trang cuối.
Lượt ba đọc riêng ba công việc sau khi đã đọc blocker toàn dự án. Các lần
đọc này mất khoảng 156 ms ở công cụ, không thêm blocker mới.

Lượt đầu đếm nhầm 7 việc quá hạn dù bảng chỉ có 6. Lượt hai nói còn 4 việc
trước triển khai chưa xong, bỏ sót 2 việc đang làm. Đây là lý do bổ sung
số đếm và lặp lại ba lượt trên bản tiếp theo.

## Hai câu hỏi riêng trên 3db08c9

| Run | Giây | Gọi model | Token vào | Token ra | USD |
|---|---:|---:|---:|---:|---:|
| 54e959f2 | 40,49 | 8 | 50.951 | 3.541 | 0,004018 |
| 2b7e2bdf | 54,12 | 9 | 78.609 | 8.009 | 0,005469 |

- **Phân công và điểm đã lưu.** Xác nhận đủ 10 việc đã có người phụ trách.
  Risk đọc và xác minh lại trạng thái STALE, điểm hiện hành không khả dụng.
  Câu trả lời vẫn dùng tên trường kỹ thuật.
- **Đường đi và giả lập.** Câu trả lời mở đầu bằng “Không”, liệt kê đúng ba
  đường, chỉ hai qua callback. Callback vẫn là tiền nhiệm bắt buộc của kiểm thử
  đầu cuối. Trợ lý nêu đúng chuỗi 7 việc, 6 cạnh và chưa đủ cơ sở xác định
  đường găng theo lịch. Trợ lý nêu 30 giao dịch, nhật ký sandbox và phân biệt
  mô tả với tiêu chí chính thức. Cụm “chưa có tiêu chí nghiệm thu chính thức”
  vẫn dễ gây hiểu lầm vì nguồn này chưa được xác minh.

## Lặp lại câu hỏi gốc trên 3db08c9

| Run | Giây | Gọi model | Token vào | Token ra | USD |
|---|---:|---:|---:|---:|---:|
| 78b7d112 | 34,21 | 6 | 47.201 | 4.473 | 0,003234 |
| 91ebb537 | 39,93 | 7 | 63.024 | 5.803 | 0,003633 |
| 6667b7a5 | 50,73 | 13 | 80.240 | 5.735 | 0,004014 |

- Cả ba lượt nêu đúng 10 việc, 3 đã xong, 7 chưa xong, 6 quá hạn và 1 chưa
  quá hạn. Trung vị 39,93 giây so với 49,37 giây ở bản đối chiếu. Chưa đủ
  mẫu để kết luận về tốc độ.
- Hai lượt đầu lấy đủ đồ thị và blocker. Lượt 1 đề xuất chuẩn bị demo bằng
  giả lập nhưng chưa cảnh báo rõ về yêu cầu sandbox cho triển khai.
  Lượt 2 vẫn đọc riêng callback và đếm thiếu hai tiền nhiệm đang làm của mốc
  triển khai. Đếm đúng tổng của dự án không đảm bảo đếm đúng từng nhánh.
- Lượt 3 chỉ đọc được dự án và danh sách công việc. Lần giao việc bổ sung
  chạm giới hạn ngân sách. Câu trả lời thông báo thiếu nguồn, nhưng vẫn dùng
  trình tự và hạn để suy đoán chuỗi. Chấm **không đạt** cho điều tra toàn dự án.

## Kiểm tra số việc theo từng nhánh

Bổ sung phép đếm theo tập mã công việc để loại trùng khi hai nhánh gặp nhau.
Chỉ tính khi biết trạng thái của tất cả đầu mút. Kiểm thử xác nhận còn 6 tiền
nhiệm trực tiếp hoặc gián tiếp chưa xong trước triển khai, 6 việc chưa xong
sau sandbox, 5 sau callback và 2 trước kiểm thử đầu cuối.

Lượt kiểm tra bổ sung `f9eac26b` trên câu hỏi gốc mất 33,79 giây, 5 lần gọi
model, 40.275 token vào và 4.632 token ra, chi phí 0,003774 USD. Work chỉ
đọc danh sách việc, blocker và đồ thị dự án. Câu trả lời đếm đúng số việc
chưa xong phía sau từng việc và 6 tiền nhiệm chưa xong trước triển khai.
Câu trả lời vẫn gọi cả 6 việc sau sandbox là bị chặn trực tiếp và hiểu nhầm
phạm vi đọc blocker dự án. Bản cuối bổ sung số kế nhiệm trực tiếp và hướng
dẫn phân biệt phạm vi. Đã kiểm tra bằng fixture, chưa chạy live lại phần này.

Tổng 9 hội thoại trong đợt sửa, 67 yêu cầu có usage, 0,0371890191 USD.
Không có khoản chưa đối soát. Các lượt dùng những bản mã khác nhau nên không
gộp thành một tỷ lệ thành công. Một lần trả lời đúng không đảm bảo các lần
sau đều đúng. Đặc biệt cần theo dõi trường hợp chưa lấy đủ nguồn trước khi
hết ngân sách, lượt đọc trùng và phát biểu về phương án thay thế.

## Tra nguyên nhân dừng ở các lượt Work mới

Lượt `6667b7a5` chỉ lưu mã chung nên không thể xác định lại giới hạn đã
chạm từ tổng token và số lần gọi của cả hội thoại. Với các lượt Work mới,
`stop_reason` giữ mã cũ. Khi vòng lặp thất bại do giới hạn, xem thêm
`usage.budget_stop` trên bản ghi của chính agent đó. Trong psql, dùng ID tổ
chức và lượt điều phối thuộc phạm vi được phép truy cập.

```sql
SELECT id, parent_agent_run_id, agent_id, stop_reason, usage->'budget_stop' AS budget_stop
FROM agent_runs
WHERE organization_id = :'organization_id'::uuid
  AND orchestration_run_id = :'run_id'::uuid
  AND usage ? 'budget_stop';
```

- `MODEL_STEPS` đếm bước quyết định. `MODEL_ATTEMPTS` tính cả lần gọi lại.
  `model_attempt_limit` và `tool_call_limit` là hạn mức thực tế của Work.
- Ví dụ `TOOL_BATCH` với `limit=1, used=0, remaining=1, requested=2` nghĩa là
  còn một lượt nhưng nhóm cần hai lượt. Hệ thống từ chối cả nhóm.
- Với mã `LEDGER_*`, `ledger_scope` cho biết hạn mức chung (`RUN`) hay phần
  cấp cho agent con (`CHILD`). Số đã dùng có thể gồm cả phần đang giữ chỗ.
  Các mã kết thúc bằng `_MS` và `_MILLISECONDS` dùng mili giây.
- `charged_input_tokens` và `charged_output_tokens` là số token Work tính vào
  hạn mức cục bộ. Nếu `estimated_token_charges` lớn hơn 0, một số lần gọi
  dùng số giữ chỗ vì thiếu số liệu từ nhà cung cấp. Không dùng các số này
  để đối soát hóa đơn. Trường bị thiếu là số liệu chưa biết hoặc không áp dụng.
