# T55 · Single-task decomposition

At 04af0e9 tasks have estimates, assignees, milestones, dependencies and
acceptance criteria. Confirmed observations can include remaining hours.
There is no parent link. T54 moves a whole task. Its baseline leaves 8 hours
of overload when the 14-hour task cannot fit either 6-hour opening. With
room for the whole task the baseline already clears the overload.

Run from backend with `uv run pytest -q tests/test_decomposition.py`.
Compare against that baseline using a 6/4/4 split. Preserve total effort,
week, milestone and due date. Verify skills, load and dependency order.
For started work check confirmed remaining hours and keep prior work on
the original record. Check incomplete descriptions, past dates, cycles,
unknown capacity, unrelated tenants, permission revocation, stale evidence,
duplicate decisions and failure after a partial insert. Advice must have no
approval action. Review must show the complete proposal before any mutation.

## Local UI check on 2 January 2027

Apply migration 0068_task_parts to the January demo after week 4. From the
repository root run `psql -v ON_ERROR_STOP=1 -d work_management_demo_20270101 -f ai/evaluations/t55/seed_demo_week5.sql`
with the demo connection settings. The script refuses a different database
or an unrelated fifth week. Use the project manager in a new conversation
per case. The fixture requires a date on or before 29 January 2027.

1. Dự án Hải Đăng Logistics tuần 5, hãy chia công việc “Đối soát dữ liệu ba miền” thành đúng 3 việc thành phần theo từng miền và phân bổ lại cho đội để hết quá tải. Giữ nguyên hạn và tổng giờ. Chỉ mô phỏng, không tạo thẻ.
2. Repeat the first case with the last sentence replaced by “Lập thẻ duyệt chia việc để tôi xem trước, chưa thực hiện.”
3. Hãy tự tìm cách cân bằng tải tuần 5 cho toàn đội Hải Đăng Logistics. Ưu tiên đổi người nguyên việc trước, nếu không đủ chỗ thì có thể chia một việc và phân bổ lại. Chỉ mô phỏng, giữ nguyên deadline, không tạo thẻ.

In the first two runs after correcting routing, Quân kept the 6-hour
northern report and Trang received the two 4-hour reports. Quân went from
48 to 40 hours and Trang from 28 to 36. Only the second case produced a
pending card. Leave it pending to preserve the fixture. Approval, duplicate
decisions and rollback are exercised in the isolated database by
`backend/tests/test_week_move_approval_integration.py`.

The third case checks whether Assignment tries whole transfers first and
Planning then decomposes just the selected task. Early trials mixed the
two scope fields or tried to decompose the entire balancing request.
The final live run rendered the three regional reports and the same loads
without a card. A follow-up request for additional whole-task evidence
was inconclusive. The preview does not establish global optimality.
Keep these broad requests in regression testing alongside named tasks.

## Scope

One task can yield 2–6 parts with whole-hour estimates in its original
week. Each part retains the required skills. For work in progress the
confirmed remainder is allocated and prior estimated progress stays on
the parent. Weekly capacity alone cannot verify daily sequencing. Review
the deliverables and ordering before applying. Complete the parent manually
after finishing the parts.
