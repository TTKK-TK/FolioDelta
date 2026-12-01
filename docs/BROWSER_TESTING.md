# Browser smoke test

The test opens an isolated, headless Chromium session and uses only the fictional Word files in `examples/`. It starts FolioDelta on an available loopback port, submits the two files, then checks the returned report in the same sandboxed iframe used by the workbench.

## Run

Use Node.js 20 or later, Python 3.10 or later, and Playwright 1.48 or later with a compatible Chromium build. Playwright is an optional testing tool. If it is installed in a separate environment, point `PLAYWRIGHT_MODULE` to that module directory.

```sh
node tools/browser-smoke.mjs
```

| Environment variable | Purpose |
| --- | --- |
| `PYTHON_BIN` | Python executable for the local server. The default is `python` on Windows and `python3` elsewhere. |
| `FOLIODELTA_TEST_URL` | Use an existing loopback workbench, for example `http://127.0.0.1:8123/`. The test leaves this server running. |
| `PLAYWRIGHT_MODULE` | Optional path to an existing Playwright installation. The default is the resolvable package `playwright`. |
| `BROWSER_BIN` | Optional path to Chromium or chrome-headless-shell. The default is Playwright's Chromium build. |
| `FOLIODELTA_SCREENSHOT_DIR` | Optional output directory for screenshots of the desktop workbench, mobile layout and offline report. |

## Coverage

- Compares both accepted views, both original views, and an original baseline against an accepted revision. The example's 08:30 meeting appears in every report, while the 09:00 revision appears only in accepted revisions.
- Checks the embedded report's styles, modification and formula filters, text search, clearing filters, and navigation to the next row. Page errors and Content Security Policy violations fail the test.
- Downloads the actual HTML, opens it through a local file URL in a fresh offline context, and repeats the filter and navigation checks.
- Submits a plain text file, checks the expected 422 response, then uses the prior report and download link again.
- Checks horizontal fit at 320 and 390 CSS pixels for the workbench and embedded report, and at 320 pixels for the standalone report. These are browser viewport tests.
- Checks the picture filter in an actual workbench comparison and in the public sample report opened offline. The first chart's two SHA-256 values differ; the second chart retains its file hash while its alternative text changes. The report contains no image elements.
- Uses the link fixture to inspect four changed rows, verify all target labels are inert, and check the mobile frame width. The request audit blocks unexpected destinations and WebSockets. All six file submissions go only to the local comparison route.
