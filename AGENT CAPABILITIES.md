# Capability metadata và ngữ cảnh agent

System message của Orchestrator trong `tool_loop` bắt đầu theo thứ tự Global Instructions → Agent Instructions → Capabilities. Phần Capabilities có một đoạn giới thiệu ngắn, sau đó là danh sách YAML `capabilities`. Mỗi mục chỉ có `id` và `description`. Runtime lấy mô tả từ `delegation_summary` của các Specialist đủ điều kiện. Các hướng dẫn bổ sung của từng bước theo sau phần này. [Prompt Orchestrator](ai/src/work_management_ai/agents/orchestrator/prompts/conversation_v1.py) · [Danh sách Specialist đủ điều kiện](ai/src/work_management_ai/runtime/delegation.py)

Khi cần giải thích một capability cụ thể, Capability Discovery dự kiến lấy thông tin theo ID, ví dụ `get_agent_capabilities(agent_id="planning")`. Planning Agent nhận hướng dẫn theo vai trò và các chi tiết liên quan đến việc được giao.

## Ma trận field dự kiến

`✓` là field được cung cấp cho thành phần tương ứng. `—` là field được lược khỏi phần dữ liệu đó. `Khi cần` là field được lấy theo yêu cầu hiện tại. Cột Runtime chỉ dữ liệu runtime có thể truy cập từ các nguồn tương ứng.

| Field | Orchestrator mặc định | Capability Discovery | Planning Agent | Runtime |
| --- | --- | --- | --- | --- |
| `schema_version` | — | — | — | ✓ |
| `id` | ✓ | ✓ | ✓ | ✓ |
| `name` | — | ✓ | ✓ | ✓ |
| `description` | ✓ | ✓ | ✓ | ✓ |
| `instructions` | — | — | Nội dung file | ✓ |
| `capabilities.id` | — | ✓ | ✓ | ✓ |
| `capabilities.name` | — | ✓ | ✓ | ✓ |
| `capabilities.description` | — | ✓ | ✓ | ✓ |
| `when_to_use` | — | ✓ | Khi cần | ✓ |
| `when_not_to_use` | — | ✓ | Khi cần | ✓ |
| `examples` | — | Khi cần | Khi cần | ✓ |
| `side_effect` | — | Khi cần | Khi cần | ✓ |
| `skill_refs` | — | — | Skill metadata | ✓ |
| `tags` | — | — | — | ✓ |

## Nguồn dữ liệu trong repo

- `agent.yaml` và `agent.v2.yaml` khai báo `schema_version`, `agent.id`, `agent.name`, các ID capability và cấu hình runtime như quyền, allowlist và phê duyệt. [Manifest của Planning](ai/src/work_management_ai/agents/planning/agent.v2.yaml) · [Schema runtime](ai/src/work_management_ai/runtime/manifests.py)
- `capabilities.yaml` dùng `agent_id` để liên kết với manifest runtime. File chứa `description` cấp agent và mô tả chi tiết cho từng capability. Trong bảng, các field từ `when_to_use` đến `tags` thuộc từng mục `capabilities[]`. [Capability metadata của Planning](ai/src/work_management_ai/agents/planning/capabilities.yaml)
- Planning lấy hướng dẫn vai trò từ prompt và tra skill theo metadata đã đăng ký. Nội dung hướng dẫn của skill nằm trong `SKILL.md`. [Prompt Planning](ai/src/work_management_ai/agents/planning/prompts/system_v1.py) · [Manifest skill tạo kế hoạch](ai/src/work_management_ai/skills/create_project_plan/skill.yaml)

Ma trận mô tả thiết kế cho bước tích hợp Capability Discovery. Catalog hiện tại lấy dữ liệu định tuyến từ registry. Khi tích hợp `get_agent_capabilities`, tool cần dùng quyền và trạng thái kích hoạt từ runtime để lọc kết quả. `side_effect` mô tả tác động của capability, còn quyền thực thi và phê duyệt do runtime quyết định. [Agent registry](ai/src/work_management_ai/runtime/agent_registry.py)
