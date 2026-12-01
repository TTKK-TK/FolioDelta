# Compare DOCX files on GitHub Pages

The [public workbench](https://ttkk-tk.github.io/FolioDelta/workbench/) compares two files inside a dedicated browser worker. Drop the original in the left panel and its revision in the right panel. Each side has a revision view. The HTML download includes its styles, filters and search. The JSON download contains the full comparison model, including formula and picture fingerprints.

## Runtime and data flow

1. Opening the page loads the static interface from GitHub Pages. Choosing files still leaves their contents unread by the application. Pressing the comparison button starts a fresh worker.
2. The worker requests the published `pyodide@0.29.5` archive directly from the public npm registry. The compressed archive is **5,598,317 bytes (5.34 MiB)**. Native Fetch verifies its pinned SHA-512 integrity before any script runs. The worker also fetches FolioDelta’s existing Python zipapp and SHA-256 file from the site. At the time this feature was added, the zipapp was 106,265 bytes. Browsers may reuse cached assets. A first visit requires a network connection.
3. The npm request uses a fixed URL, sends no cookies or referrer and contains no document details. As with any download, npm receives ordinary network connection information such as the client IP. GitHub Pages serves the workbench and its files. No analytics script runs. The application makes no file upload or comparison API request.
4. After verifying the runtime and the zipapp, the worker initializes Python. The page then transfers the two file buffers and their display names to that worker. Pyodide reads from its in-memory filesystem. Runtime reads of its WebAssembly binary and Python standard library are served from the verified archive in memory.
5. The worker imports `read_docx`, `compare_documents` and `render_html` from the same published zipapp as the desktop version. It returns the generated HTML and JSON, then exits. The page revokes old download URLs on replacement or exit. Cancel stops the active worker, and a failed comparison leaves the previous successful result available.

The five runtime components used are `pyodide.js`, `pyodide.asm.js`, `pyodide.asm.wasm`, `python_stdlib.zip` and `pyodide-lock.json`. No optional Python packages are installed. The compressed runtime is retrieved from its publisher’s distribution and is not stored in this repository. Source, distribution metadata and license details are available from the [Pyodide release](https://github.com/pyodide/pyodide/releases/tag/0.29.5), [npm metadata with the archive integrity](https://registry.npmjs.org/pyodide/0.29.5), and [upstream license](https://github.com/pyodide/pyodide/blob/0.29.5/LICENSE).

## Limits and offline use

Each DOCX can be up to 32 MiB. Both documents together can contain 12,000 extracted blocks and 2,097,152 text characters. The two serialized reports together are capped at 25,165,824 characters. The browser stops a comparison after 90 seconds and gives a runtime download up to 120 seconds. The ordinary reader limits on XML, media and package expansion still apply. The browser needs workers, WebAssembly, secure-context Web Crypto and gzip DecompressionStream.

For a computer without npm access, or manuscripts above the browser-specific limits, download the [standalone Python zipapp](../downloads/foliodelta.pyz) and run `python foliodelta.pyz serve --open`. The desktop program works offline with Python 3.10 or later. A downloaded HTML report can be opened offline without Python.

## Reproduce the browser comparison

With Python 3.10+, Node.js 20+, Playwright 1.48+ and its Chromium installed, run:

```sh
node tools/pages-smoke.mjs
```

The smoke test serves the checkout on an available loopback port. It downloads the actual pinned runtime and compares the browser’s JSON model and full HTML against a separate desktop Python process. `PYTHON_BIN`, `PLAYWRIGHT_MODULE` and `BROWSER_BIN` can point to existing installations. Set `FOLIODELTA_PAGES_URL` to the **site root** with a trailing slash (for example `https://ttkk-tk.github.io/FolioDelta/`) to repeat the same checks against the deployed site. Use the matching repository revision and its synthetic examples.

| Input and view | Added | Removed | Modified | Moved | Equal |
| --- | ---: | ---: | ---: | ---: | ---: |
| Riverbank example, both accepted | 8 | 0 | 4 | 1 | 29 |
| Riverbank example, revision shown before tracked edits | 8 | 0 | 3 | 1 | 30 |
| Two charts, both accepted | 0 | 0 | 2 | 0 | 0 |

The checks use synthetic files only. They also exercise dragging and choosing files, opening a downloaded report offline, picture filtering, cancellation, a malformed DOCX, oversize input, a 12,001-paragraph file, a damaged runtime response, and a 320-pixel viewport. A request audit allows the static site resources and the pinned npm archive with GET, and rejects other URLs, request bodies and WebSockets.
