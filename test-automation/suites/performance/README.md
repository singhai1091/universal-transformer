# Performance suite

- `large_files.py`: the large-file benchmark (roadmap item 20). `--size 5GB` (or 20GB, 100GB) on the instance size
  being quoted; results are appended to `test-automation/reports/performance/large-files.md` with the machine's
  CPU and memory. A 10 MB run on every test run keeps it working.
- Still to come: messages per second per instance for the published benchmark (roadmap item 11), later comparing
  Python and Spring Boot.
