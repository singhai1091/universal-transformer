# UI suite

Playwright (headless Chromium) checks of the screens: sign in, open every menu entry and every Data maintenance
view, and fail on any script error or server error; Operations › Large files with a processed file; Git integration
settings and sync status; Fix characters and fix rules; the screens in each of the six languages and switching
between them; Incidents (list, the link to where it happened, a category change, Fix with Envoy resolving it, the
Teams rule editor). Screenshots go to
`test-automation/reports/ui/` (not committed; CI keeps them as an artifact).

Install once: `pip install playwright && python -m playwright install chromium`.
