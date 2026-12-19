# API suite

Runs against a **running** Parley over its public API: the Parley the suite starts (default) or an environment
from `environments.yaml` (`PARLEY_ENV`). See the test-automation README for both.

- `test_use_cases_api.py`: every runnable use case, through maker-checker, sent like the calling system would,
  reply compared with `expected.*`.
- `test_features_api.py`: the queue, very large files, output character sets, protected fields and key rotation,
  SFTP, client certificates, metrics and the background-jobs lease.

When a feature ships, add its end-to-end check here, through the API only, as a project team would use it.
