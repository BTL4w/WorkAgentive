# Ghi chú mở rộng — AI Work Management

> Định hướng năng lực, kiến trúc hiện có và đề xuất hoàn thiện production cho portfolio AI Engineer.

## Mục lục

- [Năng lực tham khảo](#năng-lực-tham-khảo)
- [Kiến trúc hiện có: 5 lớp Harness](#kiến-trúc-hiện-có-5-lớp-harness)
- [Đề xuất hoàn thiện production và portfolio AI Engineer](#đề-xuất-hoàn-thiện-production-và-portfolio-ai-engineer)

## Năng lực tham khảo

**Dự án tham khảo:** [HKUDS / OpenSpace](https://github.com/HKUDS/OpenSpace)

### Backend Engineering cho hệ thống AI

- Thiết kế & phát triển Backend API / AI Service.
- Xây dựng hệ thống có khả năng xử lý nhiều request đồng thời, traffic lớn.
- Thiết kế API, Database, Service Architecture.
- Xây dựng cơ chế Asynchronous Processing, Queue, Worker, Task Scheduling.
- Tối ưu hiệu năng, khả năng mở rộng và độ ổn định của hệ thống.

### Streaming & Batch Processing

- Xây dựng pipeline xử lý dữ liệu Real-time/Streaming và Batch Processing.
- Tham gia phát triển luồng xử lý Camera/RTSP Streaming trong hệ thống VMS.
- Phân phối & xử lý workload giữa các Worker/Service.
- Đảm bảo hệ thống có thể scale khi số lượng camera, request và dữ liệu tăng cao.

### AI Agent / LLM — Điểm cộng

- Tham gia xây dựng hệ thống AI Agent / Agentic Workflow.
- Phát triển Backend Service phục vụ Agent, LLM & Tool Calling.
- Có kinh nghiệm RAG, Vector Database, Knowledge Graph hoặc tích hợp LLM API là lợi thế.

### Yêu cầu kinh nghiệm

- Từ 2 năm kinh nghiệm thực tế về Backend Software Engineering, ưu tiên Python.
- Có kinh nghiệm thiết kế & phát triển REST API / Backend Service.
- Có kinh nghiệm với hệ thống High-concurrency / High-throughput.
- Hiểu Distributed System, Asynchronous Processing, Message Queue, Worker/Task Processing.
- Có kinh nghiệm Streaming hoặc Batch Processing.
- Có tư duy tốt về System Design, Scalability, Performance & Reliability.
- Có khả năng tích hợp AI Model/Inference Service vào Backend.

---

## Kiến trúc hiện có: 5 lớp Harness

**Mã nguồn hiện tại đã có thành phần tương ứng với cả 5 lớp, nhưng chưa bao phủ toàn bộ các công nghệ bạn liệt kê.** Context và Action Harness hiện phục vụ dữ liệu nghiệp vụ nội bộ; Vector Store, MCP, Web Search và sandbox thực thi tổng quát chưa thấy được triển khai.

| Lớp | Thành phần đã có trong mã nguồn | Giới hạn hiện tại |
| --- | --- | --- |
| **1. Cognitive Core** | Prompts có phiên bản; Model Gateway với adapter OpenAI/mock; input/output có schema; Agent Registry và Skill Registry; Orchestrator cùng các Specialist: Work Intelligence, Planning, Assignment, Daily Update, Risk, Reporting. | Capability do manifest và policy giới hạn; model không tự cấp quyền hoặc kích hoạt Agent. |
| **2. Context Harness** | `ContextManager` chọn context theo tenant, giới hạn số reference và tin nhắn; dữ liệu Project/Task lấy qua application services; `MemoryManager` quản lý structured state và expiry; checkpoint lưu PostgreSQL. | Có **Work Graph quan hệ**, chưa có Knowledge Graph phục vụ GraphRAG hay Vector Store. Memory hiện là state thực thi, chưa phải trí nhớ cá nhân dài hạn. |
| **3. Action Harness** | Typed Tools, Tool Registry, adapters gọi application services; ghi Tool Invocation, kết quả và định danh chống thực thi trùng. | Chủ yếu tương tác với hệ thống nội bộ; chưa có MCP/Web Search hoặc công cụ thao tác hệ thống ngoài tổng quát. |
| **4. Orchestration Harness** | LangGraph với typed state, lập kế hoạch, chọn bước, delegate, quan sát kết quả, cập nhật kế hoạch, verifier, human gate, fallback; durable execution engine hỗ trợ checkpoint/replay và các luồng resume. | Điều phối có giới hạn theo workflow và budget; chưa phải execution loop tự do hay durable workflow engine tổng quát. |
| **5. Control Harness** | Policy Guard; allowlist Agent/Skill/Tool; kiểm tra actor/tenant/role; activation gate; giới hạn iteration, handoff, tool, token và timeout; approval; PostgreSQL RLS; audit và idempotency. | Có isolation ở quyền và dữ liệu; chưa thấy sandbox OS/container dành cho Agent chạy mã tùy ý. |

### Bằng chứng trong mã nguồn

- **Cognitive:** manifest Orchestrator (`ai/src/work_management_ai/agents/orchestrator/agent.yaml`), Skill Registry (`ai/src/work_management_ai/runtime/skill_registry.py`).
- **Context:** Context Manager (`ai/src/work_management_ai/runtime/context_manager.py`), Memory Manager (`ai/src/work_management_ai/runtime/memory_manager.py`). Memory chặn các khóa như `permissions`, `approved`, `chain_of_thought`, tránh biến state thành quyền hạn.
- **Action:** Tool Registry (`ai/src/work_management_ai/runtime/tool_registry.py`), Tool Executor (`backend/app/modules/assistant/adapters/work_tools.py`).
- **Orchestration:** Orchestrator Graph (`ai/src/work_management_ai/agents/orchestrator/workflows/graph.py`), Execution Engine (`ai/src/work_management_ai/runtime/execution_engine.py`).
- **Control:** Policy Guard (`ai/src/work_management_ai/runtime/policy_guard.py`), migration RLS cho runtime (`backend/alembic/versions/0009_multi_agent_assistant.py`).

### Các Tool hiện có

- Đọc nghiệp vụ: `work.read_resource`, `work.read_my_tasks`, `assignment.read_workload`, `risk.read`, `reporting.read`.
- Chuẩn bị đề xuất/draft: `planning.manage_run`, `assignment.manage_team`, `daily_update.prepare`, `automation.preview`, `reporting.propose`, `reporting.chat`.
- Ghi theo lệnh rõ ràng và quyền phù hợp: `assignment.assign_task`.

### Ranh giới Action và Control

**Action Harness cung cấp giao diện thực thi; Control Harness quyết định actor nào được gọi giao diện đó, trong tenant nào, với giới hạn nào.** Chỉ Orchestrator được tạo handoff; Specialist phải trả kết quả về Orchestrator.

### Ghi chú trạng thái nghiệm thu

`PLAN.md:567` ghi nhận đóng Phase 3, nhưng repository đã có code và test cho Phase 4–5. Vì vậy, bảng trên xác nhận **thành phần hiện diện trong mã nguồn**, chưa khẳng định tất cả đã được nghiệm thu hoặc đang hoạt động trong môi trường chạy. Lần này tôi chỉ rà soát tài liệu và code, không sửa file hay chạy test.

---

## Đề xuất hoàn thiện production và portfolio AI Engineer

**Ngày ghi nhận:** 2026-10-09.

Đây là đề xuất để thảo luận và ưu tiên công việc, không phải quyết định kích hoạt phase/track, thay model hoặc thay đổi các invariant. `AGENTS.md` và `PLAN.md` vẫn là nguồn quy định thực thi.

### 1. Hiện trạng và khoảng trống

Repo đã có nền Agent Harness, typed contracts, approval, PostgreSQL RLS, evaluation Việt/Anh, safe traces và CI. Cần phân biệt thành phần có trong code, kết quả verification và khả năng vận hành production.

[Bản ghi verification Phase 5/Core MVP](docs/superpowers/verification/2026-10-04-phase-5-core-mvp-closure.md) ghi nhận kiểm tra mock và PostgreSQL/RLS; hosted-model quality, production load, backup/restore và human-run manual demo còn NOT_RUN tại thời điểm ghi nhận. README/PLAN và bằng chứng verification cần được đối chiếu trước khi kết luận trạng thái hoàn thành hoặc kích hoạt deployment.

Ưu tiên: **benchmark model thật → observability → release/vận hành production → thí nghiệm tối ưu có số liệu**.

### 2. Benchmark và evaluation

Tách ba lớp đánh giá; mock tests chủ yếu kiểm tra contract, guardrail và luồng xử lý, không chứng minh hosted-model quality.

| Lớp | Chỉ số cần đo | Artifact |
| --- | --- | --- |
| Chất lượng AI | Intent routing, extraction, Task linking, evidence grounding, report correctness | Dataset versioned và báo cáo benchmark |
| Chất lượng workflow | Task success, số vòng sửa, fallback, approval đúng, duplicate effects | Báo cáo end-to-end |
| Hiệu năng/chi phí | p50/p95 latency, tokens, chi phí mỗi kết quả thành công, throughput | Biểu đồ quality–latency–cost |

- Khởi đầu khoảng 200–400 ca được review, gồm Việt/Anh, happy path, thiếu dữ liệu, mâu thuẫn và adversarial. Đây là quy mô khởi đầu, không phải chứng nhận production.
- Tách bộ phát triển prompt và held-out; tránh các bản diễn đạt lại của cùng tình huống lọt sang hai tập.
- Giữ model hiện tại làm baseline. Chỉ thử provider/model mới khi được cho phép; benchmark không tự cấp quyền promotion.
- Chạy lặp một phần ca để đo độ ổn định; báo cáo theo ngôn ngữ, độ khó, cỡ mẫu và độ bất định.
- Dùng deterministic checks cho số liệu, quyền và source binding; người review theo rubric cho phần ngữ nghĩa. Nếu dùng model judge, đo mức đồng thuận với người.
- Ghi dataset hash, model/prompt/schema versions, commit, cấu hình và usage; không công khai dữ liệu riêng tư.
- Với Risk, phân biệt contextual assessment đúng rubric và dự báo trễ thực tế. Chỉ đo calibration dự báo khi có outcome và mốc thời gian rõ ràng; không coi điểm risk hiện tại là calibrated probability.
- Đặt quality gates theo capability và baseline. Cross-tenant leakage, approval bypass và unauthorized delegation phải có zero violations trên bộ ca được kiểm tra; không diễn giải thành bảo đảm tuyệt đối.

Capability khởi đầu đề xuất: **Daily Update extraction và Task linking**.

### 3. Observability

Nối safe traces thành khả năng quan sát xuyên suốt:

```text
API → Orchestration Run → Specialist → Model Gateway / Tool → Worker → kết quả
```

Đề xuất OpenTelemetry làm instrumentation chung; pin phiên bản semantic conventions. Chọn backend lưu trace/metrics/logs theo nhu cầu và chi phí, tránh thêm nhiều công cụ trùng chức năng.

| Dashboard | Chỉ số |
| --- | --- |
| Hệ thống | API latency/error, DB connections, queue age, worker retries, outbox backlog |
| AI | Model latency, token/cost, timeout, invalid output, verifier rejection, fallback |
| Sản phẩm | Proposal accept/edit/reject, thời gian đến kết quả, completion và correction rates |

- Liên kết trace với run và phiên bản để tìm regression; tách thời gian xử lý khỏi thời gian chờ người duyệt.
- Không đưa prompt, secret, hidden reasoning hoặc raw provider errors vào telemetry.
- Tenant scope và quyền xem phải được thực thi; không dùng tenant/run ID làm metric labels gây cardinality lớn.
- Alert gắn với runbook: queue kẹt, provider lỗi, chi phí vượt ngân sách, retention job thất bại.
- Giữ baseline retention: raw AI context tối đa 30 ngày, redacted traces tối đa 90 ngày; không xóa business audit theo context expiry.

Nguồn: [OpenTelemetry GenAI semantic conventions](https://opentelemetry.io/docs/specs/semconv/registry/attributes/gen-ai/).

### 4. Infra và vận hành production

Theo deployment track hiện có trong PLAN: D1 kind/Helm → D2 Jenkins → D3 GKE, sau khi Core MVP Exit Gate được xác nhận và track được kích hoạt rõ ràng. Giữ modular monolith + worker; package `ai/` không đồng nghĩa thêm AI network service.

| Hạng mục | Bằng chứng cần có |
| --- | --- |
| Release | Artifact bất biến, image scanning, provenance, migration compatibility, staging promotion và rollback |
| Reliability | Load/soak test, worker interruption, provider outage, retry không tạo side effect trùng |
| Data recovery | Backup PostgreSQL/object storage, restore thực tế, RPO/RTO và thời gian phục hồi đo được |
| Operations | TLS, secrets management, health probes, retention jobs, runbooks và budget alerts |
| SLO | Availability, latency và workflow success theo trải nghiệm người dùng, mục tiêu đặt sau baseline |

Kubernetes tạo bằng chứng tốt khi có install/upgrade/rollback/recovery được kiểm tra, không chỉ có manifest. Hosted tests giữ opt-in, credential-gated và giới hạn ngân sách; external effects vẫn tuân thủ human gates.

Nguồn: [Google SRE — Implementing SLOs](https://sre.google/workbook/implementing-slos/).

### 5. Các hạng mục cần kiểm tra và hoàn thiện thêm

Không mặc định các mục dưới đây đều chưa có; cần audit coverage trước khi bổ sung.

| Hạng mục | Điều cần chứng minh |
| --- | --- |
| Model/prompt release management | Thay đổi qua eval; có shadow/canary, cấu hình phiên bản và rollback |
| Security testing | Prompt injection, tool abuse, cross-tenant access và approval bypass bị chặn |
| Tải và chi phí | Rate limit, quota, concurrency limit, backpressure, cancel và timeout |
| Data governance | Purge đúng hạn; feedback được redaction/review trước khi thành eval data |
| Feedback loop | Lỗi thực tế trở thành regression cases mà không làm nhiễm held-out |
| Pilot acceptance | Người dùng thật hoàn thành luồng chính; manual flow vẫn dùng được khi AI lỗi |
| Tài liệu | README, PLAN, runbooks và trạng thái verification khớp nhau |

RAG, fine-tuning, solver và GraphRAG chỉ bổ sung khi có bài toán, activation gates và benchmark chứng minh nhu cầu; không thêm chỉ để có keyword trên CV.

### 6. Thí nghiệm Jev

- Ứng viên phù hợp: blocker classification hoặc intent routing với tập lựa chọn giới hạn.
- Chạy shadow mode, so với model hiện tại trên cùng dữ liệu Việt/Anh; đo chất lượng, latency, cost và độ tin cậy của confidence.
- Nếu tích hợp, đặt adapter sau Model Gateway; giữ model chính hiện tại và kiểm tra tính tương thích contract.
- Không thay deterministic assignment ranking Phase 3, tenant isolation, authorization, approval hoặc arithmetic bằng Jev.
- Jev không sinh văn bản nên không thay toàn bộ Risk contract gồm score, rationale, citations và recommendations.
- Output đúng kiểu không đồng nghĩa quyết định đúng. Confidence cao không cấp quyền thực thi.
- PLAN hiện quy định OpenAI hosted + mock cho MVP; thêm Jev vào production cần được cho phép rõ ràng.

Nguồn: [TypeSafe — Introducing System One Models & Jev](https://typesafe.ai/blog/introducing-system-one-models-and-jev).

### 7. Thứ tự triển khai đề xuất

1. Chốt hiện trạng và Exit Gate: đồng bộ tài liệu, ghi rõ verified và NOT_RUN.
2. Hosted benchmark một capability: Daily Update extraction/linking, dùng model hiện tại làm baseline.
3. Observability chính capability đó: chất lượng, lỗi và cost từ API đến worker.
4. Deployment D1–D3 sau activation: load test, restore và rollback rehearsal.
5. Một thí nghiệm tối ưu: ví dụ Jev blocker classification trong shadow mode; quyết định bằng quality–latency–cost.
6. Pilot và portfolio case study: kết quả, failure analysis và quyết định kỹ thuật.

Mỗi bước cần tách thành vertical slice nhỏ, có acceptance criteria, verification và artifact review được. Đây không phải cho phép triển khai đồng thời mọi hạng mục.

### 8. Bằng chứng và cách trình bày trên CV

Bốn artifact ưu tiên: **demo chạy được, benchmark tái lập được, dashboard vận hành và báo cáo tối ưu trước/sau**.

Các bullet mẫu; chỉ điền số khi đã đo và mô tả đúng môi trường thực tế:

- Built a multi-tenant AI work-management platform with bounded agent orchestration, typed tools, PostgreSQL RLS and human approval gates.
- Developed a versioned Vietnamese/English evaluation suite of **[N]** cases, measuring extraction quality, grounding, workflow success and safety regressions.
- Instrumented end-to-end AI workflows and reduced cost per successful task by **[X%]**, while maintaining **[quality metric]** on a held-out benchmark.
- Deployed and operated **[staging/pilot/production đúng thực tế]**, validating provider-outage fallback, rollback and backup restoration.

Không cộng các suite chồng lặp thành tổng số test độc lập; không dùng kết quả mock làm hosted-quality claim hoặc gọi môi trường demo là production. Case study nên ghi workload, cỡ mẫu, phiên bản và giới hạn của kết quả.


Stack mình đề xuất cho project này:

| Lớp | Lựa chọn | Hướng tối ưu |
|---|---|---|
| Frontend | Next.js + React + TanStack Query | Phân trang chat, cập nhật dữ liệu theo phần thay đổi |
| Backend | FastAPI modular monolith | Giữ ranh giới application service hiện tại |
| Database | PostgreSQL + SQLAlchemy + Psycopg + Alembic | Truy vấn nhỏ, index theo workload, giữ RLS |
| Agent runtime | LangGraph + typed contracts + Model Gateway | Giảm các bước gọi model không cần thiết |
| Short-term memory | PostgreSQL + structured state + summary có nguồn | Bổ sung khả năng giữ mạch hội thoại dài |
| Worker | PostgreSQL jobs + bounded asyncio concurrency | Cải thiện điều phối và lease trước khi tăng song song |
| Cache/rate limit | Redis khi benchmark chứng minh cần | Cache có TTL, tenant scope và version |
| Knowledge retrieval | Qdrant hybrid theo track I2 | Chỉ kích hoạt cùng ingestion, quyền và citation |
| Observability | LangSmith hiện có + thống kê SQL | Đo chi phí và độ trễ của toàn flow |
| Kiểm thử tải | Locust; giữ pytest và Playwright | Đánh giá tải bằng model giả lập trước |

1. Context và memory là phần nên đầu tư sớm nhất cho chất lượng AI.

Hiện runtime lấy phần text trong 12 message gần nhất, đồng thời nhận diện plan đang xử lý. Cách này phục vụ hội thoại ngắn, nhưng chưa đủ để giữ những thông tin quan trọng khi chat dài. Xem agent_runtime.py (backend/app/modules/assistant/adapters/agent_runtime.py:806).

Ví dụ:

> Đầu cuộc trò chuyện: “Ngân sách tối đa 120 triệu.”
> Sau nhiều lượt: “Rút xuống 3 tuần nhưng giữ ngân sách đó.”

Nếu thông tin ngân sách đã ra ngoài cửa sổ gần đây và không nằm trong draft/state liên quan, model có thể mất căn cứ.

Mình đề xuất context cho mỗi turn gồm:

- Các message gần nhất trong giới hạn token.
- Mục tiêu, ràng buộc và các chỉnh sửa đã được người dùng nêu.
- Câu hỏi đang chờ trả lời.
- Tham chiếu draft/proposal hiện tại, kèm phiên bản.
- Summary phần hội thoại cũ, gắn nguồn message và phạm vi sequence.
- Dữ liệu nghiệp vụ cần đọc lại từ service hiện hành.

Công nghệ phù hợp ở đây vẫn là Pydantic + PostgreSQL + runtime hiện tại. Redis có thể tăng tốc việc đọc, còn việc giữ đúng mục tiêu cần logic quản lý context.

Summary nên tạo khi đạt ngưỡng cần nén, tránh thêm một model call vào mọi lượt chat. Summary cũng cần giữ được phủ định và thay đổi ý, chẳng hạn “không tổ chức online nữa”, cùng thời hạn retention của nguồn. LangGraph có hướng dẫn riêng về trim và summarize messages; mình sẽ áp dụng nguyên tắc đó qua contract của project. Tài liệu quản lý memory.

Một điểm đáng chú ý: adapter context của Planning legacy hiện trả structured_facts={} và reference_ids=(). Nghĩa là nhánh này chưa tận dụng nhiều dữ liệu có cấu trúc ngoài brief. Đây là vị trí cụ thể để cải thiện context trước khi xây Retriever Agent. Xem ai_runtime.py (backend/app/modules/planning_runs/adapters/ai_runtime.py:870).

2. Truy vấn hội thoại hiện có thể thu nhỏ đáng kể.

get_conversation_snapshot() đang đọc toàn bộ messages, turns, orchestration runs và events của conversation. Sau đó runtime mới chọn 12 message cuối. Xem repository.py (backend/app/modules/assistant/adapters/repository.py:886).

Vì vậy, giới hạn context đưa vào model chưa đồng nghĩa với giới hạn dữ liệu đọc từ database.

Mình đề xuất tách các kiểu đọc theo mục đích:

| Mục đích | Dữ liệu cần đọc |
|---|---|
| Mở chat | Một trang message gần nhất và metadata cần hiển thị |
| Chạy một turn | Message tới sequence của turn, working state và context liên quan |
| Tiếp tục plan | Draft/proposal được tham chiếu và phiên bản hiện hành |
| Theo dõi tiến trình | Event sau cursor gần nhất |
| Xem lịch sử cũ | Trang message trước cursor |

Đây là thay đổi có lợi cho cả database, backend và frontend, chưa cần thêm service.

Index tenant/conversation/sequence đã có trong repo; bước tiếp theo là dùng đúng hình dạng truy vấn và kiểm tra execution plan. Không nên thêm index hàng loạt khi chưa biết truy vấn nào thực sự tốn thời gian. pg_stat_statements giúp xác định truy vấn có tổng chi phí cao. Tài liệu PostgreSQL.

3. SSE hiện tại cần tối ưu cách phát hiện và chuyển sự kiện mới.

Trong code hiện tại:

- Server kiểm tra event theo vòng lặp mặc định 15 giây.
- Mỗi lần kiểm tra lại gọi snapshot đầy đủ.
- Frontend còn polling 5 giây, tối đa 12 lần trong đợt polling, kể cả sau khi SSE kết nối thành công.

Điều này giải thích vì sao dùng SSE rồi vẫn có thể phát sinh nhiều lần đọc lại dữ liệu. Xem event_service.py (backend/app/modules/assistant/application/event_service.py:91) và event-source.ts (frontend/src/features/assistant/event-source.ts:11).

Mình đề xuất hai bước:

Trước tiên, thu nhỏ truy vấn: kiểm tra quyền/trạng thái conversation và đọc event mới theo sequence. Tách heartbeat giữ kết nối khỏi việc đọc toàn bộ dữ liệu.

Sau đó, nếu độ trễ phát hiện event vẫn đáng kể, bổ sung PostgreSQL LISTEN/NOTIFY để đánh thức tiến trình API khi có dữ liệu mới. Vẫn giữ bảng event làm nguồn replay và polling làm đường dự phòng.

Notification chỉ nên chứa tín hiệu tối thiểu; dữ liệu trả cho người dùng vẫn phải đọc qua service có RLS. PostgreSQL gửi notification sau khi transaction commit và notification có phạm vi hiển thị riêng, nên không đưa nội dung nghiệp vụ vào payload. Tài liệu NOTIFY.

Phương án này tận dụng PostgreSQL đang có. Redis Pub/Sub chỉ đáng cân nhắc khi nhu cầu fan-out và quy mô triển khai chứng minh cần thêm nó.

4. Worker cần cải thiện điều phối trước khi thay hệ thống queue.

Worker hiện xử lý nhiều nhóm công việc theo thứ tự: Assistant, Planning, projection, Risk, summary, Reporting, evaluation; các tenant cũng được duyệt lần lượt. Title job đã được chạy riêng để tránh chặn câu trả lời. Xem worker.py (backend/app/worker.py:138).

Một job AI lâu có thể làm các nhóm phía sau chờ thêm, dù chúng không phụ thuộc nhau.

Mình đề xuất giữ PostgreSQL-backed jobs và bổ sung:

- Giới hạn số job chạy đồng thời bằng semaphore.
- Phân bổ lượt chạy giữa các tenant và loại job.
- Giữ thứ tự đối với các tác vụ phụ thuộc cùng conversation.
- Giới hạn riêng số model call đồng thời để kiểm soát chi phí.
- Theo dõi thời gian chờ queue tách khỏi thời gian thực thi.

Trước khi tăng concurrency, cần xử lý quan hệ giữa lease và timeout. Lease mặc định là 60 giây, trong khi một số bước model/runtime cho phép thời gian dài hơn. Cần kiểm thử job chậm, gia hạn lease hoặc giới hạn thực thi tương ứng, cùng cơ chế từ chối worker đã mất quyền sở hữu job. Nếu không, tăng số worker có thể làm tăng retry hoặc gọi model lặp.

Repo đã dùng FOR UPDATE SKIP LOCKED để claim job — đây là nền tảng phù hợp cho nhiều consumer. PostgreSQL mô tả trường hợp queue này. Khi chạy song song, mỗi task phải có AsyncSession riêng. Tài liệu SQLAlchemy.

Ở thời điểm này, mình chưa thấy bằng chứng đủ mạnh để chuyển sang Celery hoặc Temporal. Việc chuyển sẽ thêm hệ thống vận hành trong khi vẫn phải giữ idempotency, tenant context, audit và checkpoint hiện tại.

5. Giảm model round-trip là cơ hội trực tiếp cho tốc độ và chi phí.

Ở nhánh Planning CREATE legacy, đường đi có thể gồm ba lần gọi model nối tiếp:

Orchestrator hiểu yêu cầu
→ Planning Agent lập step plan
→ Planning workflow sinh kế hoạch

Chưa tính các lần sửa output lỗi và model đặt tên conversation chạy riêng.

Trong khi đó, Planning hiện chỉ được phép dùng tool planning.manage_run; nhánh progressive/revise cũng đã có đường tạo step plan bằng code. Xem harness.py (ai/src/work_management_ai/agents/planning/harness.py:164).

Đây là ứng viên tốt để đánh giá việc bỏ model call trung gian ở những operation đã được xác định rõ. Mục tiêu là giữ LLM cho việc hiểu ngôn ngữ và tạo nội dung; các bước đã xác định bằng contract có thể chạy bằng code.

Điều này không có nghĩa chuyển việc hiểu câu tự do sang regex. Những câu như “tạo kế hoạch cho tôi” vẫn cần đánh giá mục tiêu và ngữ cảnh.

Official OpenAI documentation cũng ưu tiên giảm số request nối tiếp, giảm output không cần thiết và dùng code cho tác vụ có thể xác định rõ. Hướng dẫn tối ưu latency.

Ngoài ra, nên tận dụng prompt caching của provider cho phần instructions/schema ổn định, đo cache usage và cấu hình theo đúng model đang dùng. Prompt caching giúp tái sử dụng phần tính toán của prompt; nó không thay thế conversation memory. Hướng dẫn prompt caching.

Mình sẽ giữ model chính hiện tại trong vòng tối ưu đầu tiên. Sau đó mới benchmark model nhỏ hơn cho từng vai trò phụ; việc đổi model phải dựa trên chất lượng VI/EN và chi phí cho một kết quả hợp lệ.

6. Redis hữu ích, nhưng nên bổ sung cho một nhu cầu cụ thể.

Với project này, các vai trò đáng cân nhắc nhất của Redis là:

| Vai trò | Giá trị | Điều kiện |
|---|---|---|
| Cache context đã ghép | Giảm đọc và dựng lại context | Cùng context được dùng lại đủ nhiều |
| Cache kết quả đọc/tool | Giảm truy vấn lặp | Có TTL, source version và kiểm tra quyền |
| Rate limit phân tán | Kiểm soát request/model budget giữa nhiều process | Bắt đầu chạy nhiều API/worker |
| Điều phối tạm thời | Lease hoặc tín hiệu ngắn hạn | Có thiết kế recovery rõ ràng |

Các nhóm session, cache, rate limit và messaging đều là use case được Redis hỗ trợ. Tài liệu Redis.

Chi phí thực tế gồm thêm service, tài nguyên, invalidation, xử lý outage và kiểm thử isolation. Vì vậy, tiêu chí thêm Redis nên là giảm được một chi phí đã đo, thay vì có Redis rồi mới tìm dữ liệu để lưu.

Trong kiến trúc hiện tại, transcript, checkpoint quan trọng, proposal, approval và audit tiếp tục có bản chính thức trong PostgreSQL. Cache context cần được phân vùng theo tenant/user/conversation và không kéo dài retention của nguồn.

7. Retrieval nên xây theo nhu cầu tài liệu; lựa chọn mặc định của repo là Qdrant.

Mình phân biệt ba nhu cầu:

| Nhu cầu | Công nghệ phù hợp |
|---|---|
| Task nào trễ, ai phụ trách, deadline hiện tại | Query PostgreSQL qua application tools |
| Tìm tên gần đúng hoặc lỗi gõ | Cân nhắc PostgreSQL pg_trgm, vẫn xử lý tên mơ hồ |
| Tìm SOP, requirement, template, bài học theo ý nghĩa | Hybrid knowledge retrieval |

Đối với knowledge retrieval, hai lựa chọn đáng so sánh là:

| Tiêu chí | PostgreSQL + pgvector | Qdrant |
|---|---|---|
| Vận hành | Ít service hơn | Thêm service và đồng bộ index |
| Hybrid search | Kết hợp full-text và vector | Có dense/sparse và fusion |
| Quyền dữ liệu | Gần dữ liệu và RLS | Backend vẫn phải kiểm tra quyền, nguồn và version |
| Tài nguyên | Chia sẻ với database nghiệp vụ | Có thể tách tải retrieval |
| Phù hợp repository hiện tại | Cần quyết định sửa định hướng | Đã được chọn trong track I2 |

pgvector hỗ trợ vector search kết hợp PostgreSQL full-text; chất lượng truy vấn ANN có filter cần được benchmark. Tài liệu pgvector. Qdrant có hybrid queries và cơ chế partition/filter theo tenant.

Đề xuất của mình là giữ Qdrant làm lựa chọn cho I2, vì repo đã có định hướng rõ. Nếu muốn giảm số service bằng pgvector, nên đưa thành một quyết định kiến trúc có benchmark.

Chất lượng retrieval còn phụ thuộc rất lớn vào extraction, chunking, metadata, phiên bản tài liệu và embedding tiếng Việt/Anh. Chọn vector database trước khi có bộ câu hỏi đánh giá sẽ khó biết hệ thống tìm đúng hay chưa.

Track này vẫn cần điều kiện kích hoạt trong PLAN.md (PLAN.md:939). GraphRAG có gate riêng; hiện chưa có căn cứ từ lần rà này để ưu tiên nó.

8. Frontend nên tối ưu luồng dữ liệu trước khi thay framework.

Transcript hiện sort, gom nhóm, xử lý phiên bản proposal và render toàn bộ danh sách message. Xem transcript.tsx (frontend/src/features/assistant/transcript.tsx:28).

Mình đề xuất:

- Phân trang lịch sử bằng cursor.
- Hạn chế tải lại toàn bộ snapshot khi chỉ có một thay đổi.
- Dùng response đã xác thực từ backend để cập nhật TanStack Query khi phù hợp.
- Thêm TanStack Virtual nếu benchmark cho thấy render danh sách dài gây chậm.

TanStack Query hỗ trợ cập nhật cache từ mutation response; TanStack Virtual phục vụ danh sách dài. Query cache updates, Virtual.

Với proposal và approval, frontend vẫn chỉ phản ánh trạng thái backend đã xác nhận. Phân trang và virtualization phải giữ đúng phiên bản, trạng thái chỉ đọc và vị trí cuộn của người dùng.

9. Cần đo “chi phí để có kết quả đúng”, không chỉ token hoặc tốc độ một model call.

LangSmith đã có trong project, cùng số liệu input/output tokens và duration. Phần cần bổ sung là cách nối các phép đo thành toàn flow; usage hiện chưa có các trường riêng cho cached tokens trong contract chung.

Bộ đo mình đề xuất:

| Nhóm | Chỉ số cần theo dõi |
|---|---|
| Chất lượng Planning | Hiểu đúng mục tiêu, hỏi đúng khi thiếu, tỷ lệ draft qua verifier lần đầu |
| Memory | Giữ ràng buộc qua hội thoại dài, xử lý đúng thay đổi ý |
| Latency | Thời gian chờ queue, từng model call, thời gian có draft và thời gian hiển thị |
| Database | Query count, rows/bytes đọc, tổng thời gian SQL |
| Chi phí AI | Toàn bộ attempts, summary, repair và chi phí trên một draft hợp lệ |
| Retrieval | Recall, citation đúng nguồn/version, xử lý thiếu bằng chứng |
| Governance | Cross-tenant leakage và approval bypass bằng 0 trong bộ kiểm thử |

Có thể bổ sung Locust để đo tải API/worker bằng Python. Lượt đo đầu nên dùng model giả lập có độ trễ kiểm soát, dữ liệu hội thoại ngắn/dài và nhiều mức concurrency. Hosted-model evaluation chạy riêng để đánh giá chất lượng, tránh nhầm tốc độ mock với hiệu năng thật.

Thứ tự mình chọn để thực hiện:

| Thứ tự | Công việc | Lý do |
|---|---|---|
| 1 | Lập baseline; thu nhỏ query snapshot/event | Ít phụ thuộc mới, xác định đúng chi phí |
| 2 | Structured working memory và summary có nguồn | Cải thiện trực tiếp khả năng giữ ngữ cảnh |
| 3 | Giảm model call trung gian và đo prompt-cache usage | Tác động trực tiếp tới latency và chi phí |
| 4 | Hoàn thiện lease, rồi tăng concurrency có giới hạn | Tăng khả năng xử lý mà kiểm soát retry |
| 5 | Phân trang chat và cập nhật dữ liệu theo phần thay đổi | Giảm tải xuyên suốt frontend/backend |
| 6 | Thêm Redis cho use case đã chứng minh hiệu quả | Giữ chi phí vận hành tương xứng |
| 7 | Kích hoạt I2 và triển khai Qdrant hybrid | Mở rộng khả năng dùng tri thức nội bộ theo gate |

Slice đầu tiên đáng làm nhất là tách việc đọc toàn bộ conversation thành các truy vấn theo mục đích, đồng thời bổ sung phép đo. Kết quả của slice đó sẽ cho biết Redis có đáng thêm ngay hay lợi ích lớn hơn vẫn nằm ở context, model calls và worker.

----------------------
Archify
-------------------------
Skill over MCP
--------------------------