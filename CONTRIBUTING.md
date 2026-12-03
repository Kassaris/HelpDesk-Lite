# Contributing to HelpDesk Lite

One pull request per feature. Every PR is reviewed by another team member before it is merged into `main`.

## Quality

### Before opening a PR
- Run the unit tests. All must pass:
  `uv run --system-certs pytest tests/test_rules.py -v`
- If you change the decision rules (`rules.py`), add or update a test for the new behaviour.

### Before merging changes to rules, prompts or retrieval
- Run the evaluation and compare it with the last run on `main`:
  `uv run --system-certs python evals/evaluate.py`
- Results: LangSmith -> Datasets & Experiments -> `helpdesk-lite-eval`.
- A PR must not lower `correct_action` or `correct_outage`.

### Official evaluation runs
- Run on `main` with everything committed (the Revision ID must not end in `-dirty`).
- Start from an empty tickets table (the script stops otherwise):
  `docker compose exec postgres psql -U helpdesk -d helpdesk -c "TRUNCATE tickets RESTART IDENTITY;"`
- Use 3 repetitions (the default), because the model does not always answer the same way.

### After resolving a merge conflict
- Check the diff of the merge commit before pushing, so no earlier fix is lost
  (merge `2b706b5` once reverted `rules.py` to an old version).
- Run the unit tests again.