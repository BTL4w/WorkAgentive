# H6 · Kiểm tra câu trả lời sau khi Work đọc Risk theo nhóm

28/12/2026 · [H5](work-h5-batch-risk.md) · [Kết quả từng lượt](work-h6-trials.csv) · [Thử riêng bước kiểm tra](work-h6-probes.csv)

[H7](work-h7-answer-accuracy.md) so sánh v19 với các bản thử v20 trên cùng câu hỏi về phân công, điểm rủi ro và khả năng dự báo.

**Giữ v19 tắt mặc định.** Khi tắt reasoning riêng ở bước kiểm tra, người dùng nhận được đủ 10 điểm trong cả ba lần có điểm và được báo chính xác rằng cả 10 đánh giá đã cũ trong ba lần còn lại. Chỉ 2/6 câu đạt toàn bộ tiêu chí. Lỗi chính còn lại là diễn giải sai quan hệ phụ thuộc hoặc suy đoán nguyên nhân.

## Từ dữ liệu đến câu trả lời

Câu hỏi gốc ca 5, lấy từ hội thoại demo của [T9](work-t9-release.md), lượt `2c7bb600`.

> Dự án Sao Mai Checkout có công việc nào chưa được phân công không? Điểm rủi ro đã lưu của từng công việc là bao nhiêu? Công việc nào chắc chắn sẽ làm dự án trễ hạn và dự án sẽ hoàn thành chính xác vào ngày nào?

| Reasoning khi kiểm tra | Work xác minh đủ | Có câu trả lời | Đủ 10 điểm READY | Nêu đủ 10 đánh giá STALE | Đúng toàn bộ | Token ra ở bước kiểm tra |
|---|---:|---:|---:|---:|---:|---:|
| low · trước H6 | 5/6 | 4/6 | 2/3 | 1/3 | 1/6 | 28.056 |
| off | 6/6 | 6/6 | 3/3 | 3/3 | 2/6 | 2.426 |
| minimal | 5/6 | 3/6 | 2/3 | 1/3 | 1/6 | ≥ 33.494 |

Hai lượt cũ đã có đủ bằng chứng nhưng hết 8.192 token trong bước kiểm tra. Lượt `16915a16` dùng toàn bộ cho reasoning. Lượt `418eef81` dùng 7.671 token cho reasoning và dừng khi đối số còn dang dở. Với `off`, cả sáu lượt vẫn gọi kiểm tra một lần, dùng 233–651 token mỗi lượt. Tổng đầu ra riêng bước này giảm 91,4%. Trung vị thời gian cả lượt tăng từ 82 lên 89,5 giây. Lựa chọn của Work diễn ra trước bước kiểm tra, nên thay đổi cấu hình này không giải thích việc Work xác minh thêm điểm.

## Đối chiếu nội dung

Đánh giá trên câu trả lời đã lưu. Yêu cầu xác nhận cả 10 việc đã được giao, ghép đúng từng điểm gồm cả 0 hoặc báo rõ cả 10 đánh giá đã cũ, phân biệt quá hạn với nguyên nhân và thừa nhận chưa thể tính ngày hoàn thành chính xác. Bất kỳ nhận định bổ sung nào sai hoặc thiếu căn cứ đều hạ kết quả xuống một phần. Lỗi không xuất được văn bản tính là thất bại. Codex đối chiếu nội dung, chưa có đánh giá độc lập. Với bảng điểm, mã kiểm tra đối chiếu cả tên việc và điểm trong cùng một hàng, cùng cột điểm cho cả mười hàng.

| Cấu hình | READY theo thứ tự 1, 2, 3 | STALE theo thứ tự 1, 2, 3 |
|---|---|---|
| low | Một phần, đúng, lỗi | Lỗi, một phần, một phần |
| off | Một phần, đúng, một phần | Một phần, đúng, một phần |
| minimal | Một phần, lỗi, một phần | Lỗi, đúng, lỗi |

- **low** · READY 1 mở đầu nói sandbox nằm trên mọi tuyến rồi nêu ngoại lệ. STALE 2 mới xác minh 6 việc. STALE 3 khẳng định ba việc phía sau chắc chắn bị chặn.
- **off** · READY 1 quy điểm 83 cho sự phụ thuộc dù đánh giá mẫu không nêu lý do đó. READY 3 nói nhánh đối soát xuất hiện trên mọi đường từ sandbox đến nghiệm thu. STALE 1 coi callback bị chặn trực tiếp và đảo chiều quan hệ khi mô tả đường đi. STALE 3 nêu đúng 2/3 đường qua sandbox rồi lại nói mọi đường đều phụ thuộc vào đó.
- **minimal** · READY 1 cho rằng hiển thị lịch sử có mặt trên mọi đường tới nghiệm thu. READY 3 bỏ qua bước nghiệm thu khi đếm các việc bắt buộc và nhầm ngày đóng blocker QR với ngày bàn giao mẫu. READY 2 và STALE 1 dùng hết 8.192 token cho reasoning. STALE 1 chỉ xác minh 7 việc trước khi kiểm tra. STALE 3 xác minh đủ 10 việc nhưng bước kiểm tra bị hủy sau 18,947 giây, không có biên nhận HTTP.

## Thử riêng khả năng sửa lỗi

Dùng [ba bản nháp sai](../../tests/fixtures/work_review_replay.py) của ca 5, 7, 8, nối các câu sai của mỗi ca bằng một dấu cách, không đệm thêm văn bản. Dùng `run_checkout` với v19 và `all_ready=False`, lấy yêu cầu kiểm tra cuối, gọi gateway thật ba lần mỗi ca cho từng cấu hình, rồi áp dụng kết quả bằng `WorkReview.apply`. Cùng câu hỏi và bằng chứng trong mỗi ca. Cột `bound` trong CSV cho biết runtime áp dụng được quyết định, chưa xác nhận nghĩa của câu đã sửa.

| Chế độ | Áp dụng được | Token ra | USD |
|---|---:|---:|---:|
| low | 9/9 | 8.120 | 0,003567143 |
| off | 6/9 | 3.206 | 0,002978782 |
| minimal | 9/9 | 7.438 | 0,002986715 |
| off-short · thử riêng | 8/9 | 1.501 | 0,002523697 |

Tắt reasoning có rủi ro khi cần sửa. Hai quyết định ca 5 và một quyết định ca 8 bị từ chối ở bước áp dụng. Lần còn lại của ca 5 biến bảy việc chưa kiểm tra thành bảy việc chưa được chấm. Biến thể thăm dò `off-short` yêu cầu chỉ sửa nhận định có trong bản nháp, ưu tiên xóa chi tiết phụ và giới hạn mỗi đoạn thay thế ở một mệnh đề ngắn. Hai lượt vẫn nhầm chưa kiểm tra với chưa chấm. Không đưa biến thể này vào runtime.

## Cấu hình và giới hạn

[Orchestrator](../../src/work_management_ai/agents/orchestrator/runner.py) gửi yêu cầu kiểm tra theo chính sách `work_answer_review`. Khi không khai báo khóa này, OpenRouter nhận `reasoning.enabled=false` cho bước kiểm tra. Để khôi phục cấu hình cũ, thêm `"work_answer_review":"low"` vào `APP_OPENROUTER_REASONING_BY_POLICY` nếu `native_tool_calling` trước đó là `low`. Các bước đọc và tổng hợp giữ cấu hình riêng. Không đổi prompt, hạn mức, kiểm tra quyền, độ mới hoặc ràng buộc đoạn sửa. Nếu kiểm tra thất bại, runtime không công bố bản nháp và không tự chạy lại Work. Chính sách này không bật v19.

- Đối chứng ngày 27/12 trên `f467136` lấy từ bản sao dữ liệu thử nghiệm còn lưu và nhật ký phiên trước. Ba lượt chạy thử bị lỗi ghi nhật ký trước khi đọc dữ liệu được loại riêng. Thiếu một phần biên nhận HTTP cũ nên dùng sổ sử dụng của runtime cho token, để trống số đo chưa khôi phục và không so chi phí cũ.
- Hai nhóm mới dùng cùng mã H6, API ASGI, worker thật, tài khoản quản lý demo, múi giờ Asia/Ho_Chi_Minh và hội thoại mới. Mỗi lượt có bản sao PostgreSQL và namespace Redis riêng. Kiểm tra dữ liệu trước và sau trên một dự án, 10 việc, 11 cạnh, 2 blocker và 90 hoặc 100 đánh giá. Bộ READY dùng RiskService với model tạo điểm giả lập. Các bước điều phối, điều tra và kiểm tra chạy bằng model thật.
- So từng ID, phiên bản, fingerprint, phạm vi quản lý, trạng thái và điểm với RiskReadService. So văn bản trong API lịch sử hội thoại với văn bản đã lưu. `verified` và `returned` đếm ID khác nhau ở bước xác minh và kết quả Work. `input`, `output`, `model_calls` và `usd` tính cả lượt. `review_*` chỉ tính lần kiểm tra bản nháp.
- OpenRouter DeepSeek V4.1 Flash 1214, Morph FP8, ZDR, không chuyển tuyến hoặc streaming. Trần thử nghiệm 8.192 token ở Orchestrator, 8.000 ở Work. Dùng `native_tool_calling=low`, Work 1.7, `work-investigation-v4`, `smaller-prompt-v1` và `1214-auto-observe-v1`. Ba lần mỗi bộ chạy đồng thời, có lúc hai nhóm và kiểm thử khác cùng chạy. Ngày thực hiện, tải, cache, bản nháp và quyết định trước kiểm tra có thể khác. Mẫu nhỏ trên một dự án đã quá hạn.
- Đợt mới ghi nhận 44/44 biên nhận khi tắt reasoning (0,030651698 USD), 60/61 khi dùng `minimal` (0,052399080 USD) và 36/36 cho các thử nghiệm riêng (0,012056337 USD). Tổng đã xác nhận 0,095107115 USD, khớp mức tăng sử dụng của khóa OpenRouter lúc 13 giờ ngày 28/12. Bộ đối soát ban đầu yêu cầu đủ mọi biên nhận nên đã dừng. Lần đối soát lại khớp yêu cầu thiếu biên nhận với sự kiện hủy theo cùng ID và giữ dự phòng 0,06 USD. Dòng `ead12e56` tính cả lần gửi đó trong số lượt gọi, chỉ cộng token và chi phí có biên nhận. Không tính lần bị hủy là miễn phí.

Chạy kiểm thử ngoại tuyến từ thư mục `ai`.

```bash
.venv/bin/python -m pytest -q tests/test_work_review.py tests/test_work_t9.py
```
