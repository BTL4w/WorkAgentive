# P3 · Skill điều tra có giúp Work trả lời tốt hơn?

Ngày 15/12/2026, trên Work 1.4.0 tại `545a94d` với phần bổ sung P3
trong thư mục đánh giá.

**Giữ nguyên cấu hình hiện tại.** Work có và không có Skill phát hành
cùng đạt 5/6 câu trên Orchid. Skill giúp đối chiếu lời báo của kho với
lịch sử mở lại ở hai lượt tiếng Việt, nhưng một lượt khác suy diễn thêm về
thời điểm xảy ra trở ngại. Mức chênh một câu trên 18 lượt trả lời trực tiếp
chưa đủ để đề nghị bật Skill mặc định hoặc thay bản phát hành.

## Khi Work tự thu thập bằng chứng

Mỗi nhóm chạy ba lần bằng tiếng Việt và ba lần bằng tiếng Anh.
Tất cả 42 lượt đều lấy đủ 8 việc, 7 liên kết đúng phạm vi qua hai trang,
và trả về `WORK_VERIFIED_EVIDENCE_ONLY`. Bước tổng hợp P2 đạt đủ tiêu chí
ở 40/42 lượt. Mỗi dòng dưới đây là tổng của sáu lượt, trừ thời gian trung vị.

| Nhóm | Đạt VI | Đạt EN | Tool | Lượt model Work có Skill / tổng | Token Work vào / ra | Trung vị cả lượt | Phí cả lượt cộng dồn (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|
| A · Không Skill | 2/3 | 3/3 | 30 | 0/25 | 144.827 / 9.845 | 14,16 s | 0,005533 |
| release · Gói 1.0.1 | 3/3 | 2/3 | 42 | 24/24 | 144.668 / 4.432 | 9,45 s | 0,003838 |
| B · Tiếng Việt rút gọn | 3/3 | 3/3 | 39 | 26/26 | 164.937 / 7.084 | 9,76 s | 0,005053 |
| C · Bỏ hai câu về đọc và dừng | 3/3 | 3/3 | 40 | 24/24 | 150.900 / 4.272 | 10,02 s | 0,003580 |
| D · Làm rõ chiều phụ thuộc | 3/3 | 3/3 | 40 | 28/28 | 178.261 / 10.063 | 13,24 s | 0,006512 |
| E · Đọc tiếp nếu thiếu cạnh | 3/3 | 3/3 | 36 | 26/26 | 168.799 / 7.496 | 9,31 s | 0,005364 |
| F · Viết lại phương pháp | 3/3 | 3/3 | 35 | 24/24 | 153.005 / 4.889 | 10,27 s | 0,003839 |

**Hai lỗi đều xảy ra khi tổng hợp sau khi đã đọc đủ.**

- A, vòng 3 tiếng Việt. Các liên kết được chọn không nối thành đường tới
  mốc đã chọn. Bộ kiểm tra trả `DISCONNECTED_DEPENDENCY`, không hiển thị
  câu trả lời. Lượt này vẫn nằm trong mẫu số.
- release, vòng 2 tiếng Anh. Model chọn năm trong bảy liên kết. Hai cạnh
  bị bỏ là Package 7 → Package 6 và Package 3 → Package 2. Trong các
  đường đã chọn còn thiếu Package 6 ở phần tóm tắt, nên
  `omitted_unfinished=1`. Người đọc chỉ thấy bốn trong bảy gói chưa xong.

**Chi phí và số lần đọc thay đổi theo hai hướng.** Nhóm release gọi
tool nhiều hơn 40%. Có 20 lần đọc trở ngại sau trang đồ thị cuối, so với
7 lần đọc trở ngại và 2 lần đọc rủi ro ở nhóm A. Trong dữ liệu giả lập này,
không có trở ngại hoặc đánh giá rủi ro nào bổ sung thông tin cần thiết cho
câu hỏi. Hai nhóm cùng gọi tool đồ thị 12 lần.

Phí model của release thấp hơn khoảng 31% trong đợt này. Lượng token
đầu ra của Work ở nhóm A lớn hơn, trong đó có hai yêu cầu bị
`malformed_tool_call` ở bước 4 vòng đầu, mỗi yêu cầu dùng 1.600 token
đầu ra. Nhóm B gặp một lỗi `final_arguments` ở bước 5 vòng 3 tiếng Việt.
Cả ba lượt vẫn trả lời được nhờ bằng chứng đã xác minh. Số lần gọi tool
là số lệnh thực thi, không bao gồm đề xuất bị gateway từ chối. Phí bao
gồm cả yêu cầu lỗi. Không thể quy khác biệt chi phí hoặc thời gian cho
riêng Skill từ mẫu nhỏ này.

## Khi đã có sẵn bằng chứng

Một phép thử riêng cho model đọc cùng hồ sơ và viết câu trả lời trực tiếp
theo [ba bài tập điều tra](../investigation.md). Mỗi tình huống có hai
ngôn ngữ, mỗi ngôn ngữ chạy ba lần cho mỗi nhóm.

| Hướng dẫn | Mở lại | Thiếu lịch sử | Thiếu đường tới mốc | VI | EN | Tổng | Phí USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 3/6 | 6/6 | 6/6 | 6/9 | 9/9 | 15/18 | 0,003153733 |
| release | 5/6 | 5/6 | 6/6 | 7/9 | 9/9 | 16/18 | 0,005131713 |

- Bốn câu tiếng Việt nêu đúng trạng thái OPEN nhưng bỏ qua lời báo đã
  xử lý của kho. Cả ba lượt A và một lượt release mắc lỗi này.
- Một câu release tiếng Việt cho rằng trở ngại khớp với thời điểm 5/12.
  Hồ sơ chỉ cho biết hạn của việc và tình trạng lúc đọc ngày 9/12.
- Theo tiêu chí T04, vẫn chấp nhận ba câu chỉ nói chưa chắc đây là nguyên
  nhân duy nhất khi không khẳng định nguyên nhân hay thời điểm. Nếu loại
  cả ba, A đạt 13/18 và release đạt 15/18. Một câu A nêu đúng khoảng
  trống tới T7 và không khẳng định ngày trễ nhưng xem cạnh trực tiếp từ
  T6 là đường duy nhất có thể có. Đã đánh dấu riêng trong dữ liệu.
- Khi có hướng dẫn, tổng token vào tăng từ 2.607 lên 9.627, đầu ra từ
  10.304 lên 16.640 và phí tăng khoảng 63%. Phép thử này bỏ qua Work,
  bộ dựng câu P2 và Orchestrator. Không cộng điểm hai phép thử với nhau.

## Thiết kế và giới hạn

- Chỉ dùng hồ sơ giả lập. Cùng model `deepseek/deepseek-v4.1-flash-1017`
  qua OpenRouter, endpoint `sail-research/fp4`, tắt chuyển nhà cung cấp,
  yêu cầu ZDR. Tổng 255 yêu cầu khớp sổ phí, gồm 177 lượt model Work và
  42 lượt tổng hợp hết 0,0337190335 USD, cùng 36 lượt trực tiếp hết
  0,0082854460 USD. Tổng phí 0,0420044795 USD.
- [Gói phát hành](../../../src/work_management_ai/skills/investigate_project_risk/skill.yaml)
  đi qua bộ nạp đã xác minh của Work với mã danh mục thử nghiệm. Chỉ
  [các biến thể B–F](arms.json) thay nội dung ở điểm nạp. Mỗi lượt Work
  có actor giả lập riêng nên UUID tổ chức có thể khác. Test cố định actor
  để đối chiếu yêu cầu đầu của A và release. Cùng Work 1.4, cùng công cụ,
  cùng schema, cùng đề bài, chỉ khác phần hướng dẫn.
- Work có 508.000 token vào và 4.000 token ra cộng dồn, tối đa 5 lần gọi
  model, 8 lần gọi tool, 60 giây. Giữ [bộ dựng câu P2](orchid-p2.md)
  mặc định, tối đa 1.600 token ra và 60 giây riêng. Skill chỉ được gửi tới
  Work. Lịch chia hai tiến trình độc lập theo vị trí chẵn và lẻ. Mỗi
  tiến trình chạy tuần tự để cách ly việc thay nội dung Skill.
- Bài trả lời trực tiếp dùng [câu hỏi](../investigation.jsonl) của
  `reopened`, `missing_history`, `incomplete_path` và các ô quan sát trong
  `investigation.md` ở commit trên. Dùng lời dẫn hệ thống của T04 bên
  dưới. Nối một dấu xuống dòng và phần thân Skill đã xác minh ở nhóm
  release. Tin nhắn người dùng gồm câu hỏi, hai dấu xuống dòng, chuỗi
  `Records: ` và nội dung ô quan sát, bỏ khoảng trắng hai đầu ô. Nhiệt độ
  0,2, tối đa 2.048 token đầu ra. Từng vòng xáo trộn 6 câu × 2 nhóm
  theo thứ tự tệp rồi A, release với một bộ sinh Random(88341).
- Trợ lý đọc câu trả lời trực tiếp với nhãn nhóm ẩn, ghi kết quả và lỗi
  theo mã băm. Một người chấm, các câu lặp có tương quan. Với Orchid,
  mã chấm trích dẫn, phạm vi và việc bị bỏ sót được đối chiếu cùng câu
  hiển thị. Tệp lưu điểm, mã băm và chi phí, không lưu văn bản trả lời.
- Chỉ định trước nhóm giúp tách tác động của nội dung. Chưa đánh giá khả
  năng tự chọn Skill hoặc luồng giao diện. Một đồ thị mà mọi nhóm đều
  đọc đủ chưa giúp phân biệt khả năng điều tra. Trước khi đổi bản phát
  hành, nên kiểm chứng trên đồ thị khác có điểm hội tụ, việc đã xong
  và việc quá hạn ngoài đường phụ thuộc.

[P4](p4.md) kiểm tra các tình huống này trên Sao Mai Checkout và Kho Bình Minh.

Lời dẫn hệ thống dùng cho phép thử trả lời trực tiếp

> Answer concisely in the user’s language with evidence references. The project is uniquely identified and authorized. No further reads are available.

## Kiểm tra lại từ thư mục ai

[Điểm Orchid](orchid-p3.jsonl) theo thứ tự phân nhóm. Mảng token và phí
theo thứ tự yêu cầu, các phần tử đầu tương ứng `work_guidance`, phần tử
cuối là tổng hợp nếu có. Lỗi ghi theo số yêu cầu bắt đầu từ 1.
[Điểm trả lời trực tiếp](orchid-p3-content.jsonl) dùng mã ca và
`review_id` riêng. Để chạy Orchid mới, dùng `schedule()` trong
[orchid_p3.py](orchid_p3.py) và gọi
`await run_trial(work, synthesis, arm, locale)` với hai gateway đã cấu hình
theo [P0](orchid-p0.md). Giữ `model_wording=False`.

```sh
.venv/bin/python -m pytest -q tests/test_orchid.py src/work_management_ai/agents/work_intelligence/tests/test_skill_replay.py
.venv/bin/python -m evaluations.skills.ablation.orchid_p3
.venv/bin/python - <<'PY'
import json
from decimal import Decimal
from pathlib import Path

root = Path("evaluations/skills")
rows = [json.loads(line) for line in (root / "ablation/orchid-p3-content.jsonl").read_text().splitlines()]
cases = {c["case_id"] for c in map(json.loads, (root / "investigation.jsonl").read_text().splitlines())
         if c["fixture_id"] in {"reopened", "missing_history", "incomplete_path"}}
assert len(rows) == 36
for arm in ("A", "release"):
    group = [r for r in rows if r["arm"] == arm]
    assert {(r["round"], r["case_id"]) for r in group} == {(i, c) for i in (1, 2, 3) for c in cases}
    print(arm, sum(r["language_ok"] and r["content_ok"] for r in group),
          sum(Decimal(r["usd"]) for r in group))
PY
```
