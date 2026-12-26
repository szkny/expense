# Expense

A household expense tracker with a web UI, receipt OCR, asset management, and
Google Sheets sync. It runs on Python and can be used from Termux.

## Features

- Add, edit, and review records in a responsive web UI; install it as a PWA.
- Scan receipts to extract dates and amounts.
- View expense, income, asset, and portfolio graphs.
- Track local Sheets sync status and retry failed syncs.

## Requirements

- Python 3.10–3.13 with `sqlite3` support
- Google Cloud credentials for Google Sheets, saved as
  `~/.config/expense/credentials.json`
- Tesseract OCR (optional; required for receipt scanning)
- Termux (optional; required for the `make webui` command)

## Install and Run

```bash
git clone https://github.com/szkny/expense.git
cd expense
make install
make serve
```

Open `http://localhost:8000`. In Termux, run `make webui` to open it in the
Android browser. The server listens on all network interfaces; do not expose it
to an untrusted network.

## Data

Expense history is stored locally in SQLite and synced to Google Sheets. An
existing `expense_history.log` CSV is imported when the database is first
accessed; after that, do not edit the CSV directly. Pending Sheets changes are
synced when the web server is running.

## Configuration

Edit `~/.config/expense/config.json` to customize expense types, favorites,
notifications, graphs, asset allocation, OCR, and other settings. Expense
creates this file from the defaults on first run. See
[`src/expense/config/config.json`](src/expense/config/config.json) for all
available options.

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
      <td>Logging level.</td>
    </tr>
    <tr>
      <td><code>google_sheets</code></td>
      <td><code>request_timeout_seconds</code></td>
      <td><code>number</code></td>
      <td><code>30</code></td>
      <td>Sheets API request timeout.</td>
    </tr>
    <tr>
      <td rowspan="2"><code>termux_api</code></td>
      <td><code>toast</code></td>
      <td><code>boolean</code></td>
      <td><code>false</code></td>
      <td>Enable Termux toast notifications.</td>
    </tr>
    <tr>
      <td><code>notify</code></td>
      <td><code>boolean</code></td>
      <td><code>true</code></td>
      <td>Enable Termux system notifications.</td>
    </tr>
    <tr>
      <td rowspan="2"><code>notification</code></td>
      <td><code>channel</code></td>
      <td><code>string</code></td>
      <td><code>"web_push"</code></td>
      <td>Notification provider: <code>web_push</code> or <code>termux</code>.</td>
    </tr>
    <tr>
      <td><code>web_push</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>VAPID public key, private-key environment variable, and subject.</td>
    </tr>
    <tr>
      <td rowspan="4"><code>web_ui</code></td>
      <td><code>icons</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>UI icons.</td>
    </tr>
    <tr>
      <td><code>icons.expense_calendar</code></td>
      <td><code>string</code></td>
      <td><code>"🗓️"</code></td>
      <td>Icon displayed before the calendar card title.</td>
    </tr>
    <tr>
      <td><code>graph.color</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>Graph colors by category.</td>
    </tr>
    <tr>
      <td><code>record_table.max_n_records</code></td>
      <td><code>number</code></td>
      <td><code>5000</code></td>
      <td>Maximum number of records shown in the history table.</td>
    </tr>
    <tr>
      <td><code>asset_management</code></td>
      <td><code>fitting_duration_multiplier</code></td>
      <td><code>number</code></td>
      <td><code>1.0</code></td>
      <td>Projection horizon multiplier for asset trends.</td>
    </tr>
    <tr>
      <td rowspan="2"><code>asset_management.allocation</code></td>
      <td><code>tolerance_percent</code></td>
      <td><code>number</code></td>
      <td><code>2.0</code></td>
      <td>Allocation deviation allowed before suggesting a trade.</td>
    </tr>
    <tr>
      <td><code>target_weights</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>Target weights or amounts by ticker; supports ticker groups.</td>
    </tr>
    <tr>
      <td><code>asset_management.ai_advisor</code></td>
      <td><code>model</code></td>
      <td><code>string</code></td>
      <td><code>"gpt-6-luna"</code></td>
      <td>OpenAI model for investment advice.</td>
    </tr>
    <tr>
      <td rowspan="6"><code>expense</code></td>
      <td><code>icons</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>Icons for favorite, frequent, and recent suggestions.</td>
    </tr>
    <tr>
      <td><code>expense_types</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>Income and expense categories.</td>
    </tr>
    <tr>
      <td><code>exclude_types</code></td>
      <td><code>array</code></td>
      <td><code>[]</code></td>
      <td>Categories excluded from summaries.</td>
    </tr>
    <tr>
      <td><code>favorites</code></td>
      <td><code>array</code></td>
      <td><code>See config.json</code></td>
      <td>Preset expense entries.</td>
    </tr>
    <tr>
      <td><code>num_instant_items</code></td>
      <td><code>object</code></td>
      <td><code>{"frequent": 5, "recent": 5}</code></td>
      <td>Maximum frequent and recent suggestions.</td>
    </tr>
    <tr>
      <td><code>filter_duplicated_items</code></td>
      <td><code>boolean</code></td>
      <td><code>true</code></td>
      <td>Remove duplicate suggestions.</td>
    </tr>
    <tr>
      <td><code>simulation</code></td>
      <td><code>average_months</code></td>
      <td><code>number</code></td>
      <td><code>3</code></td>
      <td>Previous complete months used for simulator averages.</td>
    </tr>
    <tr>
      <td rowspan="3"><code>ocr</code></td>
      <td><code>tesseract_config</code></td>
      <td><code>string</code></td>
      <td><code>"--psm 6 --oem 3"</code></td>
      <td>Tesseract options.</td>
    </tr>
    <tr>
      <td><code>regions</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>Screenshot cropping regions by app.</td>
    </tr>
    <tr>
      <td><code>normalize</code></td>
      <td><code>object</code></td>
      <td><code>See config.json</code></td>
      <td>OCR text normalization settings.</td>
    </tr>
  </tbody>
</table>

Browser push notifications require a VAPID key pair. Generate the keys and set
the printed application server key as
`notification.web_push.vapid_public_key`:

```bash
cd ~/.config/expense
vapid --gen
vapid --applicationServerKey --private-key ~/.config/expense/private_key.pem
```

Set `EXPENSE_VAPID_PRIVATE_KEY` in the server environment to the private-key
file path. Keep the private key outside `config.json`.

The Asset Management page can provide AI-generated investment advice when
`OPENAI_API_KEY` is set. Advice and chat requests send portfolio and asset
history data, along with chat context, to OpenAI; household expense records are
not included. API and web search usage may incur charges.

## Development

```bash
make test
make quality
```

`make ocr-test` reads recent device screenshots and may log personal expense
data; run it only when device access is intended.
