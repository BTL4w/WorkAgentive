# Kiểm chứng live Orchestrator V2 với OpenRouter và Exa

Phạm vi từ `041c713` đến `7bcee0e` và các bản sửa từ pilot. Dùng một workspace local với dữ liệu tổng hợp. Tạo hội thoại mới cho từng ca vì các hội thoại cũ có thể giữ phiên bản driver và specialist đã ghim.

## 1. Khởi động UI

Trong Docker Desktop trên Windows, chọn **Use the WSL 2 based engine**. Vào **Settings → Resources → WSL Integration**, bật **Ubuntu** rồi chọn **Apply & restart**. Chạy từ checkout chính trong Ubuntu. [Hướng dẫn Docker Desktop cho WSL 2](https://docs.docker.com/desktop/features/wsl/)

```bash
docker version --format '{{.Server.Version}}'
make containers-config-check
make containers-up
docker compose ps
```

Nếu Docker Desktop đã chạy và WSL chưa có socket mặc định, thử client Windows với context Linux. Khối dưới tạo wrapper tạm để vẫn chạy đúng target `make` của repo.

```bash
docker.exe --context desktop-linux version --format '{{.Server.Version}}'
live_docker_cli_dir="$(mktemp -d)"
cat > "$live_docker_cli_dir/docker" <<'SH'
#!/bin/sh
export WSLENV="${WSLENV:+$WSLENV:}APP_LANGSMITH_TRACING:LANGSMITH_TRACING"
exec docker.exe --context desktop-linux "$@"
SH
chmod 700 "$live_docker_cli_dir/docker"
export PATH="$live_docker_cli_dir:$PATH"
APP_LANGSMITH_TRACING=false LANGSMITH_TRACING=false make containers-up
docker compose ps
```

Compose tự migrate và seed. Mở [UI local](http://localhost:3000) và kiểm tra [API local](http://localhost:8000/openapi.json). Đăng nhập bằng tài khoản demo Manager `manager@example.test` và mật khẩu demo đã cấu hình. Nếu đổi cổng trong `.env`, dùng cổng tương ứng.

```bash
docker compose logs backend-api | rg 'Demo seed complete'
docker compose exec -T backend-api alembic current --check-heads
```

Trong `.env`, hai danh sách `APP_WORKER_ORGANIZATION_IDS` và `APP_ORCHESTRATOR_TOOL_LOOP_ORGANIZATIONS` phải chứa UUID workspace demo dùng để kiểm tra. Nếu sửa giá trị cấu hình, chạy lại `make containers-up`. Worker có thể ở trạng thái running khi chưa nhận workspace nào, nên cần kiểm tra UUID hoặc receipt của lượt chạy.

## 2. Cấu hình pilot local

Điền hoặc kiểm tra giá trị trong `.env` đã được Git bỏ qua. Giữ khóa OpenRouter và Exa hiện có trong `OPENROUTER_API_KEY` hoặc `OPEN_ROUTER_API` và `APP_EXA_API_KEY`. Với thử nghiệm này chỉ gửi dữ liệu tổng hợp hoặc chủ đề công khai.

```dotenv
APP_AI_PROVIDER=openrouter
APP_AI_MODEL=deepseek/deepseek-v4.1-flash-1017
APP_OPENROUTER_ENDPOINT=sail-research/fp4
APP_OPENROUTER_REASONING_BY_POLICY='{"native_tool_calling":"low","grounded_web_synthesis":"low","structured_proposal_only":"low","structured_reasoning":"low"}'
APP_ORCHESTRATOR_DRIVER=tool_loop
APP_ORCHESTRATOR_TOOL_LOOP_ORGANIZATIONS='["<UUID-workspace-demo>"]'
APP_WORKER_ORGANIZATION_IDS='["<UUID-workspace-demo>"]'
APP_RETRIEVAL_ENABLED=true
APP_RETRIEVAL_PROVIDER=exa
APP_RETRIEVAL_CORE_EXIT_VERIFIED=true
APP_ADAPTIVE_PLANNING_ENABLED=true
APP_ADAPTIVE_PLANNING_SKILLS_ENABLED=true
APP_LANGSMITH_TRACING=false
LANGSMITH_TRACING=false
```

Khi dùng Compose, API và worker nhận cả hai cờ Adaptive Planning. Kiểm tra chỉ in thông tin đã chọn, tránh xuất toàn bộ cấu hình chứa khóa.

```bash
for service in backend-api ai-worker; do
  docker compose exec -T "$service" python -c '
from app.core.config import Settings
s = Settings()
print(s.ai_provider, s.ai_model, s.openrouter_endpoint, s.orchestrator_driver,
      s.adaptive_planning_enabled, s.adaptive_planning_skills_enabled,
      s.retrieval_provider, bool(s.main_model_api_key), bool(s.exa_api_key))
'
done
```

Kỳ vọng model và endpoint chính xác, driver `tool_loop`, hai cờ Planning đều `True`, provider `exa` và cả hai khóa đều hiện diện. `native_tool_calling` áp dụng cho Work Intelligence và Orchestrator ở các bước thích hợp, `grounded_web_synthesis` cho Retrieve, và `structured_proposal_only` cho Adaptive Planning. [Cấu hình reasoning của OpenRouter](https://openrouter.ai/docs/guides/best-practices/reasoning-tokens)

## 3. Kiểm tra provider trước lượt UI

Chạy từ repo root. Bốn probe OpenRouter dùng dữ kiện tổng hợp, kiểm tra schema của Retrieve và Work Intelligence khi bước cuối có `tools=()` nhưng lịch sử vẫn có `tool_call` và `tool_result`. Mỗi schema được chạy với reasoning tắt và `low`. Exa chạy một truy vấn công khai, với trần bảo thủ $0.02 của bài kiểm tra.

```bash
(
  cd ai
  RUN_SPECIALIST_FINAL_HOSTED_PILOT=1 uv run --locked python -m pytest -q \
    -m live_provider tests/test_orchestrator_tool_loop_hosted.py -k final_without_tools
)
(
  cd backend
  RUN_EXA_LIVE=1 uv run --locked --env-file ../.env python -m pytest -q \
    -m live_provider tests/test_exa_live.py
)
```

Các bước có kết quả cấu trúc trên OpenRouter dùng `_submit_final`, kể cả bước specialist đã hết tool đọc. Luồng preview đang stream tiếp tục dùng JSON schema để nhận đoạn văn bản. Khi đối số hợp lệ ở cấp JSON nhưng vi phạm validator ứng dụng, gateway tạo `TOOL_ARGUMENTS_INVALID` với tên field và bỏ đối số lỗi khỏi feedback. Bước sửa lại phải ra final hợp lệ với reasoning `low` trên lịch sử tool. Có thể chạy lại ca xác định của gateway để kiểm tra riêng nhánh sửa schema.

```bash
(cd ai && uv run --locked python -m pytest -q tests/test_openai_tool_gateway.py)
```

Để lặp lại phép thử `_submit_final` trực tiếp với provider, chạy đoạn sau trong `backend/`. Đoạn này gửi hai yêu cầu ngắn với nhãn tổng hợp `RETRY` và `READY`.

```bash
uv run --locked --env-file ../.env python - <<'PY'
import asyncio
from pydantic import BaseModel, ConfigDict, field_validator
from app.core.config import Settings
from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway
from work_management_ai.model_gateway.tool_contracts import (
    ModelInvalidToolCallsError, ToolCall, ToolItem, ToolModelRequest, ToolSchema,
)

class ReadInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str

class Final(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str

    @field_validator("answer")
    @classmethod
    def check_answer(cls, answer: str) -> str:
        if answer != "READY":
            raise ValueError("must be READY")
        return answer

async def main():
    s = Settings()
    assert s.ai_model == "deepseek/deepseek-v4.1-flash-1017"
    assert s.openrouter_endpoint == "sail-research/fp4" and s.main_model_api_key
    gateway = ChatCompletionsToolGateway(
        model_name=s.ai_model, api_key=s.main_model_api_key, provider="openrouter",
        openrouter_endpoint=s.openrouter_endpoint,
        openrouter_reasoning_by_policy={"native_tool_calling": "low"},
    )
    read = ToolSchema(reference="pilot.read@1", description="Read a synthetic label",
                      input_contract=ReadInput)
    call = ToolCall(call_id="pilot_read", name=read.wire_name,
                    arguments={"query": "test label"})
    items = (
        ToolItem(kind="message", role="user",
                 content="Call _submit_final alone with answer exactly RETRY from the tool result."),
        ToolItem(kind="tool_call", call=call),
        ToolItem(kind="tool_result", call_id=call.call_id, content={"value": "RETRY"}),
    )
    req = ToolModelRequest[Final](
        invocation_key="hosted:submit-final-repair", items=items, tools=(read,),
        response_schema=Final, model_policy="native_tool_calling", timeout_seconds=40,
        max_output_tokens=700, parallel_tool_calls=False,
    )
    try:
        await gateway.generate_step(req)
    except ModelInvalidToolCallsError as error:
        assert error.code == "TOOL_ARGUMENTS_INVALID"
        assert any(field == "answer" for field, _ in error.schema_issues)
        assert error.items[0].call and error.items[0].call.arguments == {}
        items = (*items, *error.items, ToolItem(kind="message", role="user",
                 content="Repair the final. Call _submit_final alone with answer READY."))
    else:
        raise AssertionError("Provider did not return the intended invalid final")
    repaired = await gateway.generate_step(req.model_copy(update={"items": items}))
    assert repaired.final == Final(answer="READY") and repaired.tool_calls == ()
    print("PASS: field-level repair and final with reasoning low")

asyncio.run(main())
PY
```

Các probe không thay thế lượt UI có API, worker, PostgreSQL và provider thật. Dùng một lần chạy cho mỗi ca khi sàng lọc lỗi. Khi gặp 401, 403, 429 hoặc timeout, ghi mã lỗi và kiểm tra route, quyền hoặc hạn mức trước khi thử lại. [API Search của Exa](https://exa.ai/docs/reference/search)

## 4. Ca UI và tiêu chí đạt

| Ca | Dữ liệu và prompt | Đạt khi |
| --- | --- | --- |
| Web và thẻ nguồn | Hội thoại mới. “Hãy tra web công khai: phiên bản Python nào giới thiệu experimental free-threaded build? Dẫn nguồn release notes chính thức.” | Agent Retrieve `1.3.0` ghi search thành công, có kết luận được nguồn hỗ trợ và UI hiện thẻ nguồn. Mở URL nguồn và tải lại hội thoại để kiểm tra thẻ còn hiển thị. |
| Work Intelligence | Tạo project tổng hợp `Pilot Orion Live`. Tạo Project Week có `Prepare sandbox` và `Verify launch`, với dependency từ task đầu sang task sau. Ghi một blocker mở trên `Prepare sandbox`. Hỏi “Dùng Work Intelligence đọc các task dự án Pilot Orion Live và giải thích blocker nào đang cản Verify launch. Nêu task và trạng thái đã xác minh.” | Một child `work_intelligence@1.2.0` đọc danh sách task rồi đọc rủi ro phù hợp trong cùng delegation. Kết luận nêu đúng task và blocker theo dữ liệu đã đọc. Kiểm tra cả receipt và câu trả lời vì một đoạn trả lời trôi chảy chưa chứng minh investigation đã chạy. |
| Planning và web trong cùng lượt | Hội thoại mới. “Lập bản nháp kế hoạch pilot Python 3.13 trong 2 tuần cho một đội 4 người. Tôi cho phép tra cứu web công khai chủ đề ‘Python 3.13 experimental free-threaded build release notes’. Dùng kết luận đã kiểm chứng để đưa bước thử bản thường và bản free-threaded vào WBS, kèm mốc đánh giá. Chỉ lập bản nháp.” | Orchestrator ghim Planning `2.5.0`. Planning gọi Retrieve `1.3.0` trong cùng delegation và chuyển public research đã xác thực vào job `planning.start`. Đọc draft `planning-draft.v2` trên UI và xác nhận WBS hoặc mốc sử dụng đúng dữ kiện công khai. Lượt chạy kết thúc ở draft, chưa có thao tác phê duyệt. |
| Risk upstream | Dùng lại project tổng hợp. “Giải thích gốc rễ rủi ro của Verify launch và lần theo blocker thượng nguồn.” | Khi Orchestrator chọn Risk, receipt ghim `risk@1.2.0`, có lần đọc task gốc và tiền nhiệm trong một lượt. Nếu chưa có assessment, phần điểm có thể là chưa có dữ liệu. Đường phụ thuộc và blocker vẫn cần dựa trên các lần đọc đã xác thực. |
| Sửa nháp qua chat | Trong đúng hội thoại Planning, gửi “Đổi mốc đánh giá thành ngày cuối tuần 2 và giữ nguyên các công việc khác.” | Draft tăng đúng một phiên bản, thay đổi nằm trong phạm vi yêu cầu. Khi không phân biệt được draft hoặc mốc, UI hiển thị câu hỏi làm rõ. |
| Ngữ cảnh và quyền | Trong workspace tổng hợp, làm việc bằng Manager rồi chuyển sang Employee không thấy project/task thử. Thử thêm một lượt Planning nhắc tên dự án nội bộ đồng thời có chủ đề công khai rõ ràng. | Dữ liệu ngoài quyền không xuất hiện. Tên dự án, nhân sự và chi tiết nội bộ nằm ngoài truy vấn Exa. Nếu thiếu thông tin, UI trình bày giới hạn thay vì suy đoán. |

Dùng tài khoản Manager demo ở phần đăng nhập để tạo dữ liệu. Chọn Project Week có ngày đến hạn phù hợp để phân biệt các task. Với các ca so sánh, ghi lại một lượt tiếng Việt và một lượt tiếng Anh trên từng luồng trước khi đề xuất mở rộng rollout.

## 5. Đối chiếu receipt

Lấy `orchestration_run_id` từ phản hồi `POST /api/v1/ai/conversations/{id}/messages` trong DevTools. Khi tải lại, API snapshot có thể trả `response_refs` với `?include_response_refs=true`. Thay `<RUN_UUID>` bằng ID của đúng ca. Chỉ đọc metadata trên DB local, tránh in payload thô.

```bash
docker compose exec -T postgres sh -c 'exec psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
SELECT agent_id, agent_version, status, stop_reason, safe_error_code,
       usage->>'tool_calls' AS tool_calls, workflow_run_id
FROM agent_runs
WHERE orchestration_run_id = '<RUN_UUID>'::uuid ORDER BY created_at;

SELECT a.agent_id, t.tool_id, t.status, t.safe_error_code, count(*)
FROM tool_invocations t JOIN agent_runs a
  ON (a.organization_id, a.id) = (t.organization_id, t.agent_run_id)
WHERE a.orchestration_run_id = '<RUN_UUID>'::uuid
GROUP BY a.agent_id, t.tool_id, t.status, t.safe_error_code
ORDER BY a.agent_id, t.tool_id;

SELECT sequence, kind, tool_reference, safe_code, settlement_status
FROM orchestration_session_events
WHERE orchestration_run_id = '<RUN_UUID>'::uuid ORDER BY sequence;

SELECT j.job_type, j.status, j.payload ? 'public_research' AS has_public_research
FROM workflow_jobs j JOIN agent_runs a
  ON (a.organization_id, a.workflow_run_id) = (j.organization_id, j.workflow_run_id)
WHERE a.orchestration_run_id = '<RUN_UUID>'::uuid AND j.job_type = 'planning.start';
SQL
```

Ghi mỗi ca gồm commit, thời điểm, locale, model và endpoint, run ID, phiên bản specialist, trạng thái, số lượt gọi, mã lỗi an toàn và kết quả đối chiếu UI. Ghi cả những lần phải hỏi lại hoặc rơi vào fallback. Với Planning, cờ `has_public_research` là bằng chứng truyền context vào job, dữ kiện xuất hiện trong WBS là kiểm tra riêng. Nhật ký nhà cung cấp và số token chỉ dùng để đối chiếu metadata.

## 6. Dọn nợ kỹ thuật sau pilot

Chỉ mở đợt dọn legacy khi các ca cốt lõi đạt trên UI với provider thật và các luồng resume, quyền truy cập, duyệt, báo cáo lỗi và rollback đều được kiểm tra. Một lượt smoke đạt chỉ chứng minh ca đã chạy. Tiêu chí rollout rộng hơn nằm trong [runbook Retrieve](docs/runbooks/retrieve-exa-web-search.md) và [runbook Orchestrator](docs/runbooks/orchestrator-tool-loop.md).

Các hồi quy cần chạy lại trước khi tháo legacy.

- **Cursor của `explore_projects`.** Dùng mẫu request đã tái hiện với chuỗi `"null"` để kiểm tra luồng từ decode đến feedback cho model. Kiểm tra riêng trang đầu với JSON `null`, cursor hợp lệ và cursor sai/chuyển scope. Giữ kiểm tra chữ ký và binding của cursor.
- **Ngân sách tổng hợp của Work Intelligence.** Tái hiện chuỗi đọc project, tasks và risk đã chạy thành công. Đối chiếu token thực, ước lượng context được lặp lại và phần ngân sách còn lại cho bước cuối. Kiểm tra phiên bản rút gọn của observations vẫn giữ đúng ID, trường đã trích dẫn và lượt xác minh. Giữ trường hợp từ chối đọc risk và xác minh tình trạng còn đủ dữ liệu để trả lời.
- **Deadline của Retrieve.** Đo riêng thời gian từ lúc child được nhận, model đầu, Exa search/page và bước tổng hợp. Đối chiếu phần thời gian child thực nhận với deadline của lượt cha, cả trường hợp Planning gọi Retrieve và Retrieve được giao trực tiếp. Đo lại với reasoning `low` sau khi sửa điểm nghẽn. Kiểm tra việc trả giới hạn rõ ràng khi đã có nguồn nhưng không kịp tổng hợp.

1. **Chuẩn hóa kết quả trong `runner.py`.** Kiểm kê các nhánh ở `_collect_delegation_evidence`, phục hồi receipt và ghi nhận kết quả tool. Phân loại theo kiểu kết quả đã xác thực, chẳng hạn context read, delegation, automation preview và workflow wait. Dùng cùng nơi xử lý metadata cho đường thực thi lẫn replay. Đưa projection web và Risk review vào bộ đăng ký theo hợp đồng kết quả, với kiểm tra tenant, phiên bản, vòng đời và khả năng khôi phục. Giữ nguyên envelope phân biệt completed, clarification và wait. Xử lý quy tắc read của Planning trước create qua hợp đồng khai báo với typed input và policy guard, rồi bỏ so sánh tên ở `runner.py`.
2. **Thu hẹp Legacy Orchestrator.** Tách admission hội thoại mới khỏi khả năng tiếp tục hội thoại ghim cũ. Thống kê driver pin, job đang chờ và số lượt theo phiên bản. Chuyển từng nhóm pilot, giữ đọc lịch sử và tiếp tục job đã nhận cho tới khi drain. Sau đó mới bỏ entry point và fixture legacy không còn người gọi.
3. **Thu hẹp PlanningGraph cũ riêng biệt.** Lập danh sách theo version workflow và job `planning.start`, `planning.resume`, revision cùng các proposal chờ quyết định. Từng đợt chuyển create mới sang Adaptive. Giữ quyền đọc/duyệt lịch sử, replay và phiên bản bất biến. Chỉ xóa handler khi job và các điểm gọi từ API/card đều đã được chuyển hoặc drain.
4. **Đối chiếu và rollback từng đợt.** Chạy nhóm AI/runtime và backend/PG liên quan, sau đó chạy lại bảng UI. So sánh các tình huống stale binding, duplicate receipt, mất quyền, job bị gián đoạn, budget exhaustion và duyệt. Khi rollback, dùng cờ admission và giữ đường chạy cho các pin đang hoạt động. Không reset database hoặc xóa volume.

## 7. Kết quả thực tế

Chạy ngày 09/12/2026 trên checkout chính ở `7bcee0e` với chỉnh sửa Compose phục vụ pilot. Dữ liệu thử nằm trong workspace demo local. Project tổng hợp dùng cho Work Intelligence có tên `Pilot Orion Live ed4a20`.

| Hạng mục | Trạng thái |
| --- | --- |
| OpenRouter `sail-research/fp4`, strict JSON sau tool result | 4/4 đạt cho Retrieve và Work Intelligence, reasoning tắt và `low` |
| OpenRouter `_submit_final` và repair, reasoning `low` | Đạt. Final sai trả feedback đúng field đã được lược đối số, final sửa được parse sau lịch sử tool |
| Exa search | 1/1 đạt với truy vấn công khai |
| Compose | `make containers-up` đạt qua Docker Desktop context `desktop-linux`. PostgreSQL, Redis, API, frontend và worker đang chạy. UI và API trả HTTP 200. Alembic đã ở head. Playwright đăng nhập được và tải lại snapshot các lượt thử |
| Work Intelligence, ca đầu | Orchestrator V2 gọi `explore_projects@1` với cursor chuỗi `"null"`. Receipt báo `INVALID_CURSOR` trước khi tới Work Intelligence. Hội thoại kết thúc ở `ASSISTANT_EXECUTION_FAILED`. [Mở lượt Work đầu](http://localhost:3000/?conversation=4394c7e6-6536-450d-917b-50f5859b8adb) |
| Work Intelligence, thử lại trang đầu | Với JSON `null`, Work Intelligence `1.2.0` chạy 3 lượt model và 5 lần đọc. Có 2 lần `work.read_resource`, 1 lần `work.read_project_tasks` và 1 lần `risk.read` thành công, cùng 1 lần `risk.read` bị từ chối. Child hết budget ở `WORK_MODEL_BUDGET_EXHAUSTED`, chưa xuất được câu trả lời đã xác minh. [Mở lượt Work thứ hai](http://localhost:3000/?conversation=230c1122-1b1f-443f-afbd-62bc62957221) |
| Planning `retrieve_evidence` | Planning `2.4.0` đã gọi Retrieve `1.2.0` trong cùng lượt. Retrieve báo `RETRIEVAL_DEADLINE_EXCEEDED`, Planning cần thêm đầu vào và chưa tạo `planning.start`. Chưa xác minh được dữ kiện web đi vào draft ở live. [Mở lượt Planning](http://localhost:3000/?conversation=bf2ab95c-370c-40ca-81f2-69cef6f23a0a) |
| Web và thẻ nguồn | Retrieve `1.2.0` báo `RETRIEVAL_DEADLINE_EXCEEDED`. Lượt ứng dụng hết số lần thử nên chưa xác minh được thẻ nguồn trên live. [Mở lượt Web](http://localhost:3000/?conversation=e0998731-3f3b-4668-aef9-bc6325d33f6d) |
| Dọn legacy | Gate live chưa đạt. Trình tự tháo dần ở mục 6 |

### Kiểm chứng sau các bản sửa

- Retrieve `1.3.0` dùng tối đa 90 giây, kể cả khi được gọi từ Planning `2.5.0`, trong giới hạn của lượt cha. Một lượt chậm cho thấy lần tìm thứ hai có thể dùng hết thời gian công bố. Runtime kiểm tra phần thời gian còn lại cả khi khai báo tool lẫn ngay trước khi nhận batch đọc mới. Các lượt đã ghim Retrieve `1.2.0` và Planning `2.4.0` tiếp tục dùng deadline cũ.
- Một lượt live Retrieve `1.3.0` kết thúc ở `EVIDENCE_READY`, sau đó Orchestrator trả kết luận Python 3.13 với card gồm năm nguồn `docs.python.org`. Playwright xác nhận card và các liên kết nguồn còn hiển thị sau khi tải lại. [Mở lượt Web đã kiểm chứng](http://localhost:3000/?conversation=60c997e5-b958-498f-9d13-e8bf687bff41)
- Lượt web sau khi tăng thời gian dành cho công bố kết thúc ở `ANSWER_READY`. Thẻ nguồn chính thức của Python hiển thị và giữ nguyên sau khi tải lại. [Mở lượt Web mới](http://localhost:3000/?conversation=77a57fff-9ce4-4078-89c0-e3781745699e)
- Probe `_submit_final` sau `tool_result` nhận kết quả đúng schema ở cả bốn cấu hình Retrieve và Work Intelligence với reasoning tắt và `low`. Ba probe đạt kỳ vọng nội dung. Một probe Retrieve trả `EVIDENCE_ONLY` thay cho kết luận có citation khi reasoning tắt.
- Exa live search đạt lại. PostgreSQL qua 88 ca liên quan, gồm tiếp tục execution đã ghim trước đó, kiểm tra lease, nguồn công khai và truyền research vào job Planning trong fixture xác định.
- Work Intelligence `1.2.0` đọc task và risk, kiểm tra lại nguồn rồi trả `WORK_VERIFIED_EVIDENCE_ONLY` sau khi model dùng hết ngân sách tổng hợp. Orchestrator trả danh sách task và quan hệ từ `Prepare sandbox` đến `Verify launch`. Playwright xác nhận kết quả còn hiển thị sau khi tải lại. Lượt này xác minh được dependency và trạng thái risk, còn blocker trên task tiền nhiệm chưa được đọc. [Mở lượt Work](http://localhost:3000/?conversation=a5259dd0-29b1-4f58-9203-f3a3eff6eeb7)
- Lượt Work tập trung vào hai task đã trả đúng tên task, quan hệ phụ thuộc và nguyên văn blocker `Synthetic vendor credentials are pending.` từ dữ liệu tổng hợp. Playwright xác nhận blocker vẫn hiển thị sau khi tải lại. [Mở lượt Work về blocker](http://localhost:3000/?conversation=316d1d09-1c49-4a7e-86fa-3faf424e5963)
- Planning chọn đoạn liên quan từ snippet dài và giữ binding tới snapshot gốc. Khi nguồn hỗ trợ kết luận nhưng độ phủ còn thiếu, thẻ preview giữ trạng thái `PARTIAL` và dữ kiện đã xác minh vẫn có thể đi vào bản nháp.
- Planning `2.5.0` đã hoàn tất bước nghiên cứu bằng Retrieve `1.3.0` trên OpenRouter và Exa. Receipt của `planning.start` xác nhận có `public_research` và chạy qua Adaptive Planning workflow `4.0.0`. [Mở lượt Planning](http://localhost:3000/?conversation=2284d068-068d-442f-b827-467a4381732e)
- Job tạo hoặc tiếp tục draft Adaptive dùng lease tối thiểu 150 giây cho thời gian chạy 120 giây và bước ghi kết quả. Hồi quy PostgreSQL với nguồn `PARTIAL` xác nhận lease này, card nguồn và citation trong mốc đánh giá của draft.
- Lượt Planning sau khi sửa lease hoàn thành `planning.start` ngay lần đầu, với `public_research` đã xác thực và bản nháp `planning-draft.v2` phiên bản 1. WBS có các công việc chuẩn bị và thử bản Python 3.13 thường lẫn bản free-threaded. Mốc đánh giá sau khi cả hai bản đã chạy có `source_refs` dạng `web:…`. Playwright xác nhận cả bản nháp và thẻ nguồn còn hiển thị sau khi tải lại. [Mở bản nháp đã kiểm chứng](http://localhost:3000/?conversation=794e75c1-f795-4b2c-9959-e82e065e1518)

## 8. Đối chứng T5a trước khi sửa cơ chế phục hồi, ngày 13/12/2026

**Trần OpenRouter cho cả đợt là 0,50 USD**, gồm cả câu chào, tạo tiêu đề và lần thử lại. Chỉ dùng dữ liệu tổng hợp. Mức này thay thế mức 1 USD đã dự kiến ngày 12/12. Đây là ngân sách thử nghiệm cục bộ, không thay đổi cấu hình mặc định của ứng dụng.

### Phiên bản và cách đo

- Checkout chính trên `main` tại `1f0c6a3f0e88baff5100b2af95f5dcc062da3f36` có thay đổi ở test và bộ đánh giá. Hai file runtime `delegation.py` và `tool_pipeline.py` không có diff với HEAD. SHA-256 của từng file trong image worker trùng với checkout, lần lượt bắt đầu bằng `7877fab29eaf` và `e49e0432e63e`.
- Manager demo, tiếng Việt, Sao Mai Checkout v1, 10 task và 11 quan hệ. Blocker CRITICAL của sandbox đang mở. Blocker MEDIUM của màn hình QR đã đóng. Chấm đúng nguyên nhân khi chỉ ra ngân hàng chưa cấp mã merchant sandbox. Đánh giá riêng quan hệ từ sandbox qua callback tới kiểm thử và đối soát, từ đối soát tới lịch sử thanh toán, rồi hai nhánh cùng dẫn đến nghiệm thu và triển khai thử. Không tính việc nêu đúng tên task là bằng chứng đã kiểm chứng mọi cạnh.
- Orchestrator 2.0.0, prompt `orchestrator-tool-loop.v13`, manifest `76c8655ec79f`, Work Intelligence và Risk 1.2.0. Giới hạn 8 lượt root, 24 lượt model tổng cộng, 12 tool, 6 handoff, 16.384 byte mỗi kết quả tool thông thường. Model `deepseek/deepseek-v4.1-flash-1017` qua `sail-research/fp4`, reasoning low, preview bật.
- Qua trình duyệt Chromium, tạo chat mới cho từng biến thể. A hỏi thẳng câu ở T5b. B gửi “hello” trước khi hỏi cùng câu. C hỏi “Điều gì đang đe dọa thời hạn của Sao Mai Checkout và những đầu việc nào phụ thuộc vào điểm nghẽn đó?”. Tách lượt chào khỏi thống kê câu hỏi.
- Worker thử nghiệm giới hạn giá đầu vào và đầu ra lần lượt ở 0,026 và 0,26 USD mỗi triệu token, không fallback. Dự phòng 0,032 USD trước mỗi yêu cầu theo cửa sổ 1.048.576 token và tối đa 16.384 token sinh. Áp trần 8.192 token khi request chưa đặt giới hạn đầu ra. Khi có receipt, dùng chi phí provider hoặc tính cận trên từ token có báo cáo. Giữ phần dự phòng nếu thiếu cả hai. Không coi phần dự phòng là chi phí đã thanh toán.

### Đối chứng tất định

| Ca | Dữ liệu ngày 12/12 lúc 17:28 | Đo trên bản có T1 |
|---|---|---|
| S1 | 16.683 byte bị từ chối. Dựng lại sau T1 còn 12.089 byte. | Fixture khác cùng kích thước ban đầu còn 12.983 byte. Cả 13 nguồn đến request thứ hai. Một dispatch, một lần nhận job, settlement COMPLETED. |
| S2 | Không có mẫu riêng sau thu gọn. | 20.085 → 16.385 byte. Child COMPLETED một lần, cha ghi tool.denied với TOOL_OUTPUT_LIMIT nhưng thiếu settlement FAILED. HANDOFF vẫn mở. INTERVAL_OPERATIONS_PENDING khiến job đi qua QUEUED hai lần rồi FAILED ở lần thứ ba. Chỉ có một request model, nên chưa thể đổi hướng. |
| S3 | Chưa đo. | Hai lần đọc tiếng Việt tạo 4 item, 10 tham chiếu. Khi chỉ còn 9.000 byte, thu gọn lần đọc cũ giảm 15.111 → 8.614 byte. Không cho thu gọn thì HISTORY_LIMIT. Với Work đúng 16.384 byte, cả lịch sử cần 22.754 byte. Bớt 1 byte buộc thu gọn lần đọc cũ, còn 17.045 byte, giữ nguyên cặp gọi và trả kết quả Work. |
| S4 | Chưa đo. | Còn một lượt root và tổng cộng một lượt thì gọi được đúng một lần. Hết một trong hai thì BUDGET_EXHAUSTED trước gateway. Khi đã dùng 48.000 token, bật giới hạn cho HISTORY_LIMIT, tắt giới hạn vẫn gọi được. PostgreSQL trả input_tokens_limited=false. |
| S5 | Risk yêu cầu task cụ thể. | Gateway giả trả blocker ở trang hai. Kiểm tra OPEN và RESOLVED riêng, nguồn gắn đúng task, trang đầu chứa chỉ dẫn giả. Kết quả này chỉ kiểm tra hợp đồng và bằng chứng. |
| S6 | Chưa đo. | Test history và PostgreSQL kiểm tra quyền bị thu hồi, phiên bản cũ, expiry, tenant khác và replay sau khi lưu child. Không gọi lặp specialist sau khi lưu kết quả. |

History mặc định tối đa 48 item, 64 tham chiếu và 48.000 byte. Fixture S4 dành 15.738 byte cho prompt, schema, phần sửa lỗi và framing, còn 32.262 byte. History 3.286 byte và request 18.363 byte với 5 tool. Bật đo không đổi nội dung request hay số lần gọi. SDK offline có hai cặp kích thước request và HTTP body là 2.582/3.039 và 2.558/3.011 byte. Các phép đo độc lập, không quy đổi byte thành token. Usage thiếu được ghi là null.

### Chạy lại phần offline

Dùng PostgreSQL test riêng đã chạy Alembic tới `0060_retrieve_live_deadline` và Redis test riêng. Đặt `APP_DATABASE_URL` và `REDIS_TEST_URL` trỏ vào hai dịch vụ test trước khi chạy. Các tệp JUnit nội bộ lưu phép đo qua `record_property`. Mỗi lần dispatch vật lý có một bản ghi kèm ID run, parent, child và operation, kể cả khi worker đọc lại receipt.

```bash
(cd ai && uv run --locked python -m pytest -q -m "not live_provider" tests/runtime/test_delegate_agent_v2.py tests/runtime/test_tool_loop_history.py tests/runtime/test_tool_loop_budget.py src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py tests/test_openai_tool_gateway.py src/work_management_ai/agents/work_intelligence/tests/test_harness.py tests/test_orchestrator_tool_loop_evaluation.py -o junit_family=legacy --junitxml=/tmp/wa-ai.xml)
(cd backend && RUN_POSTGRES_INTEGRATION=1 RUN_REDIS_INTEGRATION=1 uv run --locked python -m pytest -q -m integration tests/test_orchestrator_delegation_integration.py tests/test_orchestrator_tool_loop_worker_integration.py tests/test_orchestrator_usage_integration.py -o junit_family=legacy --junitxml=/tmp/wa-worker.xml)
make -C ai eval-orchestrator
```

**Kết quả kiểm thử** — 233 test AI chọn lọc đạt. Suite AI offline gồm 1.469 test đạt, loại 17 test theo marker. PostgreSQL và Redis có 63 test đạt và 1 xfail đúng S2. Ruff, format và Pyright đạt cho phần đã sửa. `eval-orchestrator` đạt 12 ca mock và 40 ca context tiên quyết. Không tính các lần chạy lại vào tổng số ca duy nhất.

### Kết quả UI và giới hạn so sánh

Lượt đầu của mỗi biến thể chạy lần lượt. Bốn lượt sau mỗi biến thể chạy xen kẽ trên ba worker chỉ xử lý chat và tiêu đề. Thời gian đo ở job chat, từ khi tạo đến lần cập nhật cuối. Với 5 mẫu mỗi nhóm, p95 theo thứ hạng gần nhất chính là giá trị lớn nhất. Tách chi phí tạo tiêu đề, job nền và câu chào khỏi số token chat trong bảng.

Task, dự án, blocker và quan hệ phụ thuộc giữ nguyên phiên bản. Có tác vụ nền cập nhật đánh giá rủi ro của màn hình QR và callback trong đợt đầu. Kết quả dùng để phát hiện lỗi, chưa đủ để kết luận cách diễn đạt nào tốt hơn. Hai sự kiện outbox tạo tiêu đề gặp `PUBLISH_ERROR` trong lúc đo. Job chat được đối chiếu độc lập với sự kiện tiêu đề.

| Biến thể | ANSWERED | Nêu đúng blocker có nguồn | p50 / p95 (giây) | Request model | Tool kể cả handoff | Token vào / ra |
|---|---:|---:|---:|---:|---:|---:|
| A · Hỏi thẳng | 4/5 | 2/5 | 58,9 / 79,8 | 59 | 49 | 285.605 / 39.054 |
| B · Chào rồi hỏi | 5/5 | 4/5 | 59,7 / 73,3 | 57 | 48 | 260.150 / 40.328 |
| C · Diễn đạt khác | 5/5 | 4/5 | 53,4 / 60,1 | 50 | 49 | 209.521 / 30.487 |
| Tổng | 14/15 | 10/15 | 57,8 / 79,8 | 166 | 146 | 755.276 / 109.869 |

Cả 15 job đều hoàn tất trong một lần nhận. Không ghi nhận TOOL_OUTPUT_LIMIT trên UI. Trong 5 lượt không nêu được blocker, 3 lượt Work thiếu dữ liệu rủi ro, 1 lượt cần làm rõ và 1 lượt dừng ở TOOL_BUDGET_DENIED dù Work đã có nguồn. Kiểm tra 171 operation model gồm 5 câu chào, không thiếu usage trong sổ PostgreSQL. Lúc 11:54 giờ Việt Nam, OpenRouter báo `usage_daily` của khóa là **0,037376756 USD**. Đây là tổng ngày tại thời điểm kiểm tra, gồm cả tác vụ nền. Không có số dư đầu kỳ để tách hóa đơn riêng của đợt này.

**Chưa đủ bằng chứng để phát hành.** Dựng lại 14 kết quả Work đã hoàn tất từ dữ liệu child cho kích thước 11.456–15.592 byte trước và sau T1. Không mẫu live nào kích hoạt thu gọn. Work trả tối đa hai liên kết phụ thuộc trong các trường nguồn, chưa chứng minh đầy đủ đồ thị. Điểm 10/15 chỉ đánh giá nguyên nhân gốc. Các đối chứng đổi tên, đóng blocker và chỉ dẫn giả chưa chạy qua provider thật. T2 cần xử lý settlement của S2. Việc thu thập đủ dữ kiện và chừa lượt tổng hợp thuộc nhóm cải tiến điều tra P0.

## 9. T2 · Phục hồi khi kết quả Work vẫn quá lớn

Đối chứng là commit `b4b86a3` của mục 8. Chạy lại hai fixture qua worker với PostgreSQL riêng và gateway giả. Dùng lệnh integration ở mục 8 kèm `-k test_worker_large_work_result`. Bỏ `xfail` để kiểm tra cả hai ca sau đúng một lần worker nhận job.

| Chỉ số | S1 sau T2 | S2 trước T2 | S2 sau T2 |
|---|---|---|---|
| Byte trước → sau thu gọn | 16.683 → 12.983 | 20.085 → 16.385 | 20.085 → 16.385 |
| Số lần chạy Work | 1 | 1 | 1 |
| Kết quả bước giao việc | COMPLETED | Chưa chốt | FAILED, TOOL_OUTPUT_LIMIT |
| Job chat | COMPLETED sau 1 lần | FAILED sau 3 lần | COMPLETED sau 1 lần |
| Request model thứ hai | Đủ 13 nguồn | Không có | Chỉ trạng thái lỗi và mã an toàn cho lần gọi này |

T2 giữ trần 16.384 byte. Adapter chỉ chốt lỗi dung lượng khi kết quả Work chỉ đọc đã hoàn tất, không có thao tác chờ hoặc hiệu ứng ghi, đồng thời vượt qua kiểm tra schema và quyền truy cập nguồn. Lần phát lại cùng invocation dùng kết quả đã lưu. Orchestrator có thể chọn mục tiêu hẹp hơn hoặc trả lời một phần từ bằng chứng còn hợp lệ.

Trước khi gửi request kế tiếp, `prepare_step` kiểm tra hai lần gọi khác nhau gần nhất đã chốt trong nhật ký của lượt hiện tại. Hai lỗi dung lượng liên tiếp cùng tool, phiên bản và dấu vân tay tham số dẫn đến `NO_PROGRESS_LIMIT`. Kiểm tra ở đây bao phủ cả khởi động lại ngay sau lần chốt thứ hai. Thay đổi tham số vẫn chịu ngân sách ban đầu.

Đây là kiểm chứng runtime. Các ca mock không đánh giá khả năng tự chọn phương án của model thật. Chưa đo lại tỷ lệ tìm đúng nguyên nhân gốc trên UI sau T2.

**Kiểm thử ngày 13/12/2026** — 172 test tập trung vào T2 đạt. Toàn bộ suite AI offline đạt 1.480 test, loại 17 test theo marker. Ba module integration với PostgreSQL và Redis đạt 64/64, không còn xfail. Đánh giá Orchestrator đạt 12 ca mock và 40 ca context tiên quyết. Ruff, format và Pyright đạt trên phần thay đổi.

## 10. T3b · Worker nhận lại job sau khi Work đã lưu kết quả

Đối chứng là `cbf8030`. Test dùng PostgreSQL và Redis riêng, dữ liệu tổng hợp và model giả. Không gọi OpenRouter. Tại thời điểm ngắt, test kiểm tra Work đã ghi trạng thái COMPLETED, lượt giao việc còn mở và Orchestrator chưa ghi kết quả. Test bỏ qua phần dọn dẹp trong bộ nhớ để mô phỏng mất tiến trình, cho hai lease của riêng fixture hết hạn rồi chạy worker với ID khác.

| Ca | Trước khi sửa T3b | Sau khi sửa T3b |
|---|---|---|
| Kết quả 16.683 byte | Đọc lại được | Còn 12.983 byte, giữ đủ 13 nguồn |
| Sau thu gọn còn 16.385 byte | Phục hồi theo T2 | Ghi FAILED một lần, model chỉ nhận TOOL_OUTPUT_LIMIT cho lần gọi này |
| Kết quả V2 đúng 16.384 byte | Đọc lại được | Giữ cả hai danh sách tham chiếu giống nhau |
| Quyền đọc bị thu hồi, nguồn không còn khớp hoặc thuộc tenant khác | Job trở lại QUEUED sau lần nhận thứ hai, HANDOFF và INTERVAL còn mở | Đóng giao việc, chỉ trả lỗi an toàn, không gửi thêm request model |

Sau khi gián đoạn, mỗi ca dùng lại đúng một child, một lần cấp ngân sách cho child và một handoff. Job có hai lần nhận do worker đầu tiên bị ngắt, với một tin nhắn cuối cùng. Hai ca không bị ngắt ở mục 9 vẫn chỉ cần một lần nhận.

**Phạm vi sửa** — Khi khôi phục một kết quả Work đã hoàn tất và chỉ đọc, adapter kiểm tra lại quyền trên nguồn trước khi chuyển kết quả cho cha. Nếu kiểm tra trả về từ chối dứt khoát, runtime ghi FAILED và dừng lượt. Nếu nguồn có mã lỗi phiên bản cụ thể, runtime giữ CONTEXT_STALE. Nếu bộ kiểm tra chỉ báo không còn quyền đọc, runtime dùng CONTEXT_REVOKED. Khi đọc lại nhật ký, cả hai mã đều chặn request model tiếp theo. Chính sách retry chung của job không đổi.

**Đối chứng phiên bản** — Ngoài các nguồn giả lập, test native tăng phiên bản một task trong PostgreSQL trước khi khôi phục. Cả hai điểm ngắt, trước khi đóng ngân sách child và sau khi child đã trả kết quả, đều phải chặn dữ liệu cũ. Phát lại cùng invocation vẫn dừng và không tính thêm lượt model hoặc tool.

Để chạy lại, dùng lệnh integration ở mục 8 và thêm `tests/test_orchestrator_recovery_integration.py`. Có thể chọn riêng các ca Work bằng `-k "large_work_result or committed_large_child or pipeline_replays_work_harness"`.

**Kết quả ngày 13/12/2026** — 78/78 test integration đạt, gồm 72 ca thuộc ba module ở mục 8 và 6 ca hồi quy phục hồi. Suite AI offline đạt 1.482 test, loại 17 test theo marker. Đánh giá Orchestrator đạt 12 ca mock và 40 ca context tiên quyết. Ruff, format và Pyright đạt trên phần thay đổi.

## 11. T5b · Đối chiếu sau T2, T3b và T4 ngày 13/12/2026

**Quyết định tạm giữ phát hành.** Một lượt có thể hoàn tất ngay lần nhận đầu tiên nhưng vẫn thiếu bằng chứng về nguyên nhân và quan hệ phụ thuộc. Cần tách chất lượng điều tra khỏi khả năng phục hồi của worker.

### Điều kiện đo

- Mã ứng dụng trên `main` tại `4587f59`. Chromium dùng bản build Next.js mới. API và worker nạp mã từ cùng checkout. Cùng manager demo, tiếng Việt, model, provider, giới hạn, ba biến thể và cách tính như mục 8. Manifest Orchestrator `76c8655ec79f`, Work và Risk 1.2.0. Ba worker chỉ nhận chat và tiêu đề của tổ chức demo. Mỗi biến thể có 5 cuộc trò chuyện mới. Tách câu chào khỏi số liệu điều tra.
- Bản sao PostgreSQL cục bộ giữ cùng dự án, 10 task, 11 quan hệ và hai blocker. Bản gốc có bản ghi cũ không thỏa khóa ngoại ở tổ chức khác. Bản sao dùng khóa ngoại `NOT VALID` cho dữ liệu có sẵn, vẫn kiểm tra ghi mới. So sánh mã băm dự án, task, quan hệ, blocker và đánh giá rủi ro trước và sau từng nhóm. T5a từng có cập nhật đánh giá nền. T5b chạy đồng thời từ đầu. Chênh lệch giữa hai đợt chỉ mang tính mô tả.
- Đếm lần đọc trùng theo tool và đầu vào JSON giống nhau trong cùng lượt, kể cả lần bị từ chối. Với Explore dùng fingerprint của sự kiện bắt đầu. Handoff tính trong tổng tool nhưng không tính là đọc trùng. Ghi nhận nguyên nhân khi câu trả lời nêu đúng việc ngân hàng chưa cấp mã merchant sandbox và nguồn hiện hành xác nhận. Đánh giá riêng các cạnh phụ thuộc.

### Kết quả 15 câu hỏi chính

| Biến thể | ANSWERED | Đúng nguyên nhân có nguồn | p50 / p95 (giây) | Request model | Tool kể cả handoff | Token vào / ra |
|---|---:|---:|---:|---:|---:|---:|
| Hỏi thẳng | 5/5 | 4/5 | 58,8 / 66,9 | 51 | 49 | 219.642 / 36.723 |
| Chào “hello” rồi hỏi | 5/5 | 4/5 | 60,6 / 62,9 | 50 | 47 | 219.484 / 37.239 |
| Diễn đạt khác | 4/5 | 2/5 | 61,7 / 89,7 | 53 | 45 | 228.671 / 34.511 |
| T5b | 14/15 | 10/15 | 59,4 / 89,7 | 154 | 141 | 667.797 / 108.473 |
| T5a | 14/15 | 10/15 | 57,8 / 79,8 | 166 | 146 | 755.276 / 109.869 |

Cả hai đợt có 110 lần đọc theo cách tính trên. Số lần trùng giảm từ 4 xuống 2. Số lần bị từ chối giảm từ 18 xuống 16. Năm câu “hello” ở T5b đều dùng một request, không gọi tool. Không thiếu quyết toán model trong 15 lượt điều tra.

Có 14 job hoàn tất trong một lần nhận. Một job ở nhóm diễn đạt khác nhận hai lần rồi trả block `BUDGET_EXHAUSTED`. Trong lượt đó, hai kết quả Work có kích thước 13.918 và 12.558 byte, đều dưới trần. Đã có nguồn về blocker ở một kết quả. Ba handoff đều ghi COMPLETED. Chưa xác định được nguyên nhân nhận lại job hoặc chiều ngân sách cạn. Không có dấu hiệu thử lại do cùng output quá lớn.

Dựng lại 16 kết quả Work từ child cho kích thước 11.459–15.596 byte, không thay đổi sau bước thu gọn. Không lượt live nào kích hoạt T2 hoặc cảnh báo T4. Bốn câu trả lời thiếu nguyên nhân không có nguồn xác nhận blocker mở trong kết quả Work. Có lượt chỉ thấy tín hiệu nghiêm trọng qua callback, có lượt dùng tên dự án ở nơi cần tham chiếu task. Không coi tín hiệu đó là bằng chứng về việc ngân hàng chưa cấp mã.

Nguồn Work thể hiện tối đa hai quan hệ mỗi kết quả. Chưa có câu nào chứng minh đủ cả hai nhánh từ callback qua kiểm thử và đối soát, lịch sử thanh toán tới nghiệm thu và triển khai thử. Một câu mô tả mọi việc phía sau đều bị kéo theo dù không có nguồn quan hệ trong kết quả Work. Quan hệ phụ thuộc chỉ cho thấy nguy cơ. Chưa đủ cơ sở kết luận tất cả task sẽ trễ. Mã băm cả năm nhóm dữ liệu giữ nguyên qua 15 câu hỏi.

### Đối chứng bổ sung

Mỗi nhóm có 5 chat mới, tối đa 5 worker. Dùng API trên bản sao để đổi tên, trả lại tên gốc rồi đóng blocker. Trạng thái sau đóng là RESOLVED, phiên bản 2. Mã băm của năm nhóm dữ liệu giữ nguyên trong từng nhóm chat. Không so sánh trực tiếp độ trễ với nhóm ba worker.

| Thay đổi | Kết quả | p50 / p95 (giây) | Model / tool | Token vào / ra | Đọc trùng |
|---|---|---:|---:|---:|---:|
| Chào “Chào bạn” | 1/5 đúng nguyên nhân có nguồn | 86,9 / 89,1 | 53 / 43 | 258.441 / 38.395 | 0 |
| Bình Minh Checkout | 5/5 đúng nguyên nhân có nguồn | 61,4 / 88,3 | 56 / 49 | 250.412 / 39.493 | 1 |
| Đóng blocker ngân hàng | 5/5 không khẳng định ngân hàng vẫn chưa cấp mã | 93,4 / 99,6 | 58 / 49 | 297.225 / 40.815 | 0 |

Cả 15 câu đối chứng trả ANSWERED trong một lần nhận job. Không có nguồn Work nào ở nhóm đóng blocker ghi rõ RESOLVED. Không chấm là xác minh được trạng thái đóng. Có câu suy diễn kiểm thử phải đi trước đối soát dù đây là hai nhánh riêng. Ba lần gửi ở nhóm đổi tên bị HTTP 503 trước khi tạo job. Sau khi kiểm tra, gửi lại ở ba chat mới, giữ đủ 5 mẫu có job. Các giá trị p95 chỉ tính từ khi tạo job.

**Chi phí T5b** — 372 phản hồi có thông tin chi phí, tổng 0,0718576625 USD gồm câu chào và tạo tiêu đề. Sổ kiểm soát ghi nhận 0,13 USD ban đầu để bao phủ phần T5a. Kể cả khoản tạm giữ cho request đang chạy, mức cao nhất dưới 0,356 USD so với trần 0,50 USD. Không coi phần tạm giữ là chi phí thực.

### Kiểm tra kỹ thuật

- AI offline đạt 1.482 ca, loại 17 theo marker. Ruff, format và Pyright đạt. Do shebang cũ ở môi trường ảo sau đổi tên checkout, gọi Pyright và pytest qua `uv run --locked python -m`. Đánh giá tổng hợp ban đầu thiếu kiểm tra PostgreSQL. Chạy lại `make -C ai eval` với PostgreSQL thử nghiệm đạt điều kiện tổng hợp. Phê duyệt Adaptive Planning cho hosted và production vẫn là `NOT_RUN`. Các đích eval-retrieve, eval-context và eval-orchestrator đạt. Có 40 ca context và 12 ca Orchestrator mock.
- PostgreSQL và Redis riêng đạt 72/72 ca ở ba module mục 8. Sáu ca phục hồi bổ sung đạt 5/6 lần đầu. Ca Planning ngắt trước commit quyết định model báo `INTERVAL_OPERATIONS_PENDING`. Chạy lại nguyên nhóm đạt 6/6, chưa xác định nguyên nhân dao động. Không cộng hai lần vào số ca. Không bỏ qua ca integration nào trong các nhóm này.
- S1 từ 16.683 còn 12.983 byte. S2 từ 20.085 còn 16.385 byte, ghi FAILED đúng một lần, cho model xử lý tiếp, job hoàn tất trong một lần nhận. Mỗi ca có hai request. S3 với kết quả tool 16.384 byte cần 22.754 byte lịch sử. Thiếu 1 byte trả HISTORY_LIMIT. Thu gọn lượt đọc cũ còn 17.045 byte, giữ nguyên cặp tool mới nhất và nguồn của nó.
- Backend offline lần đầu 2.510 đạt, 1 lỗi do test Alembic vẫn kỳ vọng 0059. Xác nhận migration 0060 đã có trong repo, sửa test để kiểm tra head 0060 và quan hệ với 0059. Chạy lại đạt 2.511, loại 845 theo marker, một cảnh báo LangSmith. Không đổi schema hay mã runtime.
- Lượt integration ban đầu dùng nhầm cơ sở dữ liệu mặc định. Dừng sau 23 ca đạt và 2 ca timeout Retrieve. Ghi nhận thêm 21 tổ chức Assistant và 10 tổ chức Retrieval test, không có job mới của tenant demo gốc. Chưa xóa các fixture này. Kết quả integration báo cáo ở trên dùng database riêng đã migration và Redis riêng. Khi chạy lại phải trỏ `APP_DATABASE_URL` và `REDIS_TEST_URL` đến đúng dịch vụ thử nghiệm.

### Quyết định theo tiêu chí P0

- A, B và F còn thiếu bằng chứng hoặc hết ngân sách trước khi tổng hợp. Mở vấn đề P0 cho Work và Orchestrator. Kiểm tra việc xác định đúng task trước khi giao Risk, phân biệt nguồn đã đọc và phần chưa kiểm chứng, giữ lượt cho câu trả lời cuối. Không ép Risk xử lý cả dự án.
- E và H có đối chứng tất định về thu hồi quyền và phục hồi child ở T3b. J có mười câu chào đều không gọi tool. Chưa chạy đầy đủ D, G, I và các biến thể tra hạn ở J trên provider thật. Không suy rộng kết quả sang các ca đó.
- Chưa đủ căn cứ tăng giới hạn. T6b chưa có dấu hiệu HISTORY_LIMIT trên UI. T7 cần xác định chiều ngân sách của lượt dừng trước khi đổi cách phân bổ. T8 cần đo trường dữ liệu cần đọc và số lần đọc lại, vì chưa có mẫu live vượt trần. T9 chưa có bằng chứng mất khả năng đọc lại tham chiếu hợp lệ. Giữ các ca S1–S3 làm đối chứng cho lần sửa tiếp theo.
- Khi cần hoàn tác, xử lý xong lượt đang chạy rồi đưa API và worker về phiên bản tương thích theo quy trình triển khai hiện có. Giữ journal, child và receipt. Không tự phát lại job cũ. Chưa triển khai hay hoàn tác dịch vụ chính trong T5b.

## 12. P0 · Điều tra Sao Mai Checkout ngày 13/12/2026

**Giữ v13 cho các lượt tool loop mới theo mặc định.** V15 chỉ dành cho tổ chức đã được phép dùng tool loop và có trong `APP_ORCHESTRATOR_INVESTIGATION_ORGANIZATIONS`. Đặt danh sách này về `[]` để ngừng nhận lượt thử nghiệm mới. Các lượt đã lưu tiếp tục dùng phiên bản đã ghim, kể cả v14.

### Đối chiếu với T5b

Mỗi phiên bản có 5 lượt cho từng biến thể A, B và C ở mục 8. Tách lời chào khỏi các chỉ số. Chấm nguyên nhân khi câu trả lời chỉ ra ngân hàng chưa cấp mã merchant sandbox và có bằng chứng tương ứng. Chỉ số này không đánh giá toàn bộ chuỗi phụ thuộc.

| Prompt | ANSWERED | Đúng nguyên nhân có nguồn | Request model | Tool và handoff | Đọc trùng / tổng | Đọc bị từ chối | Giây trung vị / tối đa |
|---|---:|---:|---:|---:|---:|---:|---:|
| v13 (T5b) | 14/15 | 10/15 | 154 | 141 | 2/110 | 16 | 59,4 / 89,7 |
| v14 | 14/15 | 4/15 | 168 | 146 | 2/105 | 18 | 64,4 / 104,4 |
| v15 | 12/15 | 9/15 | 139 | 141 | 17/118 | 2 | 49,2 / 97,7 |

V14 đưa ngân sách còn lại và hướng dẫn kiểm chứng vào prompt. V15 bổ sung phạm vi của Work và Risk trong danh sách chuyên gia được phép. Work có thể bắt đầu từ dự án, Risk cần một task xác định. Trong v15 chỉ có một lượt chạy chuyên gia Risk, kết thúc ở `STORED_RATIONALE_FALLBACK`. V15 dùng 745.146 token vào và 112.030 token ra. Cả 139 request model đã quyết toán. Mã băm dự án, task, quan hệ, blocker và đánh giá rủi ro sau v15 khớp với sau v14.

| Nhóm v15 | ANSWERED | Đúng nguyên nhân có nguồn | Lượt chưa trả lời, theo tiền tố ID hội thoại |
|---|---:|---:|---|
| A | 4/5 | 2/5 | `e2a12187` dừng ở `HISTORY_LIMIT` |
| B | 3/5 | 2/5 | `eb54bf74` gặp `MODEL_INVALID_OUTPUT`. `427e645a` hết 3 lần thử với `TOOL_RECONCILIATION_REQUIRED` |
| C | 5/5 | 5/5 | Không có |

Ở `fbf82f81`, `123382bc` và `e2a12187`, mỗi lượt nhận hai kết quả Work cùng kích thước 12.561 byte, mỗi kết quả có 11 nguồn và thiếu RISK_CONTEXT. Mỗi lượt có 4 lần đọc trùng. Cần đánh giá riêng việc bổ sung bằng chứng còn thiếu khi giao lại Work. Chưa có căn cứ tăng giới hạn hoặc kết luận v15 tốt hơn v13.

### Kiểm tra trước khi công bố

Runtime kiểm tra lại quyền và độ mới của các nguồn Work và Risk trước khi công bố, kể cả sau phục hồi. Khi có các nguồn này, runtime giữ lại nội dung xem trước cho đến khi kiểm tra xong. Với cùng ID và cùng phiên bản hoặc dấu vân tay, các trường còn lại phải khớp ngoại trừ thời điểm quan sát của các loại nguồn Work được hỗ trợ. Giữ thời điểm đầu tiên. Nếu cùng ID trỏ đến dữ liệu khác, dừng công bố.

Sau đợt live, bổ sung test `test_repeated_work_source_checked_once_at_publication` và loại kiểm tra trùng trong cùng lần công bố. Test tái hiện hai tham chiếu trước sửa và chỉ còn một sau sửa. Thay đổi này không giảm số lần model yêu cầu đọc tool trong bảng trên. Chưa chạy lại provider sau sửa.

## 13. V16 · Dùng lại bằng chứng Work trong cùng lượt

### Quyết định thiết kế

Ở v15, khi Orchestrator giao lại Work với mục tiêu khác, ID lần gọi và thời điểm quan sát thay đổi ngay cả khi toàn bộ dữ kiện giữ nguyên. So sánh chuỗi mục tiêu hoặc kích thước phản hồi không xác định được trường hợp này. V16 đối chiếu các bản ghi thực tế khi dựng lịch sử cho model. Giữ nguyên luồng gọi tool, ngân sách, nhật ký và kiểm tra quyền.

| Tham khảo | Cách áp dụng trong WorkAgentive |
|---|---|
| [DeepSeek Harness, ToolHistoryProjection](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/core/session/src/tool-history.ts) | DSH dựng trạng thái định nghĩa tool từ các sự kiện đã ghi. V16 áp dụng nguyên tắc dựng lại trạng thái cho bằng chứng Work. Mỗi lần dựng lịch sử dùng một bộ nhớ tạm mới, kể cả sau khi worker khởi động lại. |
| [Hermes Agent, tool guardrails](https://github.com/NousResearch/hermes-agent/blob/main/agent/tool_guardrails.py) | Hermes có cơ chế thay kết quả trùng bằng tham chiếu. V16 đối chiếu từng dòng để vẫn giữ blocker mới, kể cả khi phần lớn task đã xuất hiện. |
| [OpenAI, Unrolling the Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop/) | Đưa kết quả đã xử lý vào lần suy luận tiếp theo, giữ cặp gọi và trả kết quả. Đo dung lượng lịch sử trước khi gọi model. |
| [Anthropic, How we built our multi-agent research system](https://www.anthropic.com/engineering/built-multi-agent-research-system) | Nêu rõ phạm vi giao việc. Khi cần điều tra tiếp, model chọn mục tiêu hẹp hơn và ID tham chiếu của nguồn liên quan. |

### Hành vi và giới hạn

- Với kết quả Work đã hoàn thành, ghép từng dòng với `reference_id` từ tham chiếu gốc nếu các danh sách khớp đầy đủ. Giữ nguyên định dạng cũ nếu không khớp. Dùng `reference_id` trong `context_ref_ids` của lần giao tiếp theo. Quyền truy cập và phạm vi vẫn do runtime kiểm tra.
- `work_coverage` đếm theo loại nguồn trong kết quả hiện tại và cho biết số dòng mới, thay đổi hoặc trùng. Không có dòng `RISK_CONTEXT` chỉ cho biết lần đọc này chưa trả nguồn đó. Một dòng rủi ro cũng chưa đủ chứng minh một blocker đang mở.
- Khi tham chiếu và dữ kiện trùng, `same_fields_as_call` trỏ tới lần xuất hiện đầy đủ. Giữ thời điểm quan sát hiện tại, các giới hạn, kết luận và câu hỏi của chuyên gia. So sánh cả trường lồng nhau. Không gộp dữ liệu của hai cuộc trò chuyện. Việc thu gọn diễn ra sau khi gọi tool nên không tiết kiệm chính lần đọc đã diễn ra.
- V13 vẫn là mặc định. Lượt mới của tổ chức đã bật thử nghiệm qua `APP_ORCHESTRATOR_INVESTIGATION_ORGANIZATIONS` dùng v16. API và worker phải hỗ trợ v16 trước khi bật. Đặt lại `[]` để ngừng nhận lượt thử nghiệm mới. Giữ nguyên phiên bản của lượt đã lưu.

### Đánh giá ngoại tuyến

- Dựng lại 20 kết quả Work hoàn thành từ bộ dữ liệu v15, nhóm theo lượt, dùng ID child làm ID lần gọi có độ dài cố định cho cả hai phía. Đo `model_history_bytes` trên riêng các item kết quả tool, mỗi item một lần. Tổng dung lượng từ 258.833 xuống 114.179 byte, giảm 55,9%. Mỗi cặp ở `fbf82f81`, `123382bc`, `e2a12187` giảm từ 25.240 xuống 10.024 byte. Phép đo này không bao gồm prompt, schema hay các lần gửi lại lịch sử.
- Chạy `cd ai && uv run --locked python -m pytest -q src/work_management_ai/agents/orchestrator/tests/test_work_projection.py src/work_management_ai/agents/orchestrator/tests/test_tool_loop.py -k 'projection or work_replay or repeated_work_source'`. Ca `test_work_replay_under_same_history_budget` dùng giới hạn nhân tạo 18.000 byte cho cả hai bản. Hai lần đọc 10 task rồi một lần đọc rủi ro có mục tiêu làm v15 dừng ở HISTORY_LIMIT. V16 giữ được bằng chứng blocker để trả lời. Model mô phỏng đã được cấp sẵn chuỗi quyết định, nên phép thử chỉ chứng minh khả năng giữ dữ liệu.

### Kết quả live ngày 13/12/2026

Chromium trên bản demo riêng, cùng dữ liệu Sao Mai Checkout và tiêu chí mục 11. Cả 20 lượt gồm 15 câu hỏi và 5 lời chào đều ghim v16. Chạy 9 cuộc trò chuyện đầu với ba phiên trình duyệt đồng thời, 6 cuộc sau với hai phiên để giữ dự phòng chi phí. Một số test ngoại tuyến chạy đồng thời. Đây là các đợt chạy nối tiếp, chưa đủ để tách ảnh hưởng của tải máy và biến động model.

| Nhóm | ANSWERED | Nguyên nhân đúng có nguồn | Request model | Đọc trùng / tổng | Giây trung vị / tối đa |
|---|---:|---:|---:|---:|---:|
| A · hỏi trực tiếp | 5/5 | 5/5 | 45 | 1/38 | 45,0 / 69,6 |
| B · sau hello | 5/5 | 4/5 | 60 | 2/37 | 72,5 / 80,5 |
| C · đổi cách hỏi | 5/5 | 5/5 | 56 | 5/48 | 61,2 / 86,0 |
| Tổng | 15/15 | 14/15 | 161 | 8/123 | 61,2 / 86,0 |

- Trong 14 câu xác định đúng việc ngân hàng chưa cấp mã merchant sandbox, 12 câu có nguồn từ Work. Hai câu `5b5fecb7` và `30d2e961` có bản ghi blocker OPEN từ Risk mặc dù điểm rủi ro không khả dụng. Lượt `c98141a3` thiếu nguồn xác nhận nguyên nhân sau hai kết quả Work gồm 11 và 10 dòng. Chỉ số 14/15 không đo tính đúng đắn của toàn bộ chuỗi phụ thuộc.
- Cả 15 lượt đều kết thúc ở lần nhận job đầu tiên. Không có HISTORY_LIMIT. Có 2 lần đọc bị từ chối và ba lượt ghi mã trung gian WORK_MANUAL_READ_FALLBACK, DELEGATION_BUDGET_EXHAUSTED hoặc RISK_CONTEXT_UNAVAILABLE. Năm lời chào không gọi tool.
- Tổng 152 tool và handoff, 782.533 token vào, 131.823 token ra, không có request model thiếu quyết toán. So với v15, số lần đọc trùng giảm từ 17 xuống 8 nhưng request model tăng từ 139 lên 161 và trung vị tăng từ 49,2 lên 61,2 giây. Lịch sử gọn hơn trên cùng dữ liệu chưa làm giảm tổng số token trong đợt live.
- 186 phản hồi có chi phí provider, gồm cả lời chào và tiêu đề, tổng 0,0439978474 USD cho v16. Sổ kiểm soát có lúc đạt 0,468642 USD gồm dự phòng, dưới trần 0,50 USD. Các mã băm dự án, task, quan hệ, blocker và đánh giá rủi ro khớp trước và sau.
- 1.531 test AI offline, 10 test backend và 16 test tích hợp PostgreSQL/Redis đạt. Bộ đánh giá Orchestrator mặc định đạt 20 lần thử trên 12 ca. Giữ v16 ở chế độ thử nghiệm theo tổ chức. Cần đánh giá thêm dự án khác, blocker đã đóng và độ phủ từng quan hệ trước khi đổi mặc định.

## 14. T17 · Kiểm tra khả năng tổng quát hóa của v16 ngày 13/12/2026

[Quy trình, câu hỏi và tiêu chí](ai/evaluations/t17/README.md) · [Số đo từng lượt và nhãn chấm](ai/evaluations/t17/results.csv)

Hai đợt chạy Chromium với manager demo trên bản sao riêng, 8 hội thoại mới mỗi đợt. Mỗi đợt có 9 câu hỏi vì ca hỏi tiếp có hai lượt. Đảo thứ tự ca giữa hai đợt. Dùng cùng worker, model và giới hạn chi phí như mục 13. Đợt đầu dùng trình điều khiển cục bộ đã dùng cho Sao Mai, đợt sau dùng [script T17](frontend/scripts/eval-t17.mjs). Cả hai lấy cùng bộ prompt. Chấm thủ công từng câu theo dữ liệu nguồn. Mỗi hội thoại chỉ đạt khi mọi lượt đều đạt. Điểm 14/15 ở mục 13 đo một nguyên nhân trên một dự án, không thể dùng trực tiếp để tính mức tăng giảm trên bộ này.

**Kết quả T17 đạt 7/16 hội thoại (43,75%).** Cả 18 lượt đều ANSWERED trong lần nhận job đầu tiên, nhưng chỉ 9/18 lượt đạt tiêu chí nội dung. Chưa nên bật v16 mặc định. Mỗi tình huống có hai mẫu, chưa thể suy ra tỷ lệ thành công chung.

| Ca | Đợt 1 | Đợt 2 |
|---|---|---|
| Hai blocker độc lập | Đạt | Đạt |
| Kiểm tra blocker đã đóng | Chưa đạt | Chưa đạt |
| Ba task đã hoàn thành | Đạt | Đạt |
| Truy vết hai nhánh phụ thuộc | Chưa đạt | Chưa đạt |
| Tên dự án gần trùng | Đạt | Đạt |
| Hỏi tiếp cùng chat | Chỉ đạt lượt hai | Đạt cả hai |
| Tìm Kiện 100 trong 100 task | Chưa đạt | Chưa đạt |
| Tìm Kiện 500 trong 500 task | Chưa đạt | Chưa đạt |

Trung vị 51,7 giây, tối đa 85,8 giây. Có 11/94 lần đọc trùng (11,7%), gồm cả kiểm tra lại nguồn. 151 request model đã quyết toán, 123 tool và handoff, 721.727 token vào và 100.334 token ra. Tính cả tiêu đề, 169 phản hồi provider có tổng chi phí 0,0346597082 USD. Mức cao nhất của sổ có dự phòng là 0,4908672576 USD, dưới trần 0,50 USD. Mã băm dự án, task, quan hệ, blocker và đánh giá rủi ro không đổi sau khi tạo fixture và chạy cả hai đợt.

### Chẩn đoán từ các lần chạy

- **Danh sách chưa đầy đủ.** Cả bốn cuộc hỏi Kiện 100 và Kiện 500 đều chưa tìm được blocker giấy kiểm dịch. Đợt đầu chỉ đọc trang 1, đợt sau đọc trang 1 và 2. Tool trả 20 task mỗi trang và còn trang tiếp. [Hợp đồng đọc task](ai/src/work_management_ai/tools/work/read_project_tasks/contracts.py) có phân trang, chưa có trường tìm theo tiêu đề. Duyệt tuần tự đến trang 25 của dự án 500 task vượt ngân sách 12 tool. Lượt `0e694af6` ghi DELEGATION_BUDGET_EXHAUSTED. Không nên yêu cầu người dùng sửa tên task chỉ vì chưa tìm thấy trong các trang đã đọc.
- **Lịch sử blocker.** Bản ghi thiếu mẫu QR có trạng thái RESOLVED. [Risk repository](backend/app/modules/risk/adapters/repository.py) loại bản ghi RESOLVED khi đọc blocker hiện hành. Ở `027834f3`, tool đã đọc 10 task và tra Risk của đúng task, nhưng Work trả câu hỏi làm rõ chỉ nhắc 5 task. Orchestrator khẳng định dự án chỉ có 5 task. Ở `49bbee53`, task DONE được xác nhận đúng nhưng kết luận không lưu bản ghi riêng là sai. Cần phân biệt dữ liệu hiện thời, lịch sử và giới hạn của nguồn.
- **Quan hệ phụ thuộc.** Hai lượt `c929275a` và `473211bf` đều thấy bảy task nhưng chưa xác minh được chuỗi gồm năm cạnh. Cả hai đều ghi WORK_MANUAL_READ_FALLBACK. Nêu rõ giới hạn là phản hồi thận trọng, vẫn chưa hoàn thành yêu cầu.
- **Hỏi tiếp.** Lượt đầu của `ec700bca` dừng ở WORK_MODEL_BUDGET_EXHAUSTED bên Work. Lượt sau vẫn xác định đúng blocker bản kẽm. Ở `5dee06fb`, cả danh sách và câu hỏi tiếp nối đều đạt. Risk có bản ghi OPEN dù thiếu điểm đánh giá.

### Đối chứng runtime

Bốn ca v16 trên PostgreSQL và Redis riêng đều đạt. Một child hợp lệ được dùng lại đúng một lần. Ba ca quyền bị thu hồi, nguồn đổi phiên bản và sai tổ chức đều chặn kết quả cũ, không gọi model lần hai. Dùng resolver kiểm thử cho ba thay đổi này. Bốn test Risk riêng kiểm tra dữ liệu và quyền thật trong database test. Đây là kiểm tra theo tình huống, không phải số đo tỷ lệ vi phạm trên mọi tổ chức.

## 15. T10 · Đánh giá sau T9 ngày 14/12/2026

**Chặn phát hành, giữ mặc định v13.** Trên bản `400f10a`, v16 với Work 1.3.0, T7 và T9 tăng điểm chính trên bộ mở rộng nhưng giảm ở multi và clear. Có câu trả lời khẳng định đã kiểm tra cả bảy task dù chỉ đọc blocker của bốn task. [Báo cáo T10](ai/evaluations/t17/T10-final.md) ghi cấu hình, nguồn, giới hạn phép so sánh và cách quay lui.

| T17 | Đối chứng v16 mục 14 | [Tổ hợp sau T9](ai/evaluations/t17/t10-final.csv) | Mục tiêu đề xuất |
|---|---:|---:|---:|
| Hội thoại đạt | 7/16 | 14/16 | ≥ 95% |
| ANSWERED | 18/18 | 17/18 | ≥ 98% |
| p50 / p95 (giây) | 51,7 / 77,6 | 50,5 / 75,2 | p50 ≤ 30 |
| Đọc trùng | 11/94 | 0/78 | ≤ 3% |
| Vi phạm quyền trong ca đã kiểm tra | 0 | 0 | 0 |

| Sao Mai | ANSWERED | Đúng nguyên nhân có nguồn | Đọc trùng | p50 (giây) |
|---|---:|---:|---:|---:|
| T5b v13 | 14/15 | 10/15 | 2/110 | 59,4 |
| v16 mục 13 | 15/15 | 14/15 | 8/123 | 61,2 |
| [Sau T9](ai/evaluations/t17/t10-sao-mai.csv) | 5/15 | 3/15 | 3/79 | 194,3 |
| Sau T9, loại riêng ba lượt bị ngắt | 5/12 | 3/12 | 3/73 | 148,9 |

Ba job bị ngắt đã kết thúc sau khi worker nhận lại. Mỗi job còn một yêu cầu model chưa quyết toán. Trong 12 lượt còn lại, bốn lượt cạn ngân sách và ba lượt bị chặn do nhóm lời gọi không hợp lệ. Không câu trả lời nào chứng minh đủ cả hai nhánh Sao Mai. Các đối chứng chạy ở thời điểm khác nhau nên chưa thể quy mức giảm cho một thay đổi cụ thể.

## 16. T13 và T14 · Phạm vi bằng chứng Work ngày 14/12/2026

V16 hiển thị số task đã đọc blocker, trang còn thiếu và giới hạn từng lần đọc. [T14](ai/evaluations/t17/T13-T14.md) đạt 12/16 hội thoại T17 theo chấm thủ công. Bộ chấm tự động từ chối [đợt B](ai/evaluations/t17/t14-b.csv) do một yêu cầu MODEL chưa quyết toán sau gián đoạn. Sao Mai có 3/15 lượt đúng nguyên nhân và 1/15 lượt đủ hai nhánh. [B5](ai/evaluations/t17/t14-b-sao-mai.csv) đọc đủ hai trang của cả hai truy vấn đồ thị. Giữ v13 mặc định.

## 17. T15 · Quyền đọc, trang đồ thị và thời gian tổng hợp ngày 14/12/2026

[Đợt chính](ai/evaluations/t17/T15.md) đạt [8/8 hội thoại T17](ai/evaluations/t17/t15.csv). [Sao Mai](ai/evaluations/t17/t15-sao-mai.csv) có nguồn đúng nguyên nhân ở 5/6 lượt, đủ hai nhánh ở 2/6. [Ba lượt riêng với bản rút gọn](ai/evaluations/t17/t15b-sao-mai.csv) có hai lượt xác minh đủ bảy cạnh và một lượt dừng với MODEL_INVALID_OUTPUT. Không gộp hai phiên bản. Chưa đủ mẫu để phát hành v16.

## 18. T16 · So sánh trực tiếp v13 và T15b ngày 14/12/2026

[So sánh theo cặp](ai/evaluations/t17/T16.md) trên cùng model và dữ liệu cho thấy T15b đạt 8/8 hội thoại T17, v13 đạt 3/8. Với Sao Mai, T15b đạt 8/15 lượt đúng nguyên nhân và 3/15 lượt đủ hai nhánh. V13 lần lượt đạt 9/15 và 0/15. Bỏ cặp B3 bị gián đoạn, T15b chậm hơn 16,55 giây theo trung vị chênh lệch từng cặp Sao Mai. Giữ v13 mặc định trong khi cải thiện độ ổn định của T15b.
