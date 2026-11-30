# Capability metadata và ngữ cảnh agent

System message của Orchestrator trong `tool_loop` bắt đầu theo thứ tự Global Instructions → Agent Instructions → Capabilities. Phần Capabilities có một đoạn giới thiệu ngắn, sau đó là danh sách YAML `capabilities`. Mỗi mục chỉ có `id` và `description`. Runtime lấy mô tả từ `delegation_summary` của các Specialist đủ điều kiện. Các hướng dẫn bổ sung của từng bước theo sau phần này. [Prompt Orchestrator](ai/src/work_management_ai/agents/orchestrator/prompts/conversation_v1.py) · [Danh sách Specialist đủ điều kiện](ai/src/work_management_ai/runtime/delegation.py)

Khi người dùng hỏi một Specialist có thể làm gì, Orchestrator có thể gọi `get_agent_capabilities(agent_id="planning")`. Tool chỉ đọc `capabilities.yaml` của Specialist đủ điều kiện theo role và trạng thái kích hoạt của phiên. Kết quả gồm `agent_id` và `capabilities`, mỗi mục có `id`, `name`, `description`, `when_to_use`, `when_not_to_use` và `side_effect`. Nếu Specialist không khả dụng, kết quả có `capabilities: []`. [Tool manifest](ai/src/work_management_ai/tools/agent_capabilities/tool.yaml)

## Ma trận field dự kiến

`✓` là field được cung cấp cho thành phần tương ứng. `—` là field được lược khỏi phần dữ liệu đó. `Khi cần` là field được lấy theo yêu cầu hiện tại. Cột Runtime chỉ dữ liệu runtime có thể truy cập từ các nguồn tương ứng.

| Field | Orchestrator mặc định | Capability Discovery | Planning Agent | Runtime |
| --- | --- | --- | --- | --- |
| `schema_version` | — | — | — | ✓ |
| `id` | ✓ | ✓ | ✓ | ✓ |
| `name` | — | — | ✓ | ✓ |
| `description` | ✓ | — | ✓ | ✓ |
| `instructions` | — | — | Nội dung file | ✓ |
| `capabilities.id` | — | ✓ | ✓ | ✓ |
| `capabilities.name` | — | ✓ | ✓ | ✓ |
| `capabilities.description` | — | ✓ | ✓ | ✓ |
| `when_to_use` | — | ✓ | Khi cần | ✓ |
| `when_not_to_use` | — | ✓ | Khi cần | ✓ |
| `examples` | — | — | Khi cần | ✓ |
| `side_effect` | — | ✓ | Khi cần | ✓ |
| `skill_refs` | — | — | Skill metadata | ✓ |
| `tags` | — | — | — | ✓ |

## Nguồn dữ liệu trong repo

- `agent.yaml` và `agent.v2.yaml` khai báo `schema_version`, `agent.id`, `agent.name`, các ID capability và cấu hình runtime như quyền, allowlist và phê duyệt. [Manifest của Planning](ai/src/work_management_ai/agents/planning/agent.v2.yaml) · [Schema runtime](ai/src/work_management_ai/runtime/manifests.py)
- `capabilities.yaml` dùng `agent_id` để liên kết với manifest runtime. File chứa `description` cấp agent và mô tả chi tiết cho từng capability. Trong bảng, các field từ `when_to_use` đến `tags` thuộc từng mục `capabilities[]`. [Capability metadata của Planning](ai/src/work_management_ai/agents/planning/capabilities.yaml)
- Planning lấy hướng dẫn vai trò từ prompt và tra skill theo metadata đã đăng ký. Nội dung hướng dẫn của skill nằm trong `SKILL.md`. [Prompt Planning](ai/src/work_management_ai/agents/planning/prompts/system_v1.py) · [Manifest skill tạo kế hoạch](ai/src/work_management_ai/skills/create_project_plan/skill.yaml)

Ở cột Capability Discovery, ID cấp agent được trả dưới tên `agent_id`. `side_effect` mô tả tác động của capability được tra cứu. Runtime quyết định quyền thực thi và yêu cầu phê duyệt nếu người dùng muốn thực hiện capability đó. [Agent registry](ai/src/work_management_ai/runtime/agent_registry.py)
