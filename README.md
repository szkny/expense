# Expense

A household expense tracking application that runs on Termux.
It features receipt scanning via OCR, a web-based user interface, and integration with Google Sheets.

## Key Features

- **Web UI:** An intuitive web interface for adding, editing, and viewing expense records.
  - It can be installed as PWA.
  - Memo suggestions are filtered by expense type and, when entered, amount, with frequent memos shown first.
  - Recommends recurring expenses on their usual day when the current month is not registered yet.
- **OCR Functionality:** Automatically extracts dates and amounts from receipt images captured with your smartphone's camera.
- **Data Visualization:** Displays daily and monthly expenditures, fiscal-year income flows to expense types and savings, asset history, and portfolio drawdown in graphs for a visual overview of your finances. Hover over monthly income to see a breakdown by income type and memo.
- **Asset Management:** Track the status of your assets.
- **Google Sheets Integration:** Records all data in a Google Sheet for flexible data management.

## Screenshot

<img src="images/screenshot.jpg" width="50%">

## Requirements

- Python 3.10 ~ 3.13
- A Python build with the standard-library `sqlite3` module enabled
- Tesseract OCR
- Google Cloud Platform credentials (`credentials.json`)
- (Optional) Termux (Terminal emulator for Android)

The `sqlite3` module is included with Python and does not require installing
the separate `sqlite3` command-line program.

## Local Storage and Sheets Sync

Local expense history is now backed by SQLite. The existing headerless
four-column `expense_history.log` file is retained as a CSV mirror; an existing
CSV is imported once when the SQLite history database is first accessed. Do
not edit the mirror directly after migration.

Web registration, editing, and deletion now commit to SQLite and enqueue a
durable Sheets sync event in the same database transaction. A background worker
started with the web server processes the queue; the UI shows per-record and
overall sync status and supports retrying failed events or interrupting their
automatic retries. Interrupted events remain queued and block later events for
the same record until manually resumed; other records continue syncing. The
long-press record dialog also exposes that record's sync status and controls.
An in-flight request is allowed to finish. The worker records
event IDs in the hidden `_expense_sync_log` worksheet in the same atomic Sheets
batch as the data update, so an uncertain response can be retried safely.
An exclusive lock in the application data directory prevents multiple server
processes from syncing the same queue concurrently. Events remain queued while
the web server is stopped. CLI registrations also queue events, which are
processed the next time the web server runs. Each event is routed to the
April-based fiscal-year workbook for its record date. An edit crossing fiscal
years is synced as an idempotent deletion followed by an addition in the two
workbooks; the queue retries the unfinished part if either step fails.

## Installation

1.  Clone the repository:
    ```bash
    git clone https://github.com/szkny/expense.git
    cd expense
    ```
2.  Install the required Python packages:
    ```bash
    make install
    ```
3.  Place your Google Cloud Platform credentials file at:
    - `~/.config/expense/credentials.json`

## Usage

1.  Start the web server:
    ```bash
    make serve
    ```
2.  Open `http://localhost:8000` in your web browser.
3.  (If using Termux) You can also open the web UI directly with the following command:
    ```bash
    make webui
    ```

## Development

Run the unit tests with:

```bash
make test
```

The test command uses the source tree directly and does not access external
services. To generate a coverage report, run `make coverage`.

Run the standard quality checks with `make quality`. It runs the unit tests,
mypy, Ruff, Black, and the Prettier JavaScript check. Python application
dependencies must be installed (for example, with `make install`), and the
`mypy`, `ruff`, and `black` commands must be available on `PATH`. The JavaScript
check requires Node.js/npm and the root npm dependencies installed with
`npm install`. `make install` does not install these development tools.

Individual checks are available as `make test`, `make type-check`, `make lint`,
and `make format-check`. The formatting target checks Python and JavaScript;
it does not modify files.

### Development Command Side Effects

- `make test` redirects Expense data, cache, config, and log paths to a temporary
  directory and mocks Google authentication. It does not access Google Sheets,
  Termux, or device OCR.
- Application initialization checks that Python can open an in-memory SQLite
  database. Expense history access creates `expense_history.sqlite3` in the
  application data directory and keeps `expense_history.log` as a CSV mirror.
- `make ocr-test` is a device diagnostic, not a unit test. It reads recent
  device screenshots and runs Tesseract; OCR results can contain personal
  expense data and are logged. Run it only when device access is intended.
- `make coverage` deletes the previous `.coverage` data via `coverage erase`
  and writes an `htmlcov/` report. It omits `src/expense/__main__.py`, all of
  `src/expense/api/`, and `core/expr_analyzer.py`, `gspread_wrapper.py`,
  `graph_generator.py`, `ocr.py`, and `termux_api.py` from measurement.
- `make build` runs `make clean` first and removes `build/`, `dist/`, and
  `*.egg-info`. `make install` and `make editable-install` both depend on this
  build and then install the package into the active Python environment.
- `make serve` starts Uvicorn on `0.0.0.0:8000` using the real user config and
  credentials. Web requests can read or write Google Sheets and local history;
  do not expose it to an untrusted network. `make webui` opens the Android
  browser through Termux.

## Configuration

The application's behavior can be customized through the `~/.config/expense/config.json` file.
If the file is missing, Expense creates it from the distributed defaults on
startup; an existing file is loaded without being overwritten.

The Asset Management page can optionally request one AI-generated investment
comment per day and continue with follow-up questions in a chat. Set
`OPENAI_API_KEY` in the server environment to enable it. When the advice is
first requested, the current portfolio, allocation, market indicators, and
asset history are sent to OpenAI. Each chat request also sends that context,
the displayed advice, and the conversation history for the current tab.
Household expense records are not included. Only the generated daily Markdown
comment is cached on the server. Chat history is stored in the browser tab's
session storage so it survives page reloads, and is cleared when the tab is
closed, the chat is reset, or the advice is regenerated. The stored history
remains on the device and is sent to OpenAI again with each follow-up question.
Daily advice uses OpenAI's hosted web search to check recent news related to
portfolio holdings, and displays cited sources as links. Chat can also use web
search for questions that need current public information. Search queries may
use public asset identifiers such as ticker symbols, but must not contain
personal portfolio amounts, quantities, prices, or performance. OpenAI
Responses requests set `store` to `false`. Markdown is rendered with raw HTML
and images disabled. The model is configured with
`asset_management.ai_advisor.model` and defaults to `gpt-5-nano`. OpenAI API and
web search usage may incur charges.

<table>
  <thead>
    <tr>
      <th>Category</th>
      <th>Setting</th>
      <th>Type</th>
      <th>Default</th>
      <th>Description</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td>(General)</td>
      <td><code>log_level</code></td>
      <td><code>string</code></td>
      <td><code>"INFO"</code></td>
      <td>Sets the logging level.</td>
    </tr>
    <tr>
      <td><code>google_sheets</code></td>
      <td><code>request_timeout_seconds</code></td>
      <td><code>number</code></td>
      <td><code>30</code></td>
      <td>HTTP request timeout for Sheets API calls. Failed sync events remain queued and are retried.</td>
    </tr>
    <tr>
      <td rowspan="2"><code>termux_api</code></td>
      <td><code>toast</code></td>
      <td><code>boolean</code></td>
      <td><code>true</code></td>
      <td>Enable/disable Toast notifications on Termux.</td>
    </tr>
    <tr>
      <td><code>notify</code></td>
      <td><code>boolean</code></td>
      <td><code>true</code></td>
      <td>Enable/disable system notifications on Termux.</td>
    </tr>
    <tr>
      <td rowspan="2"><code>notification</code></td>
      <td><code>channel</code></td>
      <td><code>string</code></td>
      <td><code>"web_push"</code></td>
      <td>The distributed config selects browser Web Push. Set to <code>"termux"</code> to use Termux notifications. If the key is absent, runtime behavior defaults to <code>"termux"</code>.</td>
    </tr>
    <tr>
      <td><code>web_push</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>Web Push VAPID public key, private-key environment variable name, and subject.</td>
    </tr>
    <tr>
      <td rowspan="3"><code>web_ui</code></td>
      <td><code>icons</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>Emojis used for various UI elements.</td>
    </tr>
    <tr>
      <td><code>graph.color</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>Colors for each expense category in the graphs.</td>
    </tr>
    <tr>
      <td><code>record_table.max_n_records</code></td>
      <td><code>number</code></td>
      <td><code>5000</code></td>
      <td>Number of records to display in the history table.</td>
    </tr>
    <tr>
      <td><code>asset_management</code></td>
      <td><code>fitting_duration_multiplier</code></td>
      <td><code>number</code></td>
      <td><code>1.0</code></td>
      <td>Multiplier for the projection horizon of the fitted asset-valuation trend.</td>
    </tr>
    <tr>
      <td rowspan="2"><code>asset_management.allocation</code></td>
      <td><code>tolerance_percent</code></td>
      <td><code>number</code></td>
      <td><code>2.0</code></td>
      <td>Allowed deviation (%) from the target allocation. No trade is suggested within this range.</td>
    </tr>
    <tr>
      <td><code>target_weights</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>Target allocation percentage (%) for each ticker. <code>target_amount</code> (target amount in yen) is optional and takes precedence over <code>weight</code> when specified. Specify a combined allocation for multiple tickers like <code>{"US stocks": {"tickers": ["QQQ", "VTI"], "weight": 50, "target_amount": 100000}}</code>.</td>
    </tr>
    <tr>
      <td><code>asset_management.ai_advisor</code></td>
      <td><code>model</code></td>
      <td><code>string</code></td>
      <td><code>"gpt-5-nano"</code></td>
      <td>OpenAI model ID used for the daily asset advice.</td>
    </tr>
    <tr>
      <td rowspan="6"><code>expense</code></td>
      <td><code>icons</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>Emojis for "Favorite," "Frequent," and "Recent" items.</td>
    </tr>
    <tr>
      <td><code>expense_types</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>Categorization of regular income, irregular income, investment income, capital gains, fixed costs, and variable costs.</td>
    </tr>
    <tr>
      <td><code>exclude_types</code></td>
      <td><code>array</code></td>
      <td><code>[]</code></td>
      <td>Expense types to exclude from summaries.</td>
    </tr>
    <tr>
      <td><code>favorites</code></td>
      <td><code>array</code></td>
      <td><code>See config.json</code></td>
      <td>Pre-defined templates for frequently registered expenses.</td>
    </tr>
    <tr>
      <td><code>num_instant_items</code></td>
      <td><code>object</code></td>
      <td><code>{"frequent": 5, "recent": 5}</code></td>
      <td>Maximum number of frequent and recent suggestions shown in the CLI and Web UI. Favorites are not limited by these values.</td>
    </tr>
    <tr>
      <td><code>filter_duplicated_items</code></td>
      <td><code>boolean</code></td>
      <td><code>true</code></td>
      <td>Remove duplicates across favorite, recent, and frequent suggestions, preserving that precedence.</td>
    </tr>
    <tr>
      <td><code>simulation</code></td>
      <td><code>average_months</code></td>
      <td><code>number</code></td>
      <td><code>3</code></td>
      <td>Number of previous complete months used to initialize the simulator's average income, expenses, and surplus.</td>
    </tr>
    <tr>
      <td rowspan="3"><code>ocr</code></td>
      <td><code>tesseract_config</code></td>
      <td><code>string</code></td>
      <td><code>"--psm 6 --oem 3"</code></td>
      <td>Command-line options for Tesseract OCR.</td>
    </tr>
    <tr>
      <td><code>regions</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>Pre-defined cropping areas for screenshots from specific apps.</td>
    </tr>
    <tr>
      <td><code>normalize</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>Settings for correcting OCR results.</td>
    </tr>
  </tbody>
</table>

When using <code>web_push</code>, generate a VAPID key pair in the Expense
configuration directory. Set the application server key printed by the second
command as <code>vapid_public_key</code>. Do not use the contents of
<code>public_key.pem</code> directly; PEM and the complete output line are also
accepted and converted automatically.

<pre><code>cd ~/.config/expense
vapid --gen
vapid --applicationServerKey --private-key ~/.config/expense/private_key.pem</code></pre>

Keep the private key outside <code>config.json</code>. In the project-root
<code>.env</code>, point the variable to the generated PEM file:

<pre><code>EXPENSE_VAPID_PRIVATE_KEY=${HOME}/.config/expense/private_key.pem</code></pre>

The variable name can be changed with
<code>notification.web_push.vapid_private_key_env</code>. The <code>.env</code>
file is ignored by Git. A PEM key can also be supplied directly as a quoted
multiline environment value. Open the web UI once in each browser and allow
notifications to register its Push subscription.

The simulator initializes the current assets from Asset Management and the
average monthly income, expenses, and surplus from the previous
`simulation.average_months` months in the household ledger. The current month
is excluded. The current age is set in the simulator and saved in the browser.
