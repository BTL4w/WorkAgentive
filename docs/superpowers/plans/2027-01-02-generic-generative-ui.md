# WorkAgentive · Kế hoạch triển khai Generic Generative UI

02/01/2027 · `main` tại `7371137` · [Nghiên cứu và thử nghiệm thư viện](../../research/2027-01-02-generative-ui-oss.md)

**Mục tiêu** là cho Orchestrator chọn cách trình bày phù hợp ngay trong lượt xử lý nghiệp vụ. Người dùng có thể yêu cầu bảng, chỉ số hoặc biểu đồ, đổi thứ tự khối và cột. Ứng dụng kiểm tra các lựa chọn, cấp dữ liệu và giữ quyền điều khiển thao tác. Hai ca đầu là tải công việc của Assignment/Planning và các công việc có bằng chứng từ Work Intelligence.

Đây là kế hoạch đề xuất. Tên file mới, cờ, ngưỡng và trường API mới bên dưới chưa được triển khai. Mỗi mục GUI là một commit dự kiến trên `main`. Tên GUI chỉ dùng trong kế hoạch này. Đường dẫn mã tính từ gốc repo.

## 1. Người dùng sẽ thấy gì

**Mô phỏng tải** · “Cho tôi xem giờ còn trống theo từng người trước, rồi mới đến tổng số người quá tải.”

Giữ nguyên [WorkloadLayout v1](../../workload-layout.md) của T57.11. Trong lần gọi `delegate_agent` hiện có, Orchestrator có thể đề xuất phần trình bày sau.

```json
{"version":"1","blocks":["table","metrics"],"columns":["spare","after"],"group_by":"member"}
```

Với dữ liệu minh họa của phương án đang chọn, React tính giờ còn trống bằng sức chứa trừ số giờ sau điều chỉnh.

| Người và tuần | Còn trống | Sau điều chỉnh |
|---|---:|---:|
| Lan · Tuần 4 | 4 h | 36 h |
| Minh · Tuần 4 | −2 h | 42 h |

Sau bảng là chỉ số quá tải trước và sau, tính trên chính các dòng của phương án. Đổi phương án cập nhật cả bảng và chỉ số. Thứ hạng đề xuất ban đầu, cảnh báo và luồng duyệt được giữ nguyên.

**Công việc** · “Liệt kê việc của tôi, đưa hạn hoàn thành trước trạng thái rồi thống kê theo trạng thái.”

Phần đề xuất `task_layout` mới trong cùng hợp đồng chuyển giao, dành cho Work Intelligence.

```json
{"version":"1","blocks":["table","bars"],"columns":["due_date","status"],"group_by":"status"}
```

| Công việc | Hạn hoàn thành | Trạng thái |
|---|---|---|
| Đồng bộ tồn kho | 31/01/2027 | Đang làm |
| Soát báo cáo | Chưa có hạn | Chưa bắt đầu |

Ngay dưới bảng là số việc theo trạng thái, có nhãn “Trong 2 việc đang hiển thị”. Các hàng trên là dữ liệu giả để mô tả giao diện. Với tập bằng chứng chưa đầy đủ, chỉ thống kê các hàng hiển thị và giữ nguyên thông báo giới hạn nguồn.

## 2. Kiến trúc tối thiểu

```text
Người dùng → Orchestrator chọn mục tiêu và bố cục tùy chọn trong lần gọi hiện có
                ↓
        Runtime kiểm tra hợp đồng và phạm vi agent
                ↓
        Assignment / Planning hoặc Work Intelligence trả kết quả nghiệp vụ
                ↓
        Backend xác minh cùng lượt chạy, quyền hiện tại, phiên bản và nguồn dữ liệu
                ↓
        Snapshot hội thoại gồm câu trả lời, bố cục hợp lệ và dữ liệu được phép
                ↓
        Frontend kiểm tra Zod → adapter → registry React → bảng, chỉ số, biểu đồ
```

- **Agent chọn cách trình bày.** Giữ nguyên luồng trả lời nhanh và bước tổng hợp hiện có khi cần. Chỉ đưa lựa chọn tương ứng vào schema khi có capability phù hợp. Không gửi catalog đầy đủ, dữ liệu bảng lần hai hay cú pháp của thư viện vào prompt. Sở thích trình bày độc lập với `simulation_only`, yêu cầu review và quyền thực thi.
- **Ứng dụng quản lý dữ liệu.** Dùng hai nguồn định kiểu là tải của phương án đang xem và các công việc đã kiểm chứng. Mỗi nguồn khai báo cột, phép tính, khả năng nhóm và khối được phép. Tên cột là enum của từng nguồn. Tên người và tuần hoặc tiêu đề việc luôn hiện. Không cho model truyền giá trị ô, công thức, đường dẫn dữ liệu, mã, URL, lệnh hay định danh để đọc thêm tài nguyên.
- **Frontend kết xuất.** Thử [json-render](https://github.com/vercel-labs/json-render) với một catalog nội bộ gồm `Stack`, `DataTable`, `MetricList`, `BarChart` và các vị trí dành cho component workload. Adapter tạo cây phẳng `root/elements` từ đầu, khóa và thứ tự do ứng dụng sinh theo danh sách đã kiểm tra. Mỗi panel có context dữ liệu riêng. Chỉ dùng props đã chọn tường minh, bỏ mọi khả năng chuyển tiếp spec thô, `on`, `visible`, `repeat`, `$state`, binding hoặc biểu thức. Kiểm tra catalog lần cuối trước khi render.
- **Tương tác thuộc React hiện tại.** So sánh và đề xuất dùng các component do panel truyền vào. Nút duyệt, sửa, cảnh báo, chi tiết thay đổi và kiểm tra quyền nằm ngoài cây sinh động. Không bật action handler, tự truy vấn hoặc thực thi lệnh theo spec. Chọn một phương án chỉ đổi trạng thái hiển thị.
- **Giới hạn đợt đầu.** Bố cục xếp dọc theo thứ tự được chọn. Chưa sinh dashboard lồng nhau, biểu mẫu ghi dữ liệu, HTML/JSX, giao thức stream mới hay agent chuyên vẽ UI. Chưa lưu mặc định cá nhân. Không dự kiến thêm bảng cơ sở dữ liệu.

### Ví dụ chuyển bố cục thành spec nội bộ

Với yêu cầu mô phỏng ở trên, adapter sắp xếp các hàng theo người rồi tạo spec sau trong trình duyệt. `DataTable` và `MetricList` cùng đọc dữ liệu từ phương án đang chọn. Khi đổi phương án, chỉ cần cập nhật nguồn hàng.

```json
{
  "root": "panel",
  "elements": {
    "panel": {"type": "Stack", "props": {}, "children": ["hours", "totals"]},
    "hours": {"type": "DataTable", "props": {"columns": ["spare", "after"]}, "children": []},
    "totals": {"type": "MetricList", "props": {}, "children": []}
  }
}
```

Với phương án json-render, dùng `defineCatalog` để mô tả ba loại component trên, `defineRegistry` để nối với React và `JSONUIProvider` cùng `Renderer` để dựng cây. Spec này chỉ tồn tại trong frontend. Agent vẫn chỉ cần trả về lựa chọn ngắn ở mục 1.

## 3. Kế hoạch theo commit

### GUI.0 · Đo đường cơ sở và kiểm tra định tuyến

- [ ] Đọc [báo cáo T57.11](../../../ai/evaluations/t57/t57-11.md), ghi lại ma trận `ranked`, `visual`, `table`, `timeline` và giao diện cũ. Lưu fixture đã ẩn thông tin cá nhân từ snapshot, kể cả ca một phương án, thiếu layout, layout sai và `DeadlineView`.
- [ ] Kiểm tra các lượt Work Intelligence đã ghi. Đếm bao nhiêu câu trả lời danh sách có `work_evidence` chứa tham chiếu TASK kèm phiên bản, khớp với một lần chạy Work đã hoàn thành. Đưa một ca có nguồn và một ca chỉ có văn bản vào fixture. Nếu luồng thực tế chỉ sinh văn bản, xác định điểm phát hành tham chiếu trong `agents/orchestrator/evaluators/tool_loop.py` trước GUI.5. Không tách hàng từ Markdown.
- [ ] Chạy đối chứng riêng cho ca kết hợp trên cùng dữ liệu, model và cấu hình, có và không có yêu cầu định dạng, tối thiểu ba lượt mỗi nhóm. Ghi `simulation_only`, đường đi, số lần gọi, token, độ trễ và kết quả từng lượt. Tách lỗi proxy, worker và lỗi model, tính cả thất bại.

**Điều kiện đi tiếp.** Báo cáo cũ có 8/8 lượt cuối đạt về UI. Riêng hai lượt kết hợp đều thiếu `simulation_only=true`, trung bình 6 lần gọi so với 4 trước đó, trung vị 31,82 giây so với 17,77 giây. Các câu hỏi khác nhau nên chưa xác định được nguyên nhân. Có thể thử renderer ngoại tuyến ngay. Nếu tái hiện đổi luồng do yêu cầu định dạng, xử lý và đánh giá lại ở commit riêng trước khi mở rộng schema model hoặc bật cho người dùng. Không suy ra chế độ mô phỏng từ layout.

### GUI.1 · Thử json-render trên hai nguồn dữ liệu giả

- [ ] Trong `frontend/src/features/assistant/generative-ui/` thử `catalog.ts`, `registry.tsx`, `renderer.tsx`. So sánh React hiện tại với `@json-render/core` và `@json-render/react` 0.24.0. Dùng cùng bộ component và fixture cho hai phương án. Chỉ cập nhật `frontend/package.json` và `pnpm-lock.yaml` nếu giữ thư viện.
- [ ] Dựng bảng và chỉ số cho cả hai nguồn. Thêm thử một cột hợp lệ của Work. Ghi các file cần sửa, số dòng mã riêng cho từng nguồn, phần kiểm tra bị lặp, JS gzip tăng thêm trong bản build Next.js và thời gian render sau khi đã tải chunk. Đo cùng trình duyệt, cùng máy, tối thiểu 30 lần cho mỗi fixture.
- [ ] Thử cột lạ, prop thừa, đổi thứ tự, `visible`, `on`, thiếu dữ liệu, lỗi component và hai panel cạnh nhau. Kiểm tra không rò trạng thái giữa panel. Mọi lỗi đều có giao diện dự phòng.

**Quyết định giữ hay bỏ.** Đề xuất giới hạn tăng 30 KiB gzip cho chunk tải theo nhu cầu, không tăng JS khởi tạo của chat khi tắt, p95 render sau khi tải tăng tối đa 10 ms. Chỉ giữ thư viện nếu qua các kiểm tra, dùng chung được hai component và giảm mã phải viết hoặc kiểm tra lặp khi thêm nguồn thứ hai so với registry React trực tiếp. Nếu không đạt, commit kết quả đo và dùng registry React gọn sẵn có cho các bước sau. Chỉ duy trì một renderer chung sau thử nghiệm.

### GUI.2 · Tách component dùng chung và adapter workload

- [ ] Tách phần vẽ bảng, danh sách chỉ số và thanh có nhãn từ `frontend/src/features/assistant/blocks/workload-blocks.tsx`. Dùng cấu trúc hàng, cột và giá trị hiển thị có kiểu do adapter tạo. Định dạng ngày, đơn vị giờ, giá trị trống, màu sắc và bản dịch do frontend quyết định.
- [ ] Giữ logic riêng trong `generative-ui/workload.ts`. Bảo toàn cách tính số người quá tải duy nhất và tổng giờ vượt từng dòng. Dùng bản sao khi sắp xếp. Không thay đổi thứ tự phương án từ server. Phân biệt thanh tải trên sức chứa với biểu đồ đếm theo trạng thái.
- [ ] Dùng chung bộ fixture hợp lệ và sai cho [Pydantic](../../../ai/src/work_management_ai/schemas/workload_layout.py) và [Zod](../../../frontend/src/features/assistant/workload-layout.ts). Kiểm tra tối đa 6 khối, không lặp, bắt buộc bảng hoặc thanh, có cột khi và chỉ khi có bảng.

**Đạt khi** các test cũ vẫn qua, thêm được cột vào đúng adapter mà không sửa vòng lặp render. Có ca sức chứa bằng 0, giờ âm ở cột dự phòng, một người nhiều tuần và thứ tự đọc bằng bàn phím.

### GUI.3 · Chuyển T57.11 sang renderer chung sau cờ thử nghiệm

- [ ] Tích hợp tại `blocks/workload-blocks.tsx` và `blocks/workload-panel.tsx`. Giữ nguyên `workload_layout`, `schedule_layout`, dữ liệu và API hiện hành. Giữ quy tắc [present](../../../backend/app/modules/assistant/domain/workload_view.py) loại `DeadlineView` và chỉ cho so sánh, đề xuất khi có nhiều phương án.
- [ ] Cờ frontend đề xuất `generative_ui_workload` mặc định tắt. Khi tắt, bộ kết xuất lỗi hoặc thiếu chunk, quay lại giao diện T57.11. Khi layout sai hoặc thiếu, dùng bố cục mặc định. Đặt ranh giới bắt lỗi quanh phần trình bày, giữ lựa chọn phương án và cảnh báo bên ngoài.
- [ ] Kiểm tra `workload-blocks.test.tsx`, `workload-panel.test.tsx`, `transcript.test.tsx` và Playwright khi mở lại hội thoại. Kiểm tra 390 px, desktop, tiếng Việt/Anh, tiêu đề hàng/cột, bàn phím, văn bản đọc được khi không phân biệt màu.

**Đạt khi** cả bốn ca T57.11 cho đúng thứ tự, số liệu và chức năng như trước. Chọn phương án 2 không thay đề xuất số 1. Mở lại không kích hoạt mô phỏng, gọi model hoặc tạo thẻ duyệt. So sánh số request mạng khi đổi phương án.

### GUI.4 · Thêm đề xuất bố cục cho Work Intelligence

- [ ] Tạo `ai/src/work_management_ai/schemas/task_layout.py` và schema Zod tương ứng. Bản 1 cho phép 1–3 khối khác nhau trong `table`, `metrics`, `bars`. Đợt đầu luôn có bảng. Chọn 1–2 cột bổ sung `due_date`, `status` theo thứ tự. Tiêu đề luôn đứng đầu. Có `bars` thì cần `group_by: "status"`, các trường hợp còn lại bỏ `group_by`. Hai chỉ số đầu tiên là số việc hiển thị và số việc chưa có hạn trong tập đó.
- [ ] Mở `task_layout` tùy chọn trên `DelegateAgentInputV2` và `AgentHandoffV2` trong `ai/src/work_management_ai/{tools/delegation/contracts.py,runtime/contracts.py}`. Lọc schema và kiểm tra lại tại `runtime/delegation.py` theo capability, cờ và target. Đợt đầu chỉ áp dụng cho một lần chuyển giao Work Intelligence đọc danh sách việc. Bỏ phần trình bày sai hoặc mâu thuẫn, giữ kiểm tra nghiêm ngặt với đầu vào nghiệp vụ.
- [ ] Thêm hướng dẫn ngắn vào `agents/orchestrator/prompts/conversation_v1.py` theo cơ chế phiên bản hiện có. Không ép model gọi Work cho câu hỏi có thể trả lời trực tiếp. Không đổi prompt Assignment, thêm bước tổng hợp hay phân loại câu hỏi bằng từ khóa.
- [ ] Lưu lựa chọn hợp lệ trong `agent_runs.version_metadata` qua `backend/app/modules/assistant/adapters/execution_recorder.py`. Giữ riêng `typed_input`, kết quả nghiệp vụ, idempotency và quyền. Không lưu thêm hàng dữ liệu hoặc spec của thư viện trong metadata.

**Đạt khi** replay cũ không thay đổi. Test có và không có yêu cầu định dạng, nhầm agent, sai phiên bản, gửi đồng thời hai layout, trường lạ và yêu cầu ghi. Không tăng số bước model bắt buộc. Chỉ mở cờ với API và worker tương thích.

### GUI.5 · Cấp các hàng công việc đã xác minh trong snapshot

- [ ] [WorkEvidenceResponseBlock](../../../ai/src/work_management_ai/runtime/contracts.py) chỉ có `summary` và tham chiếu. Dùng [bộ xác minh citation](../../../ai/src/work_management_ai/agents/orchestrator/evaluators/tool_loop.py) hiện tại. Giới hạn pilot ở một khối `work_evidence` thuần TASK, tối đa 16 tham chiếu theo giới hạn citation của `ModelFinalBlock`, có phiên bản và khớp duy nhất với một kết quả Work của cùng lượt. Không lấy toàn bộ việc agent đã đọc làm hàng.
- [ ] Trong `backend/app/modules/assistant/`, thêm adapter đọc theo lô và hàm tạo `TaskView` chỉ đọc. Kiểm tra người sở hữu hội thoại, tổ chức, actor, phạm vi dự án và run hoàn thành. Đối chiếu reference ID, resource ID, loại, phiên bản với bằng chứng của run đã lưu. Dùng lại cách [WorkToolExecutor.verify_task_references](../../../backend/app/modules/assistant/adapters/work_tools.py) lấy task theo quyền hiện tại và so phiên bản, fingerprint nếu có. Tận dụng cùng lần đọc để cấp dữ liệu đã xác minh, tránh truy vấn từng hàng. Áp dụng quyền đọc Work của người dùng thông thường.
- [ ] Bổ sung `include_task_view=false` cho `GET /ai/conversations/{conversation_id}` trong `api/routes.py`. Chỉ khi client bật và server cho phép, gắn `MessageResponse.task_view` vào đúng tin có khối bằng chứng. Dùng `exclude_if` khi vắng trường như `workload_layout`. Dữ liệu gồm layout, danh sách hàng theo thứ tự citation với `evidence_id`, `version`, `title`, `status`, `due_date` có thể rỗng và phạm vi `displayed_rows`. Khi có giới hạn nguồn, giữ thông tin đó trong câu trả lời.
- [ ] Mỗi lần mở lại đều kiểm tra quyền và phiên bản. Khi một hàng mất quyền, đã đổi phiên bản, thiếu bằng chứng, sai tổ chức hoặc không xác định được run, bỏ cả view. Giữ quy tắc truy cập hội thoại hiện có. Không ghép dữ liệu hiện tại vào bản trả lời cũ. Không dùng ETag chỉ dựa vào phiên bản hội thoại để bỏ qua xác minh quyền, tránh cache dùng chung cho snapshot có view.

**Đạt khi** test tích hợp bao phủ thu hồi quyền, task bị xóa hoặc đổi hạn, hội thoại khác, nhiều run cùng lượt, dữ liệu phân trang, trùng tham chiếu, thiếu version, nguồn ngoài Work và mở lại. Client cũ nhận đúng JSON trước đây. Hội thoại không yêu cầu view không phát sinh đọc task mới.

### GUI.6 · Hiển thị bảng Work qua cùng registry

- [ ] Trong `frontend/src/features/assistant/`, thêm `includeTaskView` tại `api.ts`, chọn theo cờ ở `assistant-shell.tsx` và bổ sung `task_view` tùy chọn ở `contracts.ts`. Vì `assistantMessageSchema` kiểm tra chặt, chỉ gửi trường mới cho client yêu cầu. Khi view sai, loại riêng view, giữ phần còn lại của tin.
- [ ] Thêm adapter `generative-ui/tasks.ts`. Ghép vào đúng khối tại `transcript.tsx` và `blocks/work-evidence-block.tsx`. Giữ tóm tắt, tham chiếu và cảnh báo. Tránh lặp lại bảng trong phần trả lời. Khi mất quyền hay đổi người dùng, xóa dữ liệu view cũ khỏi trạng thái phía client.
- [ ] Dùng lại bảng, chỉ số và thanh của GUI.2. Hiển thị tiêu đề việc dưới dạng văn bản, kể cả khi chứa Markdown, HTML hay câu lệnh. Dùng định dạng ngày theo locale, giữ ngày lịch khi đổi múi giờ. Mỗi nhóm trạng thái có tên và số lượng bằng chữ.

**Đạt khi** hai nguồn dùng cùng registry và bảng. Thử cả bảng có cột đảo thứ tự, việc chưa có hạn, kết quả rỗng, một phần dữ liệu, đổi ngôn ngữ và mở lại sau thu hồi quyền. Chỉ có văn bản hoặc thiếu liên kết đáng tin thì dùng giao diện bằng chứng hiện tại.

### GUI.7 · Đánh giá và phát hành từng phần

- [ ] So sánh cùng bộ câu hỏi, fixture, model và điều kiện chạy trước và sau thay đổi. Chạy ít nhất ba lượt mỗi ca có model. Bao gồm yêu cầu trình bày rõ, không yêu cầu bố cục, ca mơ hồ cần hỏi lại và ca có hành động cần phê duyệt. Ghi riêng thất bại do hạ tầng. Dùng trace đã ghi cho đánh giá lặp lại khi có thể.
- [ ] Đo tỷ lệ đúng dữ liệu, đúng bố cục, đủ quyền, số lần fallback theo nguyên nhân, gọi model, token, thời gian backend và render. Ghi mã lý do, phiên bản, số khối và số hàng. Tránh ghi tiêu đề, nội dung công việc, hàng dữ liệu hay prompt thô vào telemetry.
- [ ] Mở cho nội bộ theo thứ tự workload rồi Work. Cờ Work tắt cả đề xuất model lẫn cấp `task_view`. Khi rollback, tắt cờ trước, trả snapshot cũ và giữ metadata để đọc tương thích. Thu dọn renderer thử nghiệm sau khi ổn định.

**Điều kiện phát hành đề xuất** là mọi test xác định đều qua, không sai số liệu hoặc lộ dữ liệu, không phát sinh thao tác ghi, không thêm lượt model chuyên dựng UI. Trên từng nhóm câu hỏi, so sánh tỷ lệ hoàn thành, số lần gọi và token với baseline tương ứng. Điều tra mọi tăng số lần gọi hoặc tăng trên 5% token trung bình trước khi mở rộng. Ghi số mẫu và từng lượt nếu mẫu nhỏ. Dừng phát hành nếu còn lỗi định tuyến ở GUI.0, lỗi quyền hoặc mất chức năng duyệt.

## 4. Kiểm chứng khi triển khai

Các lệnh dưới đây dùng script và đường dẫn hiện có. Thêm test mới của từng commit vào nhóm tương ứng. Chạy từ gốc repo, dùng database PostgreSQL thử nghiệm riêng cho integration.

```bash
(
  cd frontend
  pnpm test src/features/assistant
  pnpm typecheck
  pnpm exec eslint src/features/assistant
  pnpm build
)
(
  cd ai
  uv run --locked pytest -q tests/runtime/test_delegate_agent_v2.py \
    tests/runtime/test_workload_layout.py \
    src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py \
    src/work_management_ai/agents/assignment/tests \
    src/work_management_ai/agents/work_intelligence/tests
)
(
  cd backend
  RUN_POSTGRES_INTEGRATION=1 uv run --locked pytest -q \
    tests/test_week_move_approval_integration.py tests/test_load_ranking.py \
    tests/test_assistant_work_tools.py tests/test_work_investigation_integration.py
)
```

Kiểm tra giao diện với `pnpm test:e2e` từ `frontend` và [hướng dẫn T57.11](../../../ai/evaluations/t57/README.md#t5711--kiểm-tra-bố-cục-theo-yêu-cầu). Trước tiên mở lại hội thoại demo từ UUID đầy đủ đã lưu. Ví dụ sau chỉ kiểm tra kết quả đã có.

```bash
cd frontend
TEST_DUE=2027-01-31 TEST_LAYOUT=table node ../ai/evaluations/t57/live.cjs --replay move "$CONVERSATION_ID"
```

Các lượt chạy mới cần dữ liệu demo và cấu hình trong hướng dẫn T57, có gọi model ứng dụng. Đối chiếu bằng [metrics.sql](../../../ai/evaluations/t57/metrics.sql). Giữ cấu hình model ứng dụng tách biệt với đánh giá Work độc lập trên ca giả theo [quy ước đánh giá](../../../ai/evaluations/skills/README.md).

## 5. Sau khi chứng minh được khả năng dùng chung

Ưu tiên yêu cầu tiếp nối như “giữ những việc đó, đổi sang biểu đồ”. Khi triển khai, chỉ dùng tham chiếu do runtime cấp đến view trước, kiểm tra lại quyền và phiên bản, rồi đổi bố cục trên cùng nguồn hợp lệ. Nếu dữ liệu thay đổi, báo cần cập nhật. Chỉ mở rộng sang Risk, Reporting hoặc bố cục nhiều cột khi đã có ca sử dụng và phép đo cụ thể.
