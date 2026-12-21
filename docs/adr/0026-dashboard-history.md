# Dashboard history and audit projections

Use a read-only owner-scoped projection across persistent agent runs, approval records and completed Workspace read attempts. Approval actions continue to use the existing review API and exact-payload controls. The dashboard links directly to the existing assistant, Workspace controls and account settings.

Migration 0009 adds a metadata table for previously ephemeral Gmail and Calendar workflows. The runner exposes its existing operation statuses and the projection keeps allowlisted tool names and status labels. Requests, audio, evidence, tool arguments, results, credentials and provider identifiers are excluded. Approval events come from the existing audit ledger. Agent detail can read the retained checkpoint to extract the same allowlisted metadata.

Workspace history is best effort. A short, independent transaction records the attempt after the workflow returns. A storage failure is logged as a generic operational warning and does not alter a valid workflow result. Rate-limit rejections that never reach tools avoid extra history writes. Existing external approval writes still use their transactional audit ledger.

History and audit use bounded, newest-first offset pagination. Concurrent inserts can shift a later page, so the UI offers an explicit refresh. Workspace metadata and approval events use a seven-day viewing horizon, and agent runs follow their current expiry. The schema introduces no provider integration. [Dashboard operations](../DASHBOARD.md)
