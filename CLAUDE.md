# Tax AI Project

## Session continuity (always follow)

At the START of every session, before doing anything else:
1. Read `current-status.md` and `session-log.md` from the memory directory (`C:\Users\User\.claude\projects\C--Users-User-Tax-AI-Project\memory\`).
2. Tell the user in 2–4 lines: when we last worked, where we left off, and the pending items.
3. Continue from there, or ask which pending item to pick up.

DURING and at the END of every piece of work:
- Add a dated entry to `session-log.md` for every user request and its outcome.
- Rewrite `current-status.md`: last updated date, where we left off, pending items, next step.
- Save any new facts, decisions or findings to the relevant memory file. Update existing files rather than duplicating them.

The user wants everything remembered. Nothing discussed should be lost between sessions.

## Key files
- Product tracker: `C:\Users\User\Downloads\exam-attestation-poc\exam-attestation-v2\docs\AI_Tax_Document_Workpaper_Product_Tracker.xlsx`

## Environment
- Python: use `py -P` (openpyxl lives in user site-packages) with `PYTHONIOENCODING=utf-8`.
