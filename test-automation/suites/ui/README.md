# UI suite

Playwright (headless Chromium) checks of the screens: sign in, open every menu entry and every Quality view, and
fail on any script error or server error; Quality › Large files with a processed file. Screenshots go to
`test-automation/reports/ui/` (not committed; CI keeps them as an artifact).

Install once: `pip install playwright && python -m playwright install chromium`.
