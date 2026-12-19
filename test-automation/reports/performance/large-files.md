# Large-file benchmark results

Written by `test-automation/suites/performance/large_files.py`. A fictional payments CSV with five mapped fields (one date reformat, one upper-case) and a control total, one worker, encrypted chunk storage, delivered to a folder. Not a published benchmark until it is run on the instance size we quote.

| When | Machine | Size | Records | Chunk | Time | Records/s | MB/s | Peak memory | Checked |
|---|---|---|---|---|---|---|---|---|---|
| 2026-12-19 02:33 UTC | 2 CPU cores, 8 GB memory, Linux x86_64, Python 3.13.18 | 1,024 MB | 14,753,686 | 10,000 | 7.8 min | 31,382 | 2.2 | 117 MB | ✔ |
