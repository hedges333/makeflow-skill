# Target 40 Critic Rubric: Strict Embedded C Template Pack

Apply this original MIT rubric alongside Makeflow's Six Pillars Adversarial Review whenever `strict-embedded-c-template` is active.

## Embedded C Verification Checklist

1. **Static Memory Discipline**: Confirm zero post-initialization dynamic heap calls (`malloc`, `calloc`, `realloc`, `free`) appear in control paths.
2. **Bounded Control Flow**: Verify every hardware polling loop and retry loop enforces an explicit finite iteration bound with deterministic timeout handling.
3. **Explicit Function Size and Cohesion**: Confirm every modified C function stays compact, readable, and within the 60-line gate budget.
4. **Checked Error Returns**: Verify every non-void helper return value is checked or explicitly documented at the call site.
5. **Strict Waiver Accountability**: Reject any unwaived strict violation and confirm any waiver carries a human approver, rationale, and expiration date within 30 days.
