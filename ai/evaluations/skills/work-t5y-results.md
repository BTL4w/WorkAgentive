# T5.y · Work 1.7 đánh giá tiến triển theo mục tiêu

Mốc so sánh là commit `8645463` trên `main` với [T5.x](work-t5x-results.md). Bản thử nghiệm ngày 22/12/2026 chỉ được kích hoạt qua policy cho `work-investigation-v4`.

## Ngân sách

- [Manifest](../../src/work_management_ai/agents/work_intelligence/agent.v1_7.yaml) đặt ngưỡng mềm 20 cho Work. Trần toàn run là 24 lượt, gồm handoff, đọc và xác minh. Nếu đã dùng một handoff thì Work còn tối đa 23. Các run cũ giữ trần 12. Khi tạo pool lớn hơn 12, [repository](../../../backend/app/modules/assistant/adapters/session_repository.py) đối chiếu release và phiên bản Work với pin đã lưu dưới khóa của run.
- Cho phép tối đa 7 lượt model của Work 1.7, gồm tối đa 6 lượt đề xuất và một lượt kết luận. Mỗi lượt đề xuất tối đa 4 lệnh, chạy tối đa 2 đồng thời. Giới hạn thời gian 90 giây, token và tổng số lượt model của run giữ nguyên. Lỗi, sửa đề xuất và retry có thể làm giảm số lần đọc thực tế.
- Ngưỡng mềm tính cả lượt xác minh đã dự phòng. Với 2 lượt đọc dự án và 9 lượt đọc Risk, chi phí đã cam kết là 20 vì còn 9 lượt xác minh. Đọc và xác minh task thứ 10 cần thêm 2 lượt.

## T5.y.1 · Sửa tham chiếu khi đọc tiếp

[Lần chạy live trước sửa](work-1.7-sao-mai-live-563f65c.md) ghi nhận 14 nhóm bị chặn ở bước kiểm tra tham chiếu trong 9 run có log chi tiết. Trong 12 nhóm, runtime đã xác nhận có tiến triển ở nhóm trước. Bản sửa áp dụng cho Work 1.7 trong release v4. Khi đối chiếu phiên bản, cần ghi cả commit vì manifest và trần ngân sách giữ nguyên.

[Work](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) cấp mã ngắn theo nhóm và thứ tự lệnh sau khi loại trùng. Ví dụ `R1.2` là lệnh thứ hai trong nhóm đầu. Runtime gán thứ tự trước khi chạy song song. Chỉ kết quả thành công có `source_ref` bên cạnh `untrusted_data`. Runtime giữ ánh xạ mã sang ID lệnh trong child hiện tại. Mã chỉ dùng để đánh giá nhóm gần nhất, không cấp quyền truy cập tài nguyên và không thay thế ID bằng chứng khi trả lời.

- Khi chưa có lần đọc thành công, dùng `START` với `source_call_id=null`. Trạng thái này vẫn hợp lệ sau nhóm đầu bị chặn cục bộ.
- Khi nhóm vừa rồi giúp giải quyết mục tiêu, dùng `ADVANCED` và chép một mã `source_ref` từ danh sách runtime cung cấp vào trường `source_call_id`. Không dùng ID của nhà cung cấp. Khi không có tiến triển sau khi đã đọc thành công, dùng `NO_GAIN` với giá trị null. Nếu nhóm gần nhất không có kết quả thành công, không được dẫn nguồn của nhóm cũ.
- Trước khi thực thi, runtime kiểm tra mọi lệnh mới. Một tham chiếu sai chặn cả nhóm. [Vòng lặp](../../src/work_management_ai/runtime/specialist_tool_loop.py) cho phép sửa một lần nếu còn ngân sách sửa và còn đủ lượt để đọc rồi kết luận. Đề xuất sai không tạo lượt đọc, không thay nhóm nguồn đang có và không được thêm vào lịch sử. Lượt model vẫn tính phí. Quyền được kiểm tra lại khi chuẩn bị lượt sửa. Hết lượt sửa hoặc không còn đủ lượt model sẽ dừng với `WORK_SOURCE_INVALID`.
- Runtime bỏ thông tin đánh giá trước khi phát hiện lệnh trùng và gọi backend. Ngưỡng 20 vẫn cần cả đánh giá tích cực và tiến triển thực về tài nguyên, phiên bản hoặc độ phủ. Mã hợp lệ không chứng minh model đánh giá đúng mức độ liên quan của dữ liệu.

[Kiểm thử ngoại tuyến](../../tests/test_work_live.py) bao gồm nhóm có một lệnh sai, thiếu mã, dùng ID gốc, mã hết hạn, lặp START, nhóm chỉ bị từ chối tại chỗ, nhóm thành công một phần, quyền bị thu hồi và giới hạn sửa dùng chung. Kết quả live của commit `563f65c` chỉ là mốc trước sửa. Chưa chạy lại với nhà cung cấp cho T5.y.1.

## T5.y.2 · Sửa nhóm vượt giới hạn mỗi phản hồi

Ở hai lượt live `abee6ba0` và `925108d8`, model đề xuất quá 4 lệnh trong cùng phản hồi rồi lặp lại lỗi khi sửa. [Gateway](../../src/work_management_ai/model_gateway/chat_completions_tools.py) và [mock](../../src/work_management_ai/model_gateway/mock.py) hiện dùng chung [kiểm tra kích thước nhóm](../../src/work_management_ai/model_gateway/tool_contracts.py). Giới hạn này áp dụng trước khi loại lệnh trùng, tính số dư và chạy tool.

Khi model đề xuất 5 lệnh, runtime gửi thông tin sau trong lượt sửa. ID, tên tool và đối số của nhóm bị từ chối không đi vào lịch sử.

```json
{"status":"REJECTED","safe_code":"TOOL_BATCH_LIMIT","proposed_calls":5,"max_calls_per_response":4,"dispatched":0}
```

Model tự chọn tối đa 4 lệnh cần thiết hoặc kết luận từ dữ liệu đã xác minh. Runtime không cắt nhóm, không tự chia đợt để chạy đề xuất bị từ chối. Lượt model vẫn tính phí. Nếu đề xuất sửa tiếp tục vượt 4, Work dừng với `TOOL_BATCH_LIMIT`. Nếu nhóm hợp lệ về kích thước nhưng vượt số dư, đường kiểm tra `TOOL_BATCH` hiện có vẫn tính cả xác minh Risk. Hai loại lỗi và lỗi tham chiếu T5.y.1 dùng chung một lượt sửa.

[Ca kiểm thử Work](../../tests/test_work_live.py) bắt đầu bằng một lần đọc danh sách. Đề xuất 5 lệnh Risk bị từ chối, 4 lệnh thay thế cần 4 lần đọc và 4 lần xác minh. Tổng 9 lượt khi đủ ngân sách. Nếu chỉ cấp 8 thì không có lần đọc Risk nào được thực thi. [Kiểm thử gateway](../../tests/test_openai_tool_gateway.py) kiểm tra số token, phản hồi không chứa đối số nhạy cảm và khả năng gửi lượt sửa qua adapter. Chưa đo lại tỷ lệ sửa thành công với model live.

## T5.y.3 · Giữ nguyên nguyên nhân khi lượt kết luận bị từ chối

Trong ba run `9886e615`, `370801a1` và `66e81065`, phản hồi thứ 8 bị từ chối trước khi công bố. Log cũ không đủ để xác định lỗi cụ thể. [Gateway](../../src/work_management_ai/model_gateway/chat_completions_tools.py) hiện phân biệt `content_shape` (khối nội dung không đọc được) và `tool_markup` (ký hiệu DSML trong văn bản trả lời). Lượt sửa chỉ nhận hướng dẫn theo loại lỗi. Nội dung bị từ chối không đi vào hướng dẫn hoặc log.

[Orchestrator](../../src/work_management_ai/agents/orchestrator/runner.py) kiểm tra số lượt còn lại của cả Orchestrator và toàn run sau khi tính phí. Quy tắc áp dụng khi đầu ra sai, nhóm lệnh không được chạy chung hoặc câu trả lời không qua xác minh. Nếu không còn lượt, runtime dừng ngay với lý do tương ứng như `MODEL_INVALID_OUTPUT` hoặc `FINAL_VERIFICATION_FAILED`. Khi phải trả lỗi, log ghi `first_output_error` của đoạn chạy hiện tại cùng `run_id` và `stop_reason`.

Vẫn giới hạn 8 lượt Orchestrator. Ở v16, nếu chỉ còn một lượt để sửa, model chỉ được kết luận từ thông tin đã có. [Kiểm thử](../../src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py) bao gồm sửa thành công, sửa sai lần nữa và từ chối ngay ở lượt cuối. Chưa đo lại tỷ lệ trả lời thành công với nhà cung cấp live.

### Khôi phục câu trả lời bọc trong JSON

Sau commit `942b36a`, [bộ đọc câu trả lời](../../src/work_management_ai/model_gateway/answer_text.py) xử lý văn bản bắt đầu bằng `{` sau khoảng trắng như một object JSON. Chỉ áp dụng cho câu trả lời Markdown của Orchestrator. JSON minh họa trong khối mã Markdown được giữ nguyên.

| Phản hồi | Kết quả |
|---|---|
| `{"answer":"Đã đọc"}`, `{"text":"Đã đọc"}` hoặc `{"result":"Đã đọc"}` | Chuyển văn bản sang bước xác minh hiện có |
| `{"result":"Đã đọc","confidence":0.95}` | Chỉ lấy văn bản. Điểm phải nằm trong [0, 1] và không được dùng làm bằng chứng |
| `{"type":"answer","value":"Đã đọc"}` | Chấp nhận cả dạng văn bản JSON và một khối nội dung duy nhất có đúng hai trường này |
| `{"answer":"Đã đọc",}` | Khôi phục dấu phẩy thừa rồi kiểm tra lại toàn bộ |
| `{answer: 'Đã đọc'}` hoặc `{"result":"Đã đọc" "confidence":0.95}` | Khôi phục dấu nháy hoặc dấu phẩy thiếu nếu nội dung được giữ nguyên |
| Thiếu nội dung, khóa trùng, trường lạ, dữ liệu bị cắt hoặc cấu trúc chưa hỗ trợ | Từ chối và áp dụng giới hạn sửa của T5.y.3 |

Khi nhận luồng JSON, gateway ngừng xem trước để tránh hiển thị dữ liệu chưa kiểm tra. Ký hiệu DSML bị chặn cả sau khi giải mã chuỗi. Các nhánh gọi tool và đầu ra có schema riêng vẫn dùng hợp đồng ban đầu. [Kiểm thử gateway](../../tests/test_openai_tool_gateway.py) dùng phản hồi giả lập. Chưa có dữ liệu xác nhận ba run live trước đây thuộc các mẫu khôi phục này.

### Phục hồi cú pháp bằng json-repair

[Bộ phục hồi](../../src/work_management_ai/model_gateway/json_recovery.py) chỉ chạy khi bộ đọc thông thường báo lỗi cú pháp. Runtime dùng `json-repair` ở chế độ nghiêm ngặt với object có đủ hai ngoặc ngoài và tối đa 65.536 ký tự. Runtime đối chiếu thứ tự trường, kiểu giá trị, nội dung chuỗi và cấu trúc lồng nhau trước và sau khi sửa. Thư viện có thể bỏ khóa trùng hoặc tự đóng chuỗi bị cắt, nên kết quả thay đổi dữ liệu bị từ chối. Việc kiểm tra bảo thủ có thể từ chối cả một số cách viết tương đương, như khi thư viện đổi cách biểu diễn số.

Sau khi sửa, Orchestrator kiểm tra lại các mẫu trên. Với đầu ra JSON có schema riêng, gateway xác thực lại bằng Pydantic theo schema gốc. [Adapter OpenRouter](../../src/work_management_ai/model_gateway/structured_output.py) chỉ thử khôi phục khi SDK không trả kết quả hợp lệ, có văn bản JSON sai cú pháp, trạng thái kết thúc là `stop`, không có lệnh tool hoặc tín hiệu từ chối. Không sửa đối số tool hay kết quả qua `function_calling`. Nếu không thể phục hồi, runtime tiếp tục dùng chính sách xử lý lỗi và ngân sách hiện có.

## T5.y.4 · Trả bằng chứng đã xác minh khi nhóm đọc vượt số dư

Trong [ca 5 của lần chạy live trên commit b8a7b9d](work-json-repair-live-b8a7b9d.md), Work dừng sau 11 lần đọc. Bảy công việc đã có dữ liệu Risk nhưng chưa được xác minh lại. Trong 22 lượt được cấp, 11 lượt đã dùng, 7 lượt dành cho xác minh và 4 lượt còn trống. Đề xuất đọc thêm 3 công việc cần 6 lượt. Lượt sửa chung đã dùng trước đó.

[Work 1.7](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) hiện thông báo số lượt còn trống sau dự phòng, số lượt đã dành cho xác minh và số lần đọc Risk tối đa trong một nhóm nếu không đọc thêm nguồn khác. Mỗi lần đọc Risk mới cần hai lượt. Model có thể kết luận sớm và nêu giới hạn. Ngưỡng mềm 20, trần toàn run 24, số lượt model và số lần sửa giữ nguyên.

Nếu nhóm bị từ chối trước thực thi vì `TOOL_BATCH` và không thể sửa tiếp, [vòng lặp](../../src/work_management_ai/runtime/specialist_tool_loop.py) cho phép Work 1.7 kết thúc trong thời hạn điều tra. Work kiểm tra quyền, nguồn, phạm vi trang và kích thước kết quả. Work dùng các lượt dự phòng để xác minh lại bản ghi Risk sẽ trả về. Nhóm bị từ chối không được thực thi hoặc thêm vào lịch sử. Khi thành công, Orchestrator nhận `WORK_VERIFIED_EVIDENCE_ONLY`, bản ghi có tham chiếu và giới hạn phạm vi. Bộ xác minh của Work ghi mã chẩn đoán `TOOL_BATCH`. Work không đưa ra kết luận thay cho Orchestrator. Trường `risk_context_in_call` cho biết công việc nào có dữ liệu Risk đã xác minh trong kết quả này. Thiếu bản ghi không có nghĩa là công việc không có rủi ro.

Nếu chưa có bằng chứng, nguồn không hợp lệ, quyền bị thu hồi hoặc dữ liệu thay đổi khi xác minh, đường phục hồi không công bố bản ghi. Các lỗi hết thời gian, hết token, từ chối cấp ngân sách và lỗi `TOOL_BATCH_LIMIT` vẫn theo chính sách cũ.

[Kiểm thử ngoại tuyến](../../tests/test_work_live.py) mô phỏng số dư của run `effe5b68`. Kết quả mong đợi là 18 lượt tool, 5 lượt model và 7 trong 10 công việc có bản ghi Risk đã xác minh. Dữ liệu giả lập không có điểm Risk lưu sẵn. Xem [kết quả live sau T5.y.4](work-t5y4-live-a95ef52.md).

```sh
cd ai
uv run --locked python -m pytest -q tests/test_work_live.py tests/runtime/test_specialist_tool_loop.py
```

## T5.y.5 · Thu gọn kết quả sau xác minh

Trong [lần chạy T5.y.4](work-t5y4-live-a95ef52.md), hai lượt giao Work đọc và xác minh thành công nhưng không chuyển được bản ghi cho Orchestrator. Giới hạn 32.768 byte áp dụng cho kết quả đã đóng gói, gồm cả tham chiếu và phạm vi đọc.

[Work 1.7](../../src/work_management_ai/agents/work_intelligence/tool_loop.py) kiểm tra nguồn và phạm vi như trước. Với kết luận thông thường, nếu quá 64 bản ghi, Work chọn tập vừa giới hạn rồi xác minh Risk trong tập đó. Nếu tập đầy đủ đã qua xác minh nhưng vượt giới hạn byte, Work dùng lại kết quả xác minh trong cùng lượt. Không gọi thêm model hoặc đọc lại Risk lần thứ ba.

- Bản rút gọn giữ ID, phiên bản, thời điểm, tham chiếu và số bản ghi hiển thị hoặc bị lược trên mỗi trang. Với Risk, giữ `score`, `state`, `scope` và `limitations`. Không suy diễn nguyên nhân từ các trường đã lược.
- Nếu cần giảm số dòng, [bộ chọn](../../src/work_management_ai/agents/work_intelligence/evidence.py) giữ quan hệ cùng các công việc liên quan. Work đo lại kích thước sau mỗi lần chọn. Kết quả mang mã `WORK_VERIFIED_EVIDENCE_ONLY`, không có kết luận của chuyên gia. Bộ xác minh lưu `TOOL_OUTPUT_LIMIT` để chẩn đoán.
- Nếu không có tập nào vừa, Work dừng với `TOOL_OUTPUT_LIMIT`. Yêu cầu chuyển tiếp, câu hỏi làm rõ và các phiên bản cũ giữ cách xử lý hiện có.

Phát lại ngoại tuyến các kết quả tool đã lưu với model và kiểm tra quyền giả lập, đối chiếu fingerprint Risk với dữ liệu phát lại. Số byte dưới đây đo từ bộ đóng gói hiện tại, có thể khác số byte gốc do thời điểm và tham chiếu của fixture.

| Run gốc | Byte đầy đủ | Byte thu gọn | Bản ghi giữ lại | Risk xác minh | Tổng lượt tool Work |
|---|---:|---:|---:|---:|---:|
| `1cb02c54` | 36.001 | 24.280 | 31/31 | 8 | 19 |
| `65e1fa70` | 34.891 | 24.231 | 31/31 | 7 | 18 |

## T5.y.6 · Quyết toán khi phân tích khối lượng công việc thất bại

Trong run `1cb02c54`, Assignment đã ghi nhận `FAILED` cho `assignment.analyze_workload`. Quyền tối đa của Assignment cho phép ghi. [Runtime](../../src/work_management_ai/runtime/delegation.py) trước đây vẫn chờ đối soát, khiến khoản `HANDOFF` còn mở và việc đóng khoảng thực thi gặp `INTERVAL_OPERATIONS_PENDING`.

Runtime kiểm tra đúng agent, phiên bản và khả năng đã khai báo. Với phân tích khối lượng công việc chỉ đọc, khi đã có kết quả thất bại và không có workflow, job đã cam kết, đề xuất hoặc yêu cầu chuyển tiếp, runtime ghi nhận bàn giao thất bại và quyết toán khoản đã giữ. Khi worker bị ngắt, lần khôi phục dùng kết quả chuyên gia đã lưu và cùng mã giao dịch. Nếu thao tác chưa xác định, có thể ghi hoặc tạo đề xuất, vẫn phải đối soát.

[Kiểm thử Work](../../tests/test_work_live.py) và [kiểm thử bàn giao](../../tests/runtime/test_delegate_agent_v2.py) bao gồm giới hạn byte, giới hạn bản ghi, không còn tập hợp lệ, yêu cầu chuyển tiếp quá lớn, worker bị ngắt và phát lại. Xem thêm [đối chứng live](work-t5y56-live.md).

```sh
cd ai
uv run --locked python -m pytest -q tests/test_work_live.py tests/runtime/test_delegate_agent_v2.py
```

## Đối chứng

| Ca giả lập | Kết quả |
|---|---|
| Câu hỏi đơn giản | 2 lượt model, 1 lượt đọc |
| Chỉ cấp 20 | 9 task Risk có bước xác minh, tổng 20 |
| Cấp 23, có tiến triển | 10 task Risk có bước xác minh, tổng 22 hoặc 23 tùy số lượt đọc dự án |
| Viện dẫn sai hoặc báo không tiến triển ở ngưỡng 20 | Không đọc task thứ 10, không công bố kết quả chưa xác minh |
| Đổi mô tả, lặp cùng truy vấn | Chỉ 1 lần gọi backend |
| Hai đánh giá không giúp mục tiêu dù có dữ liệu mới | Dừng trước lần đọc thứ 3 |

Các [fixture](../../tests/test_work_live.py) đo thực thi và tính phí. Các task không có điểm Risk lưu sẵn. Số lượt xác minh không chứng minh có thêm điểm số hay câu trả lời tốt hơn.

## Triển khai và quay lui

Áp dụng [migration 0064](../../../backend/alembic/versions/0064_work_goal_recovery.py) trước khi cho phép v4. Đã thử nâng cấp, quay lui và nâng lại trên PostgreSQL cô lập. Các [ca đổi worker](../../../backend/tests/test_skill_decisions_integration.py) kiểm tra pool ban đầu, tiếp tục trước lần gọi model và dừng khi chưa thể xác định kết quả của lần gọi trước. Để quay lui, ngừng nhận v4, chờ job đã ghim hoàn tất rồi mới hạ migration hoặc gỡ gói. Chưa bật cho tổ chức thực.
