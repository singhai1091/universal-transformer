# API suite (next)

Runs the same use cases against a **running** Parley over its public API, so it can test any
environment in `environments.yaml` (local, Render, a client's test environment) and, later, the
Spring Boot version (roadmap item 12) with the same tests.

Planned flow per use case: sign in → propose `integration.yaml` as a change → approve it as the
checker → send `input.*` to `/api/v1/ingest/<id>` → compare the response with `expected.*` →
check the message, its timeline and the audit log → clean up.
