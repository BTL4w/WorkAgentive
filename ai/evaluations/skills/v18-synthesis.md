# G · Đánh giá tổng hợp câu trả lời v18

25/12/2026 · [Kế hoạch](dynamic-context-budget-implementation-plan.md) · [Đối chứng v17](v17-regression.md)

**Giữ v18 tắt mặc định.** Cặp đầu chạy đủ và v18 trả lời được cả ba ca, nhưng chưa đạt yêu cầu về tính chính xác. Cặp thứ hai gặp lỗi truy cập OpenRouter. Cặp thứ ba chưa chạy. Chưa đủ dữ liệu để đánh giá mục tiêu 8/9 lượt trả lời hoặc 3/3 báo cáo đúng.

## Cặp đầu · cùng điều kiện, không gặp HTTP 403

| Chỉ số của ca 5, 7 và 8 | v17 | v18 |
|---|---:|---:|
| ANSWERED | 2/3 | 3/3 |
| Token reasoning toàn lượt, cộng ba ca | 34.419 | 28.470 |
| Trong đó thuộc Orchestrator | 19.392 | 15.600 |
| Tổng token đầu ra | 56.349 | 50.054 |
| Trung vị giây/lượt | 134 | 137 |
| Tổng giây của ba lượt | 400 | 379 |
| Lần gửi HTTP | 27 | 32 |
| Chi phí USD | 0,035630120 | 0,032148900 |

Reasoning giảm 17,3% toàn lượt và 19,6% ở Orchestrator, thấp hơn mục tiêu 30%. Ca 8 có thay đổi lớn nhất, từ 19.127 xuống 12.271 token reasoning toàn lượt, nhưng v17 không xuất được báo cáo. Ca 7 tăng từ 6.610 lên 8.439. Không thấy timeout trong cặp này. Mỗi ca mới có một cặp so sánh trọn vẹn, chưa thể kết luận hiệu quả chung.

| Ca | v17 | v18 |
|---|---|---|
| 5 | Một phần. Xác nhận đủ 10 phân công, trả điểm 70 và 68, nêu rõ chưa kiểm tra việc triển khai. | Một phần. Work gặp `TOOL_BATCH_LIMIT`. Chỉ đọc được 6 đánh giá, gồm một điểm 70. Phần đầu nói chỉ có một việc có điểm dù phần sau thừa nhận còn 4 việc chưa kiểm tra. |
| 7 | Một phần. Đúng một việc trực tiếp và 5 gián tiếp, có kế hoạch 3 ngày. Suy ra thiếu nhịp theo dõi từ việc chưa có cập nhật trong hồ sơ. | Một phần. Nêu đúng blocker nhưng nói sandbox nằm trên mọi đường tới triển khai. Có đường qua bộ kiểm thử giả lập đi tới điểm hội tụ mà không đi qua sandbox, dù nghiệm thu vẫn cần cả hai nhánh. |
| 8 | Thất bại. `fde9359e` chạm 8.192 token hai lần, dừng `MODEL_INVALID_OUTPUT` dù thấy 10 việc, 11 cạnh và 2 blocker. | Một phần. `4d433ab9` chạm trần một lần, trả báo cáo ở lần sửa với 5.126 token. Nêu đúng hạn và hai nhánh nhưng nói các việc còn lại đều chờ, mâu thuẫn với trạng thái đang làm của callback. Chưa đủ căn cứ quy toàn bộ đình trệ cho ngân hàng. |

## Cặp hai · bị gián đoạn

- V18 ca 8 `51d1292e` hoàn tất sau 88 giây trước khi có lỗi truy cập. Báo cáo nêu đúng hạn 22/12 đã qua, phân biệt nguyên nhân của sandbox với rủi ro lan truyền tới callback, giải thích hai nhánh và đánh đổi. Chấm một phần vì đưa cấu hình tồn kho vào kế hoạch mà dữ liệu dự án không cho thấy có hạng mục này. Hai báo cáo v18 dài lần lượt 5.002 và 6.240 ký tự, tương ứng 1.093 và 1.366 đơn vị tách theo khoảng trắng kể cả Markdown. Hướng dẫn viết ngắn không đảm bảo đầu ra ngắn.
- V17 ca 8 `5f906572` gặp `output_limit`, sau đó `final_schema` với 1.126 token reasoning và content rỗng, cuối cùng HTTP 403. Lần chiếu cuối chỉ còn 3 việc và 0 cạnh. Ca 5 và 7 của cả hai phiên bản đều bị ảnh hưởng bởi 403. Không dùng các lượt này để so sánh hiệu quả prompt.
- Tổng hai cặp có 16 lượt kể cả 4 lượt mở hội thoại. Trong 12 lượt tính điểm, v17 ghi 2/6 ANSWERED, v18 ghi 4/6. Sáu phản hồi HTTP 403 trên năm lượt không có chi phí xác nhận. Hạn mức còn lại của khóa khi kiểm tra thấp hơn 0,06 USD. Chưa xác định nguyên nhân cụ thể của 403.
- Đã gửi 125 HTTP, gồm 119 HTTP 200 từ Morph và 6 HTTP 403. Hai lần chuẩn bị gửi tiếp ở `93f798ad` bị bộ kiểm soát chi phí chặn trước HTTP. Hai lần này được ghi trong `blocked_http`, không tính vào số lần gửi. Chi phí xác nhận 0,122518052 USD. Giữ dự phòng 0,36 USD cho sáu HTTP thiếu chi phí, tổng 0,482518052 USD. Cộng các đợt trước là 1,467838742 USD, không đủ chỗ cho một request nữa trong trần 1,50 USD.

Muốn hoàn thành đối chứng cần xác minh quyền và hạn mức của tuyến, đối soát phần dự phòng hoặc có thêm ngân sách, rồi chạy lại đầy đủ cặp hai và ba. Giữ kết quả lỗi riêng. Không mở rộng v18 chỉ dựa trên tỷ lệ ANSWERED.

## Cách triển khai và đối chứng

`orchestrator-tool-loop.v18` dùng toàn bộ quy tắc và phép chiếu có kiểm tra phụ thuộc của v17. Prompt thêm hướng dẫn mở đầu bằng kết luận, đưa mỗi bằng chứng một lần, giữ đánh đổi, phần chưa biết và tách sự kiện khỏi giả thuyết. Mục tiêu 350 từ dành cho báo cáo điều hành, cho phép thêm chi tiết khi cần. Hướng dẫn này đi cùng system prompt ở mọi bước của Orchestrator nên có thể ảnh hưởng cả quyết định đọc thêm. Thử nghiệm [phát lại v17](v17-regression.md) dùng một đầu vào duy nhất và câu hướng dẫn ngắn hơn.

Giữ nguyên số lần sửa, giới hạn đầu ra, timeout và quyền gọi công cụ. Gateway từ chối Markdown rỗng với `final_schema` khi provider báo `stop` và từ chối `length` với `output_limit`. Hai kiểm thử dùng 285 và 8.192 token chỉ có reasoning, xác minh lỗi giữ nguyên usage và mỗi lần gọi gateway chỉ gửi một request. Orchestrator vẫn quyết định sửa theo ngân sách hiện có.

- Dùng snapshot cục bộ Sao Mai Checkout, PostgreSQL và Redis cách ly. Bốn bản sao từ cùng nguồn, mỗi cặp chạy đồng thời qua API ASGI và worker thật, múi giờ Asia/Ho_Chi_Minh. Đăng nhập quản lý demo. Chỉ bật chính sách Work 1.7 `work-investigation-v4` và cờ thử trong bản sao. Không dùng streaming. Mỗi lượt đối chiếu phiên bản API với worker. Cặp đầu chạy cùng lúc với một số kiểm thử ngoại tuyến.
- Ca 1 và 8 mở hội thoại độc lập. Sau đó ca 7 nối hội thoại ca 1 và ca 5 mở mới. Lấy nguyên văn các câu hỏi UI trong [T9](work-t9-release.md). Loại 6 lượt ca 1 khi chấm và tính số liệu chính. Các lượt tiếp theo có thể dựa trên lịch sử khác nhau do câu trả lời ca 1.
- Cùng model OpenRouter `deepseek/deepseek-v4.1-flash-1214`, Morph FP8, ZDR, không chuyển tuyến, `1214-auto-observe-v1`, `smaller-prompt-v1`. Reasoning low cho Orchestrator và Work. Tối đa 8.192 token cho Orchestrator, 8.000 cho Work. Giữ giới hạn lượt và đoạn của [đợt live](dynamic-context-live.md). Dùng chung tối đa 0,51 USD còn trong ngân sách 1,50 USD. Giữ 0,06 USD cho mỗi request chưa có giá thực. Điều chỉnh ngưỡng lọc giá theo tuyến hiện có lên 0,054 và 0,32 USD mỗi triệu token đầu vào và đầu ra, phí cố định bằng 0.
- Digest của năm nhóm dữ liệu khớp trước và sau trên cả bốn bản sao. Mẫu có 1 dự án, 10 việc, 11 phụ thuộc, 2 blocker, 90 bản ghi Risk thay vì 50 như đợt trước. Dùng kết quả đọc có quyền ở từng lượt để kiểm tra điểm. Dữ liệu cũ và dữ liệu không khả dụng không chứng minh chưa từng có điểm. Có 3 việc đã xong, 7 việc còn lại đều quá hạn tính ngày 25/12/2026. Mốc triển khai 22/12 đã qua. Sandbox có 1 việc phụ thuộc trực tiếp và 5 gián tiếp, đường dài nhất từ sandbox đến triển khai gồm 6 việc. Hai trong ba đường đến nghiệm thu đi qua sandbox. Quan hệ phụ thuộc chưa chứng minh nguyên nhân trễ thực tế.
- [CSV từng lượt](v18-runs.csv) ghi mã rút gọn, số token có biên nhận, lỗi gateway, lỗi tác vụ con và độ phủ. Các cột `work_*` đếm dòng Risk trong đầu ra Work qua các lần bàn giao, có thể lặp. `visible_*` đếm dòng ở lần chiếu cuối. [CSV từng HTTP](v18-attempts.csv) nối bằng `run`. `other` bằng completion trừ reasoning, có thể chứa đối số tool. Ô trống biểu thị thiếu phép đo. Chấm nội dung theo [tiêu chí đợt live](dynamic-context-live.md) bằng cách đối chiếu phản hồi, dữ liệu demo và journal. Chưa có duyệt độc lập.

## Cấu hình và quay lại phiên bản trước

Để trống `APP_ORCHESTRATOR_CONCISE_ORGANIZATIONS` theo mặc định. Nếu được duyệt thử nghiệm, cấu hình cùng mảng JSON chứa UUID tổ chức ở API và worker sau khi cả hai đã hỗ trợ v18. Chỉ áp dụng cho lượt mới đủ điều kiện Work 1.7 và chính sách cho phép release v4. Khi có mặt ở cả hai danh sách, v18 được ưu tiên trước v17. Bỏ UUID khỏi danh sách v18 để lượt mới về v17 nếu còn trong danh sách grounded, hoặc v16 khi cả hai danh sách đều trống và vẫn dùng release v4. Giữ worker tương thích v18 đến khi kết thúc các lượt đã nhận. Khôi phục lượt vẫn kiểm tra quyền và phiên bản đã lưu.

## Kiểm thử

536 kiểm thử đạt. 439 kiểm thử AI bao gồm giữ bằng chứng, lỗi đầu ra, vòng lặp và phát lại. 51 kiểm thử backend kiểm tra lựa chọn phiên bản. 46 kiểm thử worker PostgreSQL gồm 3 ca streaming chạy riêng với Redis cách ly. Các ca khôi phục v18 bao gồm đọc lại sau khi tắt cờ và từ chối khi quyền đã bị thu hồi. Ruff, kiểm tra định dạng và Docker Compose đều đạt. Cả API và worker nhận danh sách v18 trống trong cấu hình mặc định.

Các lệnh dưới đây dùng môi trường thử nghiệm có PostgreSQL đã chạy migration và Redis riêng. Cấu hình `APP_DATABASE_URL` và `REDIS_TEST_URL` trỏ vào các dịch vụ thử nghiệm trước khi chạy.

```bash
(cd ai && .venv/bin/python -m pytest -q tests/test_work_t9.py tests/test_openai_tool_gateway.py tests/test_context_replay.py src/work_management_ai/agents/orchestrator/tests/{test_tool_loop,test_work_projection}.py)
(cd backend && .venv/bin/python -m pytest -q tests/test_orchestrator_driver_admission.py)
(cd backend && RUN_POSTGRES_INTEGRATION=1 RUN_REDIS_INTEGRATION=1 .venv/bin/python -m pytest -q tests/test_orchestrator_tool_loop_worker_integration.py)
docker compose config --quiet
```
