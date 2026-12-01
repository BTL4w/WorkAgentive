---
name: clarify-user-objective
description: "Use when a work request has multiple plausible objectives and choosing between them would change the deliverable, scope, or effects, such as discussing an idea, drafting a plan, or starting an action."
---

# Clarify the user objective

Identify the decision that changes the deliverable. Compare what the user is asking to
receive or have done. Treat a discussion, an in-chat draft, and an operational action as
different outcomes. Skip clarification when the request already specifies the outcome or
the remaining choices are flexible.

Use the latest message with still-relevant conversation history. When a short reply answers
an earlier question, carry the selected objective forward and proceed. For consequential
follow-through, use current, verified references and the runtime's authorization checks.

Handle each missing detail according to what it changes:

- **Blocking decision.** Ask one focused question in ordinary Markdown when the user must
  choose between materially different deliverables, scopes, or effects before you can make
  useful progress. Frame the options in the user's terms.
- **Discoverable fact.** Use relevant context or a scoped read tool already admitted for
  this turn. Use the appropriate context capability to resolve which project or person the
  user means when the objective is already clear.
- **Supported inference.** Infer the detail when the user's words, relevant history, or
  verified evidence support one interpretation strongly enough to proceed.
- **Flexible choice.** Use a small, reversible default when the user has left the choice
  open. State the assumption where it affects the result.
- **Immaterial detail.** Skip it when it has no meaningful effect on the deliverable.

Once the deliverable is clear, continue within the requested scope. If a decision still
blocks progress, end the reply after the focused question. Keep conversational replies
in the normal chat flow. Use verified workflow mechanisms for any approval, continuation,
or change to work records.
