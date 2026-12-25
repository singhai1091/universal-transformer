# API suite

Runs against a **running** Parley over its public API: the Parley the suite starts (default) or an environment
from `environments.yaml` (`PARLEY_ENV`). See the test-automation README for both.

- `test_use_cases_api.py`: every runnable use case, through maker-checker, sent like the calling system would,
  reply compared with `expected.*`.
- `test_features_api.py`: the queue, very large files, output character sets, protected fields and key rotation,
  SFTP, client certificates, metrics and the background-jobs lease; Git pull requests checked and made live
  (a test Git host); data in French, Thai, Greek, Arabic and Chinese through five legacy encodings, the SWIFT
  character stop, fix rule and resend; incidents with where, why, the Envoy fix plan and a real webhook; Teams
  cards for fatal and critical payment incidents only (a stand-in Teams channel).

When a feature ships, add its end-to-end check here, through the API only, as a project team would use it.
