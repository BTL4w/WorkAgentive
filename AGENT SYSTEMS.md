Với WorkAgentive, mình đề xuất tập trung vào 6 dự án open source, trong đó Deep Agents, Pydantic AI, OpenAI Agents SDK và OpenClaw là những nguồn đáng học nhất để cải tiến Agent Harness hiện tại.

Điều quan trọng là WorkAgentive đã có FastAPI, LangGraph, PostgreSQL, Orchestrator và Specialist Agents. Vì vậy, mục tiêu không phải thay toàn bộ framework, mà là kế thừa những cơ chế tốt nhất để xây dựng một Agentic Supervisor đáng tin cậy, có khả năng tự chọn công cụ, giao việc, quản lý context, xử lý lỗi và kiểm soát tác động lên dữ liệu nghiệp vụ.

## 1. Những dự án nên ưu tiên nghiên cứu

Đây là bảng xếp hạng theo mức độ phù hợp với WorkAgentive, không phải theo GitHub stars.

| Ưu tiên | Dự án             | Thành phần đáng học nhất                                    | Khuyến nghị           |
| ------- | ----------------- | ----------------------------------------------------------- | --------------------- |
| 1       | Deep Agents       | Middleware, subagents, context isolation, task planning     | Nghiên cứu sâu        |
| 2       | Pydantic AI       | Toolsets, hooks, dynamic tool filtering, validation         | Nghiên cứu sâu        |
| 3       | OpenAI Agents SDK | Agent loop, agents-as-tools, handoffs, guardrails, tracing  | Nghiên cứu sâu        |
| 4       | OpenClaw          | Tool policy, delegation lifecycle, sessions, plugins, hooks | Chọn lọc cơ chế       |
| 5       | LangGraph         | Checkpoint, durable execution, interrupts, state recovery   | Giữ làm nền tảng      |
| 6       | OpenAI Codex      | Agent runtime, streaming events, approvals, sandbox         | Học kiến trúc runtime |

Các lựa chọn này được hỗ trợ bởi mã nguồn và tài liệu chính thức. Đáng chú ý, Deep Agents được thiết kế trực tiếp trên LangGraph, trong khi Pydantic AI đã phát triển bộ capability dành riêng cho harness và durable execution.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://github.com\&sz=32)

GitHub+2



## 2. Cụ thể nên học và kế thừa những gì?

### Deep Agents — học cách tổ chức một harness hoàn chỉnh

LangChain / Python / MIT

Phù hợp trực tiếp với LangGraph

[GitHub](https://github.com/langchain-ai/deepagents?utm_source=chatgpt.com) · [Middleware architecture](https://github.com/langchain-ai/deepagents/blob/main/openwiki/architecture/middleware-stack.md?utm_source=chatgpt.com)

Đây là dự án mình khuyên đọc đầu tiên. Deep Agents không chỉ có agent loop mà còn tổ chức những capability cần thiết thành một middleware stack: planning, subagents, filesystem, summarization, skills và human approval.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://github.com\&sz=32)

GitHub+1



Với WorkAgentive, có ba ý tưởng đặc biệt giá trị.

Thứ nhất: Middleware thay vì nhồi toàn bộ logic vào Orchestrator.

Ví dụ, thay vì một hàm `run()` vừa gọi model, kiểm tra quyền, lựa chọn tools, xử lý lỗi, rồi tổng hợp kết quả, có thể tách thành các thành phần độc lập:

| Middleware             | Trách nhiệm trong WorkAgentive                             |
| ---------------------- | ------------------------------------------------------ |
| `ToolPolicyMiddleware` | Lọc tools theo role, project, phase và permission      |
| `BudgetMiddleware`     | Giới hạn tokens, tool calls, specialist handoffs       |
| `ContextMiddleware`    | Chọn evidence, tóm tắt history, tránh context overflow |
| `ApprovalMiddleware`   | Chặn mutation cần xác nhận                             |
| `TracingMiddleware`    | Theo dõi model calls, tool calls, handoffs và latency  |
| `RecoveryMiddleware`   | Phân loại lỗi và quyết định retry, repair hoặc dừng    |

Tên trên là thiết kế đề xuất cho WorkAgentive, không phải tên API được Deep Agents cung cấp.

Thứ hai: Context isolation. Khi Supervisor giao việc cho Risk Agent, specialist chỉ cần project facts, tiến độ, deadline và task dependencies liên quan. Nó không cần toàn bộ lịch sử chat, output của Planning Agent hay dữ liệu của project khác.

Thứ ba: Skills và progressive disclosure. Khi AI Project Reporter được phát triển, bạn có thể cung cấp cho nó một bộ hướng dẫn chuyên biệt về việc thu thập evidence, lập báo cáo và đánh giá trạng thái. Không cần nhét toàn bộ hướng dẫn này vào system prompt của tất cả agents.

Điểm cần tránh: TodoList của Deep Agents dành cho quá trình thực hiện công việc của agent. Nó không nên thay thế project plan, task hay workflow state đang được lưu trong PostgreSQL của WorkAgentive.

### Pydantic AI — học cách thiết kế hệ thống tool và hook

[GitHub](https://github.com/pydantic/pydantic-ai?utm_source=chatgpt.com) · [Toolsets](https://github.com/pydantic/pydantic-ai/blob/main/docs/toolsets.md?utm_source=chatgpt.com) · [Harness](https://github.com/pydantic/pydantic-ai/blob/main/docs/harness/index.md?utm_source=chatgpt.com)

Đây là nguồn mình đánh giá hữu ích nhất cho việc refactor Planning Agent đang có 9 tools.

Pydantic AI có `FilteredToolset`, `PreparedToolset`, `ApprovalRequiredToolset`, cùng các capability hooks để thay đổi cách agent truy cập và thực thi công cụ.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://github.com\&sz=32)

GitHub+3



Ví dụ, giả sử Planning Agent có ba tool:

- `read_project_context`
- `generate_plan_draft`
- `apply_approved_plan`

Nếu đang trong giai đoạn thu thập thông tin, model chỉ nên thấy các tool đọc. Khi đủ dữ kiện, nó được dùng tool tạo bản nháp. Còn `apply_approved_plan` chỉ được thực thi khi backend đã xác minh approval và trạng thái bản nháp.

Điều này tạo ra hai lớp kiểm soát khác nhau:

Tool visibility: Model được nhìn thấy những tool nào trong lần gọi hiện tại?

Tool authorization: Backend có thực sự cho phép thực hiện tool với arguments cụ thể hay không?

Đây là hai cơ chế phải tồn tại độc lập. Chỉ ẩn tool khỏi model không đủ để bảo vệ dữ liệu.

Một ý tưởng rất đáng kế thừa nữa là Capability composition. Bạn có thể định nghĩa một `PlanningCapability` chứa hướng dẫn, toolset, output schema, validation và hooks, thay vì rải những thành phần này khắp hệ thống.

Pydantic AI Harness hiện cũng có planning, subagents, context management và step persistence. Tuy nhiên, bộ Harness vẫn có API 0.x có thể thay đổi giữa các minor release, nên với WorkAgentive mình ưu tiên học thiết kế hơn là phụ thuộc trực tiếp vào toàn bộ package.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://github.com\&sz=32)

GitHub+1



### OpenAI Agents SDK — học mô hình Supervisor quản lý Specialist

[GitHub](https://github.com/openai/openai-agents-python?utm_source=chatgpt.com) · [Agent orchestration](https://github.com/openai/openai-agents-python/blob/main/docs/multi_agent.md?utm_source=chatgpt.com)

Trong SDK này có hai kiểu orchestration khác nhau: `Agents as tools`, nơi manager giữ quyền điều khiển, và `Handoffs`, nơi specialist nhận quyền xử lý cuộc hội thoại.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://github.com\&sz=32)

GitHub+1



Với kiến trúc hub-and-spoke của WorkAgentive, mình ưu tiên học Manager / Agents-as-tools, chứ không phải handoff tự do.

Ví dụ Supervisor nhận yêu cầu:

> Lập lại kế hoạch cho dự án Website A, kiểm tra rủi ro trễ hạn và đề xuất người phụ trách phù hợp.

Supervisor có thể lựa chọn Planning Agent, Risk Agent và Work Intelligence Agent, nhận kết quả dưới dạng typed output, sau đó tổng hợp phản hồi.

Tuy nhiên, chuyên gia chỉ nên trả về kết quả và evidence; nó không tự chuyển quyền cho agent khác. Mọi delegation vẫn đi qua Supervisor.

Nên đọc thêm phần [Human-in-the-loop](https://github.com/openai/openai-agents-python/blob/main/docs/human_in_the_loop.md?utm_source=chatgpt.com) và [Tracing](https://github.com/openai/openai-agents-python/blob/main/docs/tracing.md?utm_source=chatgpt.com) để học cách quản lý approval, trạng thái tạm dừng và theo dõi agent run.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://github.com\&sz=32)

GitHub+1



Điểm cần tránh: không cần nhúng thêm Agents SDK làm runtime bên trong LangGraph chỉ để có `Agent.as_tool()`. Bạn có thể học pattern và triển khai typed specialist invocation bằng graph hiện tại.

### OpenClaw — học delegation lifecycle và tool policy

[GitHub](https://github.com/openclaw/openclaw?utm_source=chatgpt.com) · [Subagents](https://github.com/openclaw/openclaw/blob/main/docs/tools/subagents.md?utm_source=chatgpt.com) · [Hooks](https://github.com/openclaw/openclaw/blob/main/docs/plugins/hooks.md?utm_source=chatgpt.com)

OpenClaw đáng đọc vì nó giải quyết nhiều vấn đề mà các demo multi-agent thường bỏ qua: spawn subagent, theo dõi session, giới hạn quyền, nhận kết quả, hủy công việc và quản lý vòng đời delegation.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://github.com\&sz=32)

GitHub+1



Đối với WorkAgentive, mình muốn kế thừa khái niệm `DelegationRun` có trạng thái và định danh riêng, thay vì Supervisor đơn giản `await specialist.run()` mà không có thông tin để khôi phục.

Một specialist invocation nên ghi lại `run_id`, `parent_run_id`, `specialist_id`, `status`, `attempt`, `deadline`, `context_refs`, `result_ref` và lỗi nếu có.

Nhờ đó, Supervisor biết specialist nào đang chạy, hoàn tất, thất bại hoặc phải dừng, và có thể tiếp tục tổng hợp khi một số nhánh đã hoàn thành.

Cảnh báo quan trọng: OpenClaw công khai rằng một gateway được thiết kế cho một trust boundary, không phải một lớp cách ly an toàn giữa nhiều tenant không tin cậy nhau. Vì WorkAgentive quản lý project và quyền truy cập của nhiều người dùng, bạn phải giữ authorization và tenant isolation tại backend riêng, không sao chép giả định bảo mật của OpenClaw.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://docs.openclaw.ai\&sz=32)

OpenClaw+1



### LangGraph — tiếp tục làm execution runtime

[GitHub](https://github.com/langchain-ai/langgraph?utm_source=chatgpt.com) · [Persistence](https://github.com/langchain-ai/docs/blob/main/src/oss/langgraph/persistence.mdx?utm_source=chatgpt.com) · [Interrupts](https://github.com/langchain-ai/docs/blob/main/src/oss/langgraph/interrupts.mdx?utm_source=chatgpt.com)

LangGraph vẫn là lựa chọn phù hợp cho kiến trúc hiện tại. Checkpoint và interrupt cho phép tạm dừng, lưu graph state và tiếp tục xử lý, đặc biệt hữu ích khi WorkAgentive phải đợi người dùng xác nhận kế hoạch.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://github.com\&sz=32)

GitHub+1



Tuy nhiên, có một điểm phải phân biệt:

Checkpoint một graph không đồng nghĩa với transaction an toàn cho dữ liệu nghiệp vụ.

Ví dụ, sau khi tạo thành công 10 task trong database, worker bị crash trước khi đánh dấu graph node hoàn tất. Nếu retry không có idempotency, hệ thống có thể tạo trùng 10 task.

Do đó, cần tiếp tục dùng database constraints, idempotency keys, transaction và trạng thái nghiệp vụ được lưu bền vững.

### OpenAI Codex — học cách đóng gói agent runtime thành một service

[GitHub](https://github.com/openai/codex?utm_source=chatgpt.com) · [Codex as a platform](https://developers.openai.com/blog/codex-as-a-platform?utm_source=chatgpt.com)

Codex rất đáng học nếu bạn quan tâm đến agent harness đúng nghĩa, không chỉ agent framework.

Bài viết chính thức tháng 8/2026 trình bày Codex như một open-source agent harness có khả năng giữ conversation state, stream events, thực thi tools, quản lý sandbox và yêu cầu approval. Giao diện app-server cho phép ứng dụng khác điều khiển vòng đời của agent.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://developers.openai.com\&sz=32)

OpenAI Developers



Với WorkAgentive, mình đặc biệt quan tâm đến sự phân tách:

- Application sở hữu giao diện, dữ liệu và quyền.
- Agent runtime sở hữu model/tool loop.
- Execution environment sở hữu môi trường chạy công cụ.

Đó là nguyên tắc tốt để giữ AI layer độc lập với nghiệp vụ.

Nhưng Codex được tối ưu mạnh cho coding workflows. WorkAgentive chủ yếu quản lý task, project và quyết định nghiệp vụ, nên mình không khuyên tích hợp nguyên Codex runtime vào hệ thống.

## 3. Hai dự án bổ sung cũng rất đáng đọc

[OpenCode Logo PNG & SVG Vector](https://images.openai.com/static-rsc-4/TNpLH8bHagHI-_YFOzUf_sIJ6cf07Onw20-nN1XcpKzagOTAsaC5ptwlSnqdhAQkRiYcTgnn57nEkqHFZseQVhOH0W8jmfYUxbNRahIlsDE5KoaSGNpZPkNa4FPuFP2Vy3Ggsx43J9cofi88c6h1UbIq_1d4QMzGt4Ks0Q35e3I?purpose=inline)

OpenCode

[GitHub](https://github.com/anomalyco/opencode?utm_source=chatgpt.com). Đáng học về `allow / ask / deny`, phân quyền theo từng agent, cơ chế ngăn vòng lặp tool và quyền tạo subagents. Rất phù hợp khi thiết kế tool policy của WorkAgentive.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://opencode.ai\&sz=32)

OpenCode+1



[OpenHands — Coding Agents | AI Landscape](https://images.openai.com/static-rsc-4/PAYKgXPwTL_-02RxjiwhQLywd-NsHf57Wk6-pdCYvqNKkfoy-0F094e2tJww4JDBGtFmg6C1XqOLcBuvhXF2g4Oa71tQPT1gKO7xStitMLkY0VMwyIupz4c8P5GbfygZlINzx_EnnFNlCaTCsNDt2ev06-X3BqeTvHhmchMRWw8?purpose=inline)

OpenHands Software Agent SDK

[GitHub](https://github.com/OpenHands/software-agent-sdk?utm_source=chatgpt.com). Đáng học về Agent Server, event streaming, workspace isolation và phân tách SDK/backend/frontend. Phù hợp hơn nếu WorkAgentive có chức năng tự động hóa tác vụ kỹ thuật hoặc thực thi code về sau.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://github.com\&sz=32)

GitHub



Một dự án nổi tiếng khác là AutoGen của Microsoft, nhưng repository này đã được archive. Nếu muốn nghiên cứu hướng orchestration của Microsoft, nên xem [Microsoft Agent Framework](https://github.com/microsoft/agent-framework?utm_source=chatgpt.com) thay vì xây mới trên AutoGen.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://github.com\&sz=32)

GitHub+1



## 4. Kiến trúc harness mình sẽ xây cho WorkAgentive

Đề xuất: Hybrid Agentic Supervisor

FastAPI / Conversation Gateway

Auth · User message · Project context

Agentic Supervisor

LLM chọn specialist và lập kế hoạch delegation

Agent Registry

Tool Policy

Context Manager

Budget & Retry

Approval Gate

Trace & Evidence

Planning Agent

Risk Agent

Reporter Agent

Application Services + PostgreSQL

Source of truth · RLS · Versioning · Idempotency · Audit

Một contract có thể bắt đầu như sau. Đây là code thiết kế đề xuất, không phải API của các framework vừa nêu.

```
from typing import Literalfrom pydantic import BaseModel, Fieldclass SpecialistRequest(BaseModel):    specialist: Literal["planning", "risk", "reporter"]    objective: str    project_id: str    context_refs: list[str]    constraints: list[str] = []    max_tool_calls: int = Field(ge=1, le=20)class SpecialistResult(BaseModel):    status: Literal["completed", "needs_input", "failed"]    summary: str    evidence_refs: list[str]    artifact_refs: list[str]    proposed_actions: list[dict]
```

Ở đây, `proposed_actions` là các đề xuất. Chúng không tự động trở thành thay đổi trong database. Phần áp dụng thay đổi phải đi qua business service, kiểm tra quyền, approval, tính hợp lệ và idempotency.

Một trường hợp thực tế:

Người dùng yêu cầu thay đổi deadline dự án Website A. Supervisor gọi Planning Agent để tạo bản kế hoạch sửa đổi, Risk Agent để đánh giá tác động, rồi tổng hợp thành một draft. Khi người dùng duyệt, backend xác minh rằng project vẫn ở đúng version trước khi áp dụng thay đổi.

Nếu dữ liệu đã thay đổi trong lúc chờ phê duyệt, hệ thống phải yêu cầu refresh hoặc lập draft mới, không được áp dụng kế hoạch cũ một cách mù quáng.

Đây là nơi WorkAgentive khác một chatbot multi-agent đơn thuần.

## 5. Thứ tự kế thừa thực tế

| Giai đoạn | Việc nên làm                                                   | Học từ                               |
| --------- | -------------------------------------------------------------- | ------------------------------------ |
| P0        | Tách tool registry, tool visibility và tool authorization      | Pydantic AI, OpenCode                |
| P0        | Chuyển Supervisor sang chọn specialist động, giữ typed handoff | OpenAI Agents SDK                    |
| P1        | Chuẩn hóa run lifecycle, budgets, retry và stop conditions     | OpenClaw                             |
| P1        | Checkpoint, approval, resume và idempotency                    | LangGraph                            |
| P1        | Context isolation và compaction                                | Deep Agents                          |
| P2        | Middleware hooks, tracing và eval theo agent/tool trajectory   | Deep Agents, Pydantic AI, Agents SDK |
| P2        | Streaming progress events chuẩn hóa cho frontend               | Codex app-server                     |

Để đánh giá có thực sự tốt hơn hệ thống hiện tại, mình sẽ xây một bộ test gồm routing đúng specialist, chặn tool không có quyền, không tạo mutation trùng sau retry, resume sau crash, handling khi thiếu dữ liệu và khả năng tổng hợp kết quả từ nhiều specialist. Đồng thời so sánh latency, token cost và tỉ lệ hoàn thành task với baseline hiện tại.

Điều này có giá trị hơn việc chỉ chứng minh WorkAgentive có nhiều agents.

## 6. Kết luận cho WorkAgentive

Nếu chỉ có thời gian nghiên cứu sâu ba codebase, mình chọn:

Deep Agents để học tổ chức harness và context/delegation; Pydantic AI để học toolsets, lifecycle hooks và validation; OpenAI Agents SDK để học manager orchestration cùng tracing và approval.

Sau đó dùng OpenClaw và OpenCode làm tài liệu tham khảo cho execution policy, còn LangGraph tiếp tục đảm nhiệm stateful runtime. Codex thích hợp để học cách xây một agent runtime có giao diện tích hợp với ứng dụng.

Mình sẽ không đề xuất rewrite WorkAgentive sang CrewAI, AutoGen, một swarm framework khác hay lồng thêm nhiều agent runtimes chỉ vì chúng cung cấp sẵn subagents. Đối với một sản phẩm AI-native work management, đóng góp kỹ thuật có giá trị nhất là biến Orchestrator hiện tại thành một harness nhỏ gọn, có khả năng mở rộng nhưng vẫn kiểm soát được mọi hành động nghiệp vụ.&#x20;