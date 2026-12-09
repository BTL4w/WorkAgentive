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
