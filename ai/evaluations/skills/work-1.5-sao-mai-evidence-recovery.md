# Sao Mai Checkout · Khôi phục bằng chứng khi thiếu trang

## Điều kiện trả kết quả

Trong [lượt 0ef1e34f](work-1.5-sao-mai-live-5f77272.md), truy vấn đồ thị
toàn dự án đã hết trang, truy vấn theo công việc vẫn còn trang 2. Nhật ký cũ
không xác nhận được điều kiện nào đã gây lỗi. Bài kiểm thử
`test_partial_graph_after_complete_project_read` dựng lại trường hợp mô hình
khai báo cần cả hai nguồn và yêu cầu kết quả đầy đủ.

Work 1.5.0 vẫn cho mô hình cơ hội sửa quyết định trong hạn mức hiện có.
Nếu mô hình sửa được, kết quả đầy đủ giữ mã `WORK_INVESTIGATION_VERIFIED`.
Nếu vẫn thiếu trang, chạm giới hạn độ sâu hoặc giới hạn phân trang, Work
có thể trả `WORK_VERIFIED_EVIDENCE_ONLY` khi đáp ứng các điều kiện sau.

- Các trang đều xác định được duy nhất phạm vi đọc. Một công cụ khác trong
  các nguồn yêu cầu đã đọc đủ và có bản ghi.
- Work kiểm tra lại quyền, tham chiếu và dữ liệu rủi ro trước khi trả kết quả.
- Chỉ chuyển bản ghi quan sát được, tham chiếu và giới hạn phạm vi. Danh sách
  kết luận của Work để trống. `read_coverage` cho biết trang tiếp theo, số bản
  ghi hiển thị và số bản ghi bị lược. Trạng thái COMPLETED khi đó chỉ xác nhận
  việc chuyển bằng chứng, không xác nhận đã điều tra đầy đủ.

Sau lượt `456c1868`, bổ sung trường hợp khai báo một nguồn chưa xác minh.
Work loại bỏ khai báo này. Nếu mọi trang quan sát được đều đầy đủ và truy vấn
phụ thuộc toàn dự án đã trả quan hệ cùng các đầu mút, Work vẫn chuyển bằng
chứng với giới hạn rõ ràng. Chỉ có danh sách việc hoặc đồ thị còn thiếu trang
thì không đủ để phục hồi trong trường hợp khai báo nguồn sai.

Không khôi phục khi thiếu trang trước, kết quả mơ hồ, thay đổi quyền hoặc
hết ngân sách. Giữ nguyên giới hạn số lượt gọi.

## Tra cứu nguyên nhân

Trong PostgreSQL, dùng mã tổ chức và lượt điều phối được phép tra cứu.
Mã chẩn đoán nằm ở kết quả xác minh `work_grounding` của lượt Work.
Khi có nhiều khoảng trống, mã chỉ ra điều kiện đầu tiên chặn kết quả đầy đủ.

```sql
SELECT id, status, stop_reason, v->'safe_codes' AS safe_codes
FROM agent_runs
CROSS JOIN LATERAL jsonb_array_elements(typed_output->'verifier_results') AS v
WHERE organization_id = :'organization_id'::uuid
  AND orchestration_run_id = :'run_id'::uuid
  AND agent_id = 'work_intelligence'
  AND v->>'verifier_id' = 'work_grounding';
```

| Mã | Diễn giải |
|---|---|
| WORK_NO_SOURCES | Quyết định không khai báo nguồn. |
| WORK_SOURCE_UNVERIFIED | Nguồn đã khai báo trong danh mục nhưng chưa đọc thành công với phạm vi duy nhất. |
| WORK_SOURCE_UNKNOWN | Có tên nguồn nằm ngoài danh mục của Work. |
| WORK_NO_OBSERVATIONS | Không có bản ghi hoặc thông tin trang để đối chiếu. |
| WORK_SOURCE_AMBIGUOUS, WORK_SOURCE_NOT_FOUND | Trang có nhiều kết quả khớp hoặc không xác định được đối tượng. |
| WORK_PAGE_CHAIN_GAP | Trang không có trang trước hợp lệ với cùng bộ lọc. |
| WORK_UNREAD_PAGE | Trang tiếp theo chưa được đọc với cùng bộ lọc. |
| WORK_DEPTH_LIMIT, WORK_PAGE_LIMIT | Đã chạm giới hạn độ sâu hoặc phân trang. |

Lỗi phạm vi trang có thêm mã công cụ, ví dụ `WORK_READ_DEPENDENCY_GRAPH`.
Không đưa tên nguồn do mô hình tự khai báo hay giá trị bộ lọc vào mã chẩn đoán.

## Chạy live ngày 21/12/2026

Trên nền `e65ab56`, dùng lại các câu hỏi Sao Mai Checkout, API ASGI, worker,
OpenRouter và manager demo trên bản sao PostgreSQL riêng. Mỗi lượt dùng hội
thoại mới. Giờ báo cáo là UTC. Đối chiếu câu trả lời với 10 việc và 11 quan hệ
trong dự án. Hai đợt dùng mã khác nhau nên không gộp thành tỷ lệ đạt.

### Đợt 1 · Chẩn đoán và phục hồi khi thiếu trang

| Run | Giây | Gọi model | Token vào | Token ra | USD |
|---|---:|---:|---:|---:|---:|
| 72835c14 | 55,61 | 7 | 60462 | 4510 | 0,0033963852 |
| 1e3dae27 | 46,04 | 8 | 80327 | 6155 | 0,0058155144 |
| eb75559d | 37,6 | 6 | 55616 | 4903 | 0,0044329740 |
| 4d2e53e7 | 41,98 | 11 | 62786 | 4293 | 0,0043646985 |
| 456c1868 | 49,06 | 10 | 85079 | 7443 | 0,0052298259 |
| 47b9a5ca | 56,01 | 10 | 89036 | 8742 | 0,0070404846 |
| 45484e42 | 38,36 | 6 | 54495 | 4996 | 0,0036710880 |
| b8de26b0 | 36,05 | 7 | 59491 | 5115 | 0,0034904952 |
| 7c0376a1 | 33,61 | 7 | 39924 | 4087 | 0,0027306852 |

72 lần gọi model, 0,0401721510 USD. Không có khoản chờ đối soát.

- Sáu lượt phân tích toàn dự án đều có dữ liệu phụ thuộc và blocker. Lượt
  `72835c14` và `45484e42` gọi nhầm tổng số việc phía sau là số việc gián tiếp.
  Lượt `eb75559d` nói sai rằng mọi đường qua callback. Đây là các lỗi diễn giải
  cần đánh giá riêng.
- Lượt `4d2e53e7` xác nhận cả 10 việc đã phân công và đánh giá sandbox hết
  hiệu lực. Lượt `7c0376a1` bị ngắt ở Orchestrator khi ngân sách đo thử
  không đủ giữ chỗ cho lần gọi tiếp theo. Work đã hoàn thành. Không tính
  lượt này là câu trả lời thành công.
- Ở `456c1868`, cả 7 lần đọc thành công, gồm cả hai trang đồ thị theo công
  việc. Work báo `WORK_SOURCE_UNVERIFIED` (bản đầu chưa phân biệt nguồn ngoài
  danh mục). Lần giao lại dừng với `TOOL_BATCH` vì cần 3 lượt nhưng còn 2.
  Trợ lý không trả lời được câu hỏi về callback. Đây là lý do bổ sung phục
  hồi từ đồ thị toàn dự án và tách riêng mã `WORK_SOURCE_UNKNOWN`.

### Đợt 2 · Bổ sung phục hồi khi khai báo sai nguồn

Chạy lại câu hỏi về callback, đường găng và giả lập ba lần. Lượt thứ hai
trong bảng kiểm tra lại phân công và điểm rủi ro. Giữ nguyên hạn mức agent.

| Run | Giây | Gọi model | Token vào | Token ra | USD |
|---|---:|---:|---:|---:|---:|
| a1fc3e38 | 46,95 | 7 | 61255 | 6872 | 0,0046136427 |
| 97d89357 | 40,8 | 11 | 66571 | 3786 | 0,0034443771 |
| f48f4c44 | 54,7 | 10 | 85171 | 9521 | 0,0065044755 |
| 983f1a0a | 44,32 | 8 | 72409 | 6653 | 0,0045643851 |

36 lần gọi model, 0,0191268804 USD. Không có khoản chờ đối soát.

- Cả ba câu trả lời về callback nhận diện đường qua giả lập, phân biệt chuỗi
  dài nhất với đường găng theo lịch và nêu rõ giả lập không đáp ứng yêu cầu
  giao dịch sandbox. Lượt `97d89357` xác nhận đủ 10 việc đã phân công và điểm
  lưu hết hiệu lực.
- Ở `f48f4c44`, lần giao bổ sung yêu cầu 4 công cụ khi còn 3 nên dừng với
  `TOOL_BATCH`. Trợ lý dùng dữ liệu của lần giao đầu, nhưng nói sai rằng mọi
  đường phải đi qua cả hai tiền nhiệm trực tiếp của nghiệm thu. Hai đầu vào
  đều cần để hoàn thành, mỗi đường chỉ đi qua một trong hai.
- Ở `983f1a0a`, Work báo `WORK_SOURCE_UNKNOWN` và trả
  `WORK_VERIFIED_EVIDENCE_ONLY`. PostgreSQL ghi nhận 24 bản ghi, 0 kết luận
  của Work và hai giới hạn phạm vi. Orchestrator dùng được dữ liệu để trả
  lời cả ba phần. Đây là một lần phục hồi live, chưa đủ để ước lượng độ ổn định.
  Trường hợp thiếu trang được kiểm chứng bằng kiểm thử xác định.
- Cả hai đợt dùng 108 lần gọi model, tổng chi phí 0,0592990314 USD.
  Trên bản cuối, 1.872 kiểm thử AI đạt khi loại nhóm `live_provider` (17 bài).
  Pyright và Ruff đạt. Không đổi phiên bản manifest hay giới hạn runtime.
