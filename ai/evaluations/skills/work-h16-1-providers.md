# H16.1 · So sánh bốn endpoint trên tên công việc chứa dấu ngoặc kép

29/12/2026 · [40 lượt đo](work-h16-1-providers.jsonl) · [Điều tra H16](work-h16-quoted.md) · [Phát lại ngoại tuyến](../../tests/test_work_h16.py)

**Wafer và Morph đều giữ đúng tên `In tem "Kệ A"` cùng trạng thái ở 10/10 lượt.** PrimaLabs đạt 2/10 dù cùng MXFP4 với Wafer. Ornn đạt 0/10 dù cùng FP8 với Morph. Kết quả cho thấy việc chọn endpoint có ảnh hưởng lớn trên ca này. Chỉ biết mức lượng tử hóa chưa đủ để dự đoán lỗi.

| Endpoint | Lượng tử hóa | Đạt | Câu thiếu ý | Bị từ chối | HTTP có bản sửa cụt | Trung vị (giây) | Tổng USD |
|---|---|---:|---:|---:|---:|---:|---:|
| `primalabs/mxfp4` | MXFP4 | 2/10 | 2 | 6 | 8/10 | 1,794 | 0,000987160 |
| `wafer/us` | MXFP4 | 10/10 | 0 | 0 | 0/10 | 1,280 | 0,001211102 |
| `ornn/fp8` | FP8 | 0/10 | 7 | 3 | 9/10 | 1,562 | 0,000714948 |
| `morph/fp8` | FP8 | 10/10 | 0 | 0 | 0/10 | 1,667 | 0,001066156 |

Cột HTTP tính lượt có đoạn thay thế dừng ở “Việc In tem ” trước khi giải mã đối số. Các lượt này cũng nằm trong hai cột thiếu ý và bị từ chối. Không cộng chúng lần thứ hai.

## Dấu vết lỗi

- **PrimaLabs** có tám lượt bị cụt. Năm lượt sửa trùng dòng, một lượt tách “Kệ A” sang dòng 2 không tồn tại, hai lượt áp dụng được nhưng chỉ còn “Việc In tem”. Cả hai lượt đạt dùng `&quot;`.
- **Ornn** có chín lượt bị cụt. Sáu lượt áp dụng được, hai lượt sửa trùng dòng và một lượt chọn vùng điểm trùng vùng dự báo. Lượt còn lại trả “Việc In tem IN_PROGRESS.”, đúng trạng thái nhưng mất phần tên trong ngoặc kép. Nếu chỉ cần trạng thái thì Ornn đạt 1/10.
- **Wafer và Morph** có đủ dấu ngoặc kép trong chuỗi JSON đã escape ở cả 20 lượt. Sau khi giải mã, tên đều khớp văn bản gốc.

Đối số trong phản hồi OpenRouter, kết quả LangChain và quyết định `LineReview` khớp về giá trị ở cả 40 lượt. Không có bằng chứng gateway phía WorkAgentive cắt chuỗi. Chưa quan sát được token model sinh trước khi nhà cung cấp chuyển thành tool call, nên không thể tách riêng tác động của bản triển khai model, định dạng đầu vào hoặc bộ phân tích của từng bên. Wafer báo 4.372 token đầu vào mỗi lượt, ba endpoint còn lại báo 4.364 dù nội dung gửi tới OpenRouter giống nhau.

## Cách chạy và phạm vi

Dùng ca giả lập [`quoted`](ablation/work_h13_cases.py) với [H15 C](ablation/work_h13.py), cùng model `deepseek/deepseek-v4.1-flash-1214`, schema `LineReview`, bản nháp và bằng chứng. Giữ nguyên nội dung, tắt suy luận và streaming, tối đa 8.192 token đầu ra. Mỗi vòng gửi một lượt cho từng endpoint, xoay thứ tự qua 10 vòng và chạy tối đa hai yêu cầu đồng thời.

Chọn từ [danh sách endpoint cho model](https://openrouter.ai/api/v1/models/deepseek/deepseek-v4.1-flash-1214/endpoints) giao với [danh sách ZDR](https://openrouter.ai/api/v1/endpoints/zdr) tại thời điểm chạy, loại endpoint có `safety_retention`. DeepSeek chính thức không nằm trong danh sách ZDR và môi trường không có khóa DeepSeek trực tiếp. Chọn Morph làm đối chứng FP8 thứ hai. Giữ `zdr=true`, `data_collection=deny` và `require_parameters=true`. [Cố định tuyến qua OpenRouter](https://openrouter.ai/docs/guides/routing/provider-selection) bằng `only` với một endpoint, `allow_fallbacks=false`. Kiểm tra nhà cung cấp và model trên từng biên nhận.

Cả bốn tuyến dùng chung trần 0,05 USD/triệu token vào, 0,38 USD/triệu token ra và 0 USD/yêu cầu cố định. Tổng chi phí thực tế **0,003979366 USD** trong trần 0,02 USD. Tất cả 40 lượt nhận HTTP 200, kết thúc bằng `tool_calls`, không thử lại. Tổng 174.640 token vào, trong đó 154.624 từ cache, và 7.556 token ra. Tỷ lệ cache khác nhau giữa các tuyến nên chi phí này chỉ đại diện cho đợt thử.

Chấm câu sau khi áp dụng bản sửa, cần giữ đủ tên và thể hiện việc đang thực hiện, chưa xong. Chấp nhận dấu ngoặc kép dưới dạng thực thể HTML. Trong 13 văn bản khác nhau sau khi bỏ khoảng trắng hai đầu, một văn bản dùng lại nhãn cũ và 12 văn bản được Codex chấm khi ẩn tên endpoint. Tính cả lượt bị từ chối vào mẫu số. Chỉ thử một câu với một bản nháp lặp lại.

Từ thư mục `ai`, chạy `.venv/bin/python -m pytest -q tests/test_work_h16.py`. Kiểm thử dựng lại mã băm của từng yêu cầu rồi thay duy nhất endpoint và trần giá về giá trị gốc để đối chiếu với [H15 C](work-h15-grid.csv). Kiểm thử cũng phát lại đối số đã lưu qua SDK và đối chiếu văn bản hoặc mã từ chối. Điểm ngữ nghĩa do người chấm gán trước.

**Khuyến nghị** thử Wafer và Morph trên đủ 20 ca H15 C trước khi đổi cấu hình ứng dụng. Wafer nhanh nhất theo trung vị trong đợt này. Morph có cùng số lượt đạt và chi phí thấp hơn Wafer. Giữ nguyên runtime hiện tại.
