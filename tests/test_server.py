import unittest
import datetime as dt
import json
import threading
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch, mock_open

import pandas as pd
from fastapi.testclient import TestClient

from expense.api import server
from expense.api.server import (
    _RECORD_CACHE_TTL,
    _LazyGspreadHandler,
    _clear_record_cache,
    _df_cache_record,
    _is_local_only_type,
    app,
    get_dataframes,
    get_simulation_averages,
)
from expense.api.server_tools import ServerTools


class TestServiceWorkerRoute(unittest.TestCase):
    def test_service_worker_is_served_from_root_scope(self) -> None:
        response = TestClient(app).get("/service-worker.js")

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "application/javascript", response.headers["content-type"]
        )
        self.assertIn('const CACHE_NAME = "expense-cache-v14"', response.text)
        self.assertIn(
            'requestUrl.pathname === "/api/asset_management/content"',
            response.text,
        )

    def test_repeated_requests_do_not_add_static_mounts_or_change_response(
        self,
    ) -> None:
        static_mounts_before = [
            route
            for route in app.routes
            if getattr(route, "name", "") == "static"
        ]
        route_count_before = len(app.routes)
        with (
            patch(
                "expense.api.server.gspread_handler",
                Mock(get_spreadsheet_url=Mock(return_value="")),
            ),
            patch(
                "expense.api.server_tools.get_latest_screenshot",
                return_value="",
            ),
        ):
            client = TestClient(app)
            first = client.get("/api/ocr/latest")
            second = client.get("/api/ocr/latest")

        static_mounts_after = [
            route
            for route in app.routes
            if getattr(route, "name", "") == "static"
        ]
        self.assertEqual(len(static_mounts_before), 1)
        self.assertEqual(len(static_mounts_after), 1)
        self.assertEqual(len(app.routes), route_count_before)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json(), first.json())


class TestRecurringExpenseDialog(unittest.TestCase):
    def test_renders_escaped_recommendation_and_today_registration_form(
        self,
    ) -> None:
        server_tools = Mock(templates=app.state.templates)
        server_tools.generate_commons.return_value = {
            "icons": {"expense_calendar": "📅"},
            "theme": "light",
            "expense_date_range": ("2026-04-01", "2027-03-31"),
            "n_records": 1,
            "gspread_url": "",
            "items": [],
            "expense_type_order": ["給与", "食費"],
            "record_type_groups": [
                {"name": "収入", "types": ["給与"]},
                {"name": "固定費", "types": []},
                {"name": "変動費", "types": ["食費"]},
            ],
            "records": [
                {
                    "record_id": 7,
                    "date": "2026-04-14(火)",
                    "expense_type": "食費",
                    "expense_memo": "昼食",
                    "expense_amount": 1200,
                    "sync_status": "pending",
                }
            ],
            "sync_overview": {
                "counts": {
                    "pending": 1,
                    "syncing": 0,
                    "retrying": 0,
                    "interrupted": 0,
                },
                "records": {"7": {"status": "pending", "error": ""}},
            },
            "recurring_expenses": [
                {
                    "expense_type": "通信費",
                    "expense_memo": '<script>alert("x")</script>',
                    "expense_amount": 3000,
                }
            ],
            "screenshot_name": "",
            "screenshot_base64": "",
            "disable_ocr": True,
            "today": "2026-04-15",
            "plotlyjs": "",
            "today_total": 0,
            "monthly_total": 0,
            "monthly_daily_average": 0,
            "prev_monthly_total": 0,
            "prev_monthly_daily_average": 0,
        }

        with patch("expense.api.server.ServerTools", return_value=server_tools):
            response = TestClient(app).get("/api/home")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertIn("(変動費 ¥0/日)", response.text)
        self.assertIn("前月の支出金額 : ¥0 (変動費 ¥0/日)", response.text)
        self.assertIn("この内容で登録しますか？", response.text)
        self.assertIn('id="no-spend-calendar"', response.text)
        self.assertIn('id="no-spend-previous"', response.text)
        self.assertIn('id="no-spend-month"', response.text)
        self.assertIn('id="no-spend-detail-dialog"', response.text)
        self.assertIn('class="no-spend-title">📅 カレンダー', response.text)
        self.assertIn("3,000円", response.text)
        self.assertIn("&lt;script&gt;", response.text)
        self.assertNotIn('<script>alert("x")</script>', response.text)
        self.assertIn('data-today="2026-04-15"', response.text)
        self.assertIn('data-expense-type="通信費"', response.text)
        self.assertIn('name="expense_date" value="2026-04-15"', response.text)
        self.assertIn(
            'data-record-id="7" data-sync-status="pending"', response.text
        )
        self.assertIn("Sheets同期待ち（1件）", response.text)
        self.assertIn('id="record-sync-section"', response.text)
        self.assertIn('id="selected-record-sync-indicator"', response.text)
        self.assertIn('id="record-date-filter-button"', response.text)
        self.assertIn(
            'aria-controls="record-date-filter-dialog"', response.text
        )
        self.assertIn('id="record-type-filter-button"', response.text)
        self.assertIn('data-type-group="収入"', response.text)
        self.assertIn('data-type-group="固定費"', response.text)
        self.assertIn('data-type-group="変動費"', response.text)
        self.assertLess(
            response.text.index('id="record-sync-section"'),
            response.text.index('action="/edit"'),
        )
        self.assertIn("このレコードを再同期", response.text)
        self.assertLess(
            response.text.index('data-type="給与"'),
            response.text.index('data-type="食費"'),
        )


class TestNoSpendDaysRoute(unittest.TestCase):
    def test_returns_fixed_and_variable_expense_days(self) -> None:
        server_tools = Mock()
        server_tools.all_income_types = ["給与"]
        server_tools.fixed_types = ["家賃"]
        server_tools.variable_types = ["食費", "立替"]
        server_tools.exclude_types = ["立替"]
        server_tools.expense_handler.history_store.expense_types_between.return_value = [
            ("2026-04-01", "食費"),
            ("2026-04-01", "食費"),
            ("2026-04-01", "家賃"),
            ("2026-04-02", "給与"),
            ("2026-04-03", "立替"),
            ("2026-04-04", "家賃"),
        ]

        with patch("expense.api.server.ServerTools", return_value=server_tools):
            response = TestClient(app).get("/api/no_spend_days?month=2026-04")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "month": "2026-04",
                "expense_dates": ["2026-04-01"],
                "fixed_expense_dates": ["2026-04-01", "2026-04-04"],
            },
        )
        server_tools.expense_handler.history_store.expense_types_between.assert_called_once_with(
            "2026-04-01", "2026-05-01"
        )

    def test_returns_one_day_expenses_including_fixed_but_not_income(
        self,
    ) -> None:
        server_tools = Mock()
        server_tools.all_income_types = ["給与"]
        server_tools.exclude_types = ["立替"]
        server_tools.expense_handler.history_store.expenses_between.return_value = [
            ("家賃", "", 80000),
            ("食費", "昼食", 1200),
            ("給与", "", 300000),
            ("立替", "", 500),
        ]

        with patch("expense.api.server.ServerTools", return_value=server_tools):
            response = TestClient(app).get(
                "/api/no_spend_days/expenses?date=2026-04-01"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "date": "2026-04-01",
                "expenses": [
                    {
                        "expense_type": "家賃",
                        "expense_memo": "",
                        "expense_amount": 80000,
                    },
                    {
                        "expense_type": "食費",
                        "expense_memo": "昼食",
                        "expense_amount": 1200,
                    },
                ],
            },
        )
        server_tools.expense_handler.history_store.expenses_between.assert_called_once_with(
            "2026-04-01", "2026-04-02"
        )

    def test_rejects_invalid_month(self) -> None:
        response = TestClient(app).get("/api/no_spend_days?month=2026-13")

        self.assertEqual(response.status_code, 422)

    def test_rejects_invalid_expense_date(self) -> None:
        response = TestClient(app).get(
            "/api/no_spend_days/expenses?date=2026-02-30"
        )

        self.assertEqual(response.status_code, 422)

    def test_returns_month_expenses_with_dates_and_excludes_income_and_types(
        self,
    ) -> None:
        server_tools = Mock()
        server_tools.all_income_types = ["給与"]
        server_tools.exclude_types = ["立替"]
        server_tools.expense_handler.history_store.expense_records_between.return_value = [
            ("2026-04-01", "家賃", "", 80000),
            ("2026-04-02", "食費", "昼食", 1200),
            ("2026-04-03", "給与", "", 300000),
            ("2026-04-04", "立替", "", 500),
        ]

        with patch("expense.api.server.ServerTools", return_value=server_tools):
            response = TestClient(app).get(
                "/api/no_spend_days/month_expenses?month=2026-04"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {
                "month": "2026-04",
                "expenses": [
                    {
                        "date": "2026-04-01",
                        "expense_type": "家賃",
                        "expense_memo": "",
                        "expense_amount": 80000,
                    },
                    {
                        "date": "2026-04-02",
                        "expense_type": "食費",
                        "expense_memo": "昼食",
                        "expense_amount": 1200,
                    },
                ],
            },
        )
        server_tools.expense_handler.history_store.expense_records_between.assert_called_once_with(
            "2026-04-01", "2026-05-01"
        )

    def test_rejects_invalid_expense_month(self) -> None:
        response = TestClient(app).get(
            "/api/no_spend_days/month_expenses?month=2026-13"
        )

        self.assertEqual(response.status_code, 422)


class TestHomeShell(unittest.TestCase):
    def test_root_returns_shell_without_generating_home_data(self) -> None:
        server_tools = Mock(
            templates=app.state.templates,
            icons={},
            expense_types=["食費", "給与"],
            expense_type_order=["給与", "食費"],
            record_type_groups=[],
        )

        with patch("expense.api.server.ServerTools", return_value=server_tools):
            response = TestClient(app).get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("家計簿を読み込んでいます", response.text)
        self.assertIn('id="expense-type"', response.text)
        self.assertIn('<option value="食費">', response.text)
        self.assertIn('name="expense_date"', response.text)
        server_tools.generate_commons.assert_not_called()

    def test_plotly_bundle_is_cached_separately(self) -> None:
        with patch(
            "expense.api.server._get_plotlyjs_bundle",
            return_value="window.Plotly = {};",
        ):
            response = TestClient(app).get("/plotly.js")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, "window.Plotly = {};")
        self.assertIn("max-age=86400", response.headers["cache-control"])

    def test_spreadsheet_url_is_loaded_separately(self) -> None:
        handler = Mock(
            get_spreadsheet_url=Mock(return_value="https://example.test")
        )

        with patch("expense.api.server.gspread_handler", handler):
            response = TestClient(app).get("/api/spreadsheet_url")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"url": "https://example.test"})
        self.assertEqual(response.headers["cache-control"], "no-store")


class TestGenerateCommons(unittest.TestCase):
    def test_converts_string_typed_date_column(self) -> None:
        server_tools = ServerTools.__new__(ServerTools)
        server_tools.config = {"web_ui": {"record_table": {"max_n_records": 1}}}
        server_tools.all_income_types = []
        server_tools.exclude_types = []
        server_tools.variable_types = ["食費"]
        server_tools.expense_type_order = ["食費"]
        server_tools.record_type_groups = [
            {"name": "収入", "types": []},
            {"name": "固定費", "types": []},
            {"name": "変動費", "types": ["食費"]},
        ]
        server_tools.icons = {}
        server_tools.generate_items = Mock(return_value=[])
        server_tools.get_latest_screenshot_data = Mock(
            return_value={
                "screenshot_name": "",
                "screenshot_base64": "",
                "disable_ocr": True,
            }
        )
        server_tools.expense_handler = Mock(
            get_recent_expenses=Mock(
                return_value=[
                    {
                        "date": "2026-08-05(水)",
                        "expense_type": "食費",
                        "expense_memo": "昼食",
                        "expense_amount": 1200,
                    }
                ]
            ),
            get_sync_overview=Mock(return_value={"counts": {}, "records": {}}),
            get_recurring_expenses=Mock(return_value=[]),
        )

        dataframe_constructor = pd.DataFrame
        generate_report_summary = server_tools.generate_report_summary

        def dataframe_with_string_date(data: Any) -> pd.DataFrame:
            dataframe = dataframe_constructor(data)
            dataframe["date"] = dataframe["date"].astype(pd.StringDtype())
            return dataframe

        with (
            patch(
                "expense.api.server_tools.pd.DataFrame",
                side_effect=dataframe_with_string_date,
            ),
            patch.object(
                server_tools,
                "generate_report_summary",
                wraps=generate_report_summary,
            ) as report_summary,
        ):
            result = server_tools.generate_commons(Mock(cookies={}))

        self.assertEqual(result["n_records"], 1)
        self.assertEqual(result["expense_type_order"], ["食費"])
        self.assertEqual(result["record_type_groups"][2]["types"], ["食費"])
        df_records = report_summary.call_args.args[0]
        self.assertTrue(
            pd.api.types.is_datetime64_any_dtype(df_records["date"])
        )


class TestSyncStatusRoutes(unittest.TestCase):
    def test_status_route_returns_no_store_sync_summary(self) -> None:
        tools = Mock(config={"web_ui": {"record_table": {"max_n_records": 20}}})
        tools.expense_handler.get_sync_overview.return_value = {
            "counts": {"pending": 2, "syncing": 1, "retrying": 0},
            "records": {"7": {"status": "pending", "error": ""}},
        }
        with patch("expense.api.server.ServerTools", return_value=tools):
            response = TestClient(app).get("/api/sync/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json()["counts"]["pending"], 2)
        tools.expense_handler.get_sync_overview.assert_called_once_with(20)

    def test_retry_route_requeues_failed_events(self) -> None:
        tools = Mock()
        tools.expense_handler.history_store.retry_all_sync_events.return_value = (
            3
        )
        with patch("expense.api.server.ServerTools", return_value=tools):
            response = TestClient(app).post("/api/sync/retry")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"retried": 3})
        tools.expense_handler.history_store.retry_all_sync_events.assert_called_once_with()

    def test_interrupt_route_stops_automatic_retries(self) -> None:
        tools = Mock()
        tools.expense_handler.history_store.interrupt_failed_sync_events.return_value = (
            4
        )
        with patch("expense.api.server.ServerTools", return_value=tools):
            response = TestClient(app).post("/api/sync/interrupt")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json(), {"interrupted": 4})
        tools.expense_handler.history_store.interrupt_failed_sync_events.assert_called_once_with()

    def test_record_interrupt_and_retry_routes_are_scoped(self) -> None:
        tools = Mock()
        tools.expense_handler.history_store.interrupt_sync_events.return_value = (
            1
        )
        tools.expense_handler.history_store.retry_sync_events.return_value = 2
        with patch("expense.api.server.ServerTools", return_value=tools):
            interrupt_response = TestClient(app).post(
                "/api/sync/records/7/interrupt"
            )
            retry_response = TestClient(app).post("/api/sync/records/7/retry")

        self.assertEqual(interrupt_response.status_code, 200)
        self.assertEqual(interrupt_response.json(), {"interrupted": 1})
        self.assertEqual(retry_response.status_code, 200)
        self.assertEqual(retry_response.json(), {"retried": 2})
        tools.expense_handler.history_store.interrupt_sync_events.assert_called_once_with(
            7
        )
        tools.expense_handler.history_store.retry_sync_events.assert_called_once_with(
            7
        )

    def test_record_sync_routes_reject_nonpositive_record_ids(self) -> None:
        with patch("expense.api.server.ServerTools") as server_tools:
            response = TestClient(app).post("/api/sync/records/0/interrupt")

        self.assertEqual(response.status_code, 422)
        server_tools.assert_not_called()


class TestAssetManagementShell(unittest.TestCase):
    def test_asset_management_returns_shell_without_loading_asset_data(
        self,
    ) -> None:
        server_tools = Mock(templates=app.state.templates, icons={})
        asset_manager = Mock()

        with (
            patch("expense.api.server.ServerTools", return_value=server_tools),
            patch("expense.api.server.asset_manager", asset_manager),
            patch(
                "expense.api.server.get_cached_asset_table"
            ) as get_asset_table,
        ):
            response = TestClient(app).get("/asset_management")

        self.assertEqual(response.status_code, 200)
        self.assertIn("資産データを読み込んでいます", response.text)
        self.assertIn("/static/js/asset.js", response.text)
        self.assertNotIn("window.Plotly", response.text)
        get_asset_table.assert_not_called()
        asset_manager.get_spreadsheet_url.assert_not_called()

    def test_asset_cache_survives_a_failed_refresh(self) -> None:
        stale_time = dt.datetime.now() - dt.timedelta(days=2)
        cached_graphs = {("asset-pie", "light"): "<div>cached</div>"}
        cache = {
            "df_summary": pd.DataFrame(),
            "df_items": pd.DataFrame(
                [{"ticker": "現金(日本円)", "valuation": 100}]
            ),
            "df_records": pd.DataFrame(),
            "df_stock": pd.DataFrame(),
            "graph_html": cached_graphs,
        }
        for key in ("df_summary", "df_items", "df_records", "df_stock"):
            cache[f"{key}_timestamp"] = stale_time
        asset_manager = Mock()
        asset_manager.get_asset_data.side_effect = RuntimeError(
            "Google Sheets unavailable"
        )

        with (
            patch("expense.api.server._df_cache_asset_table", cache),
            patch(
                "expense.api.server._ASSET_CACHE_TTL",
                {
                    key: 1
                    for key in (
                        "df_summary",
                        "df_items",
                        "df_records",
                        "df_stock",
                    )
                },
            ),
        ):
            _, df_items, _, df_stock = server.get_cached_asset_table(
                asset_manager
            )

        self.assertTrue(cache["stale"])
        self.assertEqual(df_items.iloc[0]["ticker"], "現金(日本円)")
        self.assertEqual(df_stock.iloc[0]["ticker"], "JPY")
        self.assertIs(cache["graph_html"], cached_graphs)
        asset_manager.get_asset_data.assert_called_once()

    def test_asset_content_renders_cached_graph_slots_without_sheet_data(
        self,
    ) -> None:
        server_tools = Mock(
            templates=app.state.templates,
            icons={},
            config={"asset_management": {"allocation": {}}},
        )
        asset_manager = Mock()
        asset_manager.get_asset_data.side_effect = RuntimeError(
            "Google Sheets unavailable"
        )

        with (
            patch("expense.api.server.ServerTools", return_value=server_tools),
            patch("expense.api.server.asset_manager", asset_manager),
            patch("expense.api.server._df_cache_asset_table", {}),
            patch(
                "expense.api.server._df_cache_asset_table_lock",
                threading.Lock(),
            ),
            patch(
                "expense.api.server._ASSET_CACHE_TTL",
                {
                    "df_summary": 30,
                    "df_stock": 30,
                    "df_items": 300,
                    "df_records": 86400,
                },
            ),
        ):
            response = TestClient(app).get("/api/asset_management/content")

        self.assertEqual(response.status_code, 200)
        self.assertIn("最新の資産情報を取得できませんでした", response.text)
        self.assertIn("取得不可", response.text)
        self.assertIn('id="asset-pie-chart-container"', response.text)
        self.assertIn('id="asset-record-container"', response.text)

    def test_asset_content_is_not_cached_and_renders_asset_data(self) -> None:
        server_tools = Mock(
            templates=app.state.templates,
            icons={},
            config={"asset_management": {"allocation": {}}},
        )
        df_summary = pd.DataFrame(
            [
                {
                    "change_jpy": 0,
                    "change_pct": 0,
                    "drawdown": 0,
                    "usdjpy": 150,
                    "profit_etf": 0,
                    "roi": 0,
                }
            ]
        )
        df_items = pd.DataFrame(
            [
                {
                    "ticker": "TEST",
                    "num": 1,
                    "acquisition": 100,
                    "price_dollar": 1,
                    "price": 150,
                    "invest_amount": 100,
                    "valuation": 150,
                    "profit": 50,
                    "weight": 100,
                    "roi": 50,
                }
            ]
        )
        df_stock = pd.DataFrame({"ticker": ["JPY"], "change_pct": [0]})
        asset_manager = Mock()
        asset_manager.build_asset_allocation.return_value = []

        with (
            patch("expense.api.server.ServerTools", return_value=server_tools),
            patch("expense.api.server.asset_manager", asset_manager),
            patch(
                "expense.api.server.get_cached_asset_table",
                return_value=(df_summary, df_items, pd.DataFrame(), df_stock),
            ),
        ):
            response = TestClient(app).get("/api/asset_management/content")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertIn("資産一覧", response.text)
        self.assertEqual(
            response.text.count(
                'class="sync-indicator asset-summary-sync-indicator"'
            ),
            1,
        )
        self.assertIn("TEST", response.text)
        self.assertIn('id="asset-advice-chat"', response.text)
        self.assertIn('id="asset-advice-chat-open"', response.text)
        self.assertIn('id="asset-advice-chat-form"', response.text)
        self.assertIn('aria-label="会話をリセット"', response.text)
        self.assertIn('id="asset-goal-amount"', response.text)
        self.assertIn('id="asset-goal-income"', response.text)
        self.assertLess(
            response.text.index('data-card-key="asset-chart"'),
            response.text.index('data-card-key="asset-goal"'),
        )
        self.assertLess(
            response.text.index('data-card-key="asset-goal"'),
            response.text.index('data-card-key="asset-allocation"'),
        )
        self.assertIn("data-no-loader", response.text)
        self.assertNotIn("資産データを読み込んでいます", response.text)
        self.assertNotIn("window.Plotly", response.text)
        asset_manager.get_spreadsheet_url.assert_not_called()

    def test_asset_spreadsheet_url_is_loaded_separately(self) -> None:
        asset_manager = Mock()
        asset_manager.get_spreadsheet_url.return_value = "https://example.test"

        with patch("expense.api.server.asset_manager", asset_manager):
            response = TestClient(app).get("/api/asset_spreadsheet_url")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"url": "https://example.test"})
        self.assertEqual(response.headers["cache-control"], "no-store")


class TestAssetRecentlyHistoryChartRoute(unittest.TestCase):
    def test_passes_recent_history_and_current_valuation_to_generator(
        self,
    ) -> None:
        today = pd.Timestamp.today().normalize()
        df_items = pd.DataFrame({"valuation": [250]})
        df_monthly = pd.DataFrame(
            {
                "date": [today - pd.Timedelta(days=20)],
                "invest_amount": [100],
                "valuation": [110],
                "profit": [10],
            }
        )
        df_daily = pd.DataFrame(
            {
                "date": [today - pd.Timedelta(days=1)],
                "invest_amount": [100],
                "valuation": [120],
                "profit": [20],
            }
        )
        graph_generator = Mock()
        graph_generator.generate_asset_recently_history_chart.return_value = (
            "<div>recent</div>"
        )
        server_tools = Mock(graph_generator=graph_generator)

        with (
            patch("expense.api.server.ServerTools", return_value=server_tools),
            patch(
                "expense.api.server.get_cached_asset_table",
                return_value=(
                    pd.DataFrame(),
                    df_items,
                    df_monthly,
                    pd.DataFrame(),
                ),
            ),
            patch(
                "expense.api.server.get_cached_asset_history_records",
                return_value=df_daily,
            ),
            patch(
                "expense.api.server.get_cached_graph",
                side_effect=lambda *args: args[-1](),
            ),
        ):
            response = TestClient(app).get("/api/asset_recently_history_chart")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, "<div>recent</div>")
        graph_data = graph_generator.generate_asset_recently_history_chart.call_args.args[
            0
        ]
        self.assertEqual(list(graph_data["valuation"]), [120, 250])
        self.assertEqual(pd.Timestamp(graph_data["date"].iloc[-1]), today)


class TestAnnualFiscalSankeyChartRoute(unittest.TestCase):
    def test_passes_selected_year_and_theme_to_generator(self) -> None:
        df_records = pd.DataFrame(
            {
                "date": [pd.Timestamp("2024-04-01")],
                "expense_type": ["給与"],
                "expense_amount": [300_000],
            }
        )
        graph_generator = Mock()
        graph_generator.generate_annual_fiscal_sankey_chart.return_value = (
            "<div>sankey</div>",
            ["2024"],
        )
        server_tools = Mock(graph_generator=graph_generator)

        with (
            patch("expense.api.server.ServerTools", return_value=server_tools),
            patch(
                "expense.api.server.get_cached_records",
                return_value=df_records,
            ),
            patch(
                "expense.api.server.get_cached_graph",
                side_effect=lambda *args: args[-1](),
            ),
        ):
            client = TestClient(app)
            client.cookies.set("theme", "dark")
            response = client.get(
                "/api/annual_fiscal_sankey_chart?year=2024",
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(), {"html": "<div>sankey</div>", "years": ["2024"]}
        )
        graph_generator.generate_annual_fiscal_sankey_chart.assert_called_once_with(
            df_records,
            target_year="2024",
            theme="dark",
            include_plotlyjs=False,
        )


class TestNoSpendScatterChartRoute(unittest.TestCase):
    def test_default_view_matches_first_correlation_ordered_option(
        self,
    ) -> None:
        df_records = pd.DataFrame(
            {
                "date": [pd.Timestamp("2026-04-01")],
                "expense_type": ["食費"],
                "expense_amount": [1000],
            }
        )
        views = [
            "previous_month_income",
            "no_spend_days",
            "variable_spend_days",
            "average_variable_spend_per_day",
        ]
        graph_generator = Mock()
        graph_generator.get_no_spend_scatter_views_by_correlation.return_value = (
            views
        )
        graph_generator.generate_no_spend_scatter_chart.side_effect = (
            lambda _records, view, **_kwargs: f"<div>{view}</div>"
        )
        server_tools = Mock(graph_generator=graph_generator)

        with (
            patch("expense.api.server.ServerTools", return_value=server_tools),
            patch(
                "expense.api.server.get_cached_records",
                return_value=df_records,
            ),
            patch(
                "expense.api.server.get_cached_graph",
                side_effect=lambda *args: args[-1](),
            ),
        ):
            response = TestClient(app).get("/api/no_spend_scatter_chart")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"html": "<div>previous_month_income</div>", "views": views},
        )
        graph_generator.generate_no_spend_scatter_chart.assert_called_once_with(
            df_records,
            view=views[0],
            theme="light",
            include_plotlyjs=False,
        )


class TestMonthlyExpenseVarianceChartRoute(unittest.TestCase):
    def test_returns_chart_and_available_months(self) -> None:
        target_month = pd.Timestamp.today().to_period("M").strftime("%Y-%m")
        df_records = pd.DataFrame(
            {
                "date": [pd.Timestamp("2025-01-01")],
                "expense_type": ["食費"],
                "expense_amount": [1000],
            }
        )
        graph_generator = Mock()
        graph_generator.generate_monthly_expense_variance_chart.return_value = (
            "<div>variance</div>",
            [target_month],
        )
        server_tools = Mock(graph_generator=graph_generator)

        with (
            patch("expense.api.server.ServerTools", return_value=server_tools),
            patch(
                "expense.api.server.get_cached_records",
                return_value=df_records,
            ),
            patch(
                "expense.api.server.get_cached_graph",
                side_effect=lambda *args: args[-1](),
            ),
        ):
            response = TestClient(app).get(
                f"/api/monthly_expense_variance_chart?month={target_month}"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"html": "<div>variance</div>", "months": [target_month]},
        )
        graph_generator.generate_monthly_expense_variance_chart.assert_called_once_with(
            df_records,
            target_month=target_month,
            theme="light",
            include_plotlyjs=False,
        )

    def test_rejects_invalid_month(self) -> None:
        with patch("expense.api.server.ServerTools") as server_tools:
            response = TestClient(app).get(
                "/api/monthly_expense_variance_chart?month=not-a-month"
            )

        self.assertEqual(response.status_code, 422)
        server_tools.assert_not_called()


class TestGraphRecordDataframe(unittest.TestCase):
    def test_does_not_fetch_unused_annual_sheet_data(self) -> None:
        server_tools = Mock()
        server_tools.config = {"web_ui": {"record_table": {"max_n_records": 3}}}
        server_tools.exclude_types = ["除外"]
        server_tools.expense_handler.get_recent_expenses.return_value = [
            {
                "date": "2026-04-01(水)",
                "expense_type": "食費",
                "expense_memo": "昼食",
                "expense_amount": 1200,
            },
            {
                "date": "2026-04-02(木)",
                "expense_type": "除外",
                "expense_memo": "対象外",
                "expense_amount": 100,
            },
        ]

        records = get_dataframes(server_tools)

        self.assertEqual(len(records), 1)
        self.assertEqual(records.iloc[0]["expense_type"], "食費")
        self.assertEqual(records.iloc[0]["date"], pd.Timestamp("2026-04-01"))
        server_tools.expense_handler.get_recent_expenses.assert_called_once_with(
            3, drop_duplicates=False, with_date=True
        )
        server_tools.gspread_handler.get_annual_fiscal_table.assert_not_called()


class TestLazyGspreadHandler(unittest.TestCase):
    def test_connects_on_first_use_and_retries(self) -> None:
        handler = Mock()
        handler.get_spreadsheet_url.return_value = "https://example.test"
        with (
            patch(
                "expense.api.server.GspreadHandler",
                side_effect=[RuntimeError("temporary"), handler],
            ) as constructor,
            patch("expense.api.server.time.sleep") as sleep,
        ):
            lazy_handler = _LazyGspreadHandler("book")

            self.assertEqual(
                lazy_handler.get_spreadsheet_url(), "https://example.test"
            )
            self.assertEqual(constructor.call_count, 2)
            sleep.assert_called_once_with(1)

    def test_does_not_fail_when_sheets_are_unavailable(self) -> None:
        with (
            patch(
                "expense.api.server.GspreadHandler",
                side_effect=RuntimeError("unavailable"),
            ),
            patch("expense.api.server.time.sleep"),
        ):
            lazy_handler = _LazyGspreadHandler("book")

            self.assertEqual(lazy_handler.get_spreadsheet_url(), "")


class TestRecordCache(unittest.TestCase):
    def test_cached_monthly_dataframe_is_shared_for_record_snapshot(
        self,
    ) -> None:
        cache: dict = {"monthly_df": {}}
        cached_records = pd.DataFrame({"date": [pd.Timestamp("2026-04-01")]})
        cache["df_records"] = cached_records
        cache["record_snapshot"] = (cached_records, cache["monthly_df"])
        expected = pd.DataFrame({"month": ["2026-04"]})
        graph_generator = Mock()
        graph_generator.generate_monthly_df.return_value = expected
        server_tools = Mock(graph_generator=graph_generator)

        with patch.object(server, "_df_cache_record", cache):
            df_records, monthly_df_cache = server._get_record_cache_snapshot()
            first = server.get_cached_monthly_df(
                server_tools, df_records, monthly_df_cache
            )
            second = server.get_cached_monthly_df(
                server_tools, df_records, monthly_df_cache
            )

        self.assertIs(first, expected)
        self.assertIs(second, expected)
        self.assertEqual(df_records.attrs, {})
        graph_generator.generate_monthly_df.assert_called_once_with(df_records)

    def test_record_cache_can_be_cleared(self) -> None:
        _df_cache_record["graph_html"] = {("bar",): "<div>graph</div>"}
        _df_cache_record["timestamp"] = "not-a-real-timestamp"

        _clear_record_cache()

        self.assertEqual(_df_cache_record, {})

    def test_record_cache_ttl_is_five_minutes(self) -> None:
        self.assertEqual(_RECORD_CACHE_TTL, 300)

    def test_expired_daily_asset_history_cache_is_refreshed(self) -> None:
        previous_history = pd.DataFrame({"date": ["2026-10-24"]})
        latest_history = pd.DataFrame({"date": ["2026-10-27"]})
        cached_at = dt.datetime.now() - dt.timedelta(
            seconds=server._ASSET_HISTORY_CACHE_TTL + 1
        )
        asset_manager = Mock(
            get_daily_asset_history_data=Mock(return_value=latest_history)
        )

        with patch(
            "expense.api.server._df_cache_asset_history",
            {"df": previous_history, "timestamp": cached_at},
        ):
            history = server.get_cached_asset_history_records(asset_manager)

        asset_manager.get_daily_asset_history_data.assert_called_once_with()
        pd.testing.assert_frame_equal(history, latest_history)


class TestWriteEndpoints(unittest.TestCase):
    def make_server_tools(self) -> Mock:
        return Mock(
            icons={},
            gspread_handler=Mock(),
            expense_handler=Mock(),
            termux_api=Mock(),
            notification=Mock(),
        )

    def post(
        self, path: str, data: dict[str, str], server_tools: Mock
    ) -> tuple[Any, Mock]:
        with (
            patch(
                "expense.api.server.ServerTools",
                return_value=server_tools,
            ),
            patch("expense.api.server._clear_record_cache") as clear_cache,
        ):
            response = TestClient(app, follow_redirects=False).post(
                path, data=data
            )

        return response, clear_cache

    def test_register_saves_locally_without_waiting_for_sheets(self) -> None:
        tools = self.make_server_tools()

        response, clear_cache = self.post(
            "/register",
            {
                "expense_type": "食費",
                "expense_amount": "¥12,345",
                "expense_memo": "昼食",
                "expense_date": "2026-04-01",
            },
            tools,
        )

        self.assertEqual(response.status_code, 303)
        self.assertIn("status=True", response.headers["location"])
        tools.gspread_handler.register_expense.assert_not_called()
        tools.expense_handler.store_expense.assert_called_once_with(
            "食費", "昼食", 12345, "2026-04-01"
        )
        clear_cache.assert_called_once_with()

    def test_register_rejects_invalid_amount_without_writes(self) -> None:
        tools = self.make_server_tools()

        response, clear_cache = self.post(
            "/register",
            {
                "expense_type": "食費",
                "expense_amount": "invalid",
                "expense_memo": "昼食",
                "expense_date": "2026-04-01",
            },
            tools,
        )

        self.assertEqual(response.status_code, 303)
        self.assertIn("status=False", response.headers["location"])
        tools.gspread_handler.register_expense.assert_not_called()
        tools.expense_handler.store_expense.assert_not_called()
        clear_cache.assert_not_called()

    def test_register_succeeds_when_sheets_is_unavailable(
        self,
    ) -> None:
        tools = self.make_server_tools()
        tools.gspread_handler.register_expense.side_effect = RuntimeError(
            "Sheets unavailable"
        )

        response, clear_cache = self.post(
            "/register",
            {
                "expense_type": "食費",
                "expense_amount": "1000",
                "expense_memo": "昼食",
                "expense_date": "2026-04-01",
            },
            tools,
        )

        self.assertEqual(response.status_code, 303)
        self.assertIn("status=True", response.headers["location"])
        tools.expense_handler.store_expense.assert_called_once_with(
            "食費", "昼食", 1000, "2026-04-01"
        )
        clear_cache.assert_called_once_with()

    def test_delete_normalizes_date_and_amount(self) -> None:
        tools = self.make_server_tools()

        response, clear_cache = self.post(
            "/delete",
            {
                "expense_date": "2026-04-01(水)",
                "expense_type": "食費",
                "expense_amount": "¥12,345",
                "expense_memo": "昼食",
            },
            tools,
        )

        self.assertEqual(response.status_code, 303)
        self.assertIn("status=True", response.headers["location"])
        tools.gspread_handler.delete_expense.assert_not_called()
        tools.expense_handler.delete_expense.assert_called_once_with(
            "2026-04-01", "食費", 12345, "昼食"
        )
        clear_cache.assert_called_once_with()

    def test_delete_reports_local_history_miss(self) -> None:
        tools = self.make_server_tools()
        tools.expense_handler.delete_expense.return_value = False

        response, clear_cache = self.post(
            "/delete",
            {
                "expense_date": "2026-04-01",
                "expense_type": "食費",
                "expense_amount": "1000",
                "expense_memo": "昼食",
            },
            tools,
        )

        self.assertIn("status=False", response.headers["location"])
        tools.gspread_handler.delete_expense.assert_not_called()
        tools.expense_handler.delete_expense.assert_called_once_with(
            "2026-04-01", "食費", 1000, "昼食"
        )
        clear_cache.assert_called_once_with()

    def test_edit_normalizes_both_records_and_invalidates_cache(self) -> None:
        tools = self.make_server_tools()

        response, clear_cache = self.post(
            "/edit",
            {
                "target_date": "2026-03-31(火)",
                "target_type": "食費",
                "target_amount": "¥1,000",
                "target_memo": "昼食",
                "new_expense_date": "2026-04-01(水)",
                "new_expense_type": "外食",
                "new_expense_amount": "¥2,000",
                "new_expense_memo": "夕食",
            },
            tools,
        )

        target = {
            "expense_date": "2026-03-31",
            "expense_type": "食費",
            "expense_amount": 1000,
            "expense_memo": "昼食",
        }
        new = {
            "expense_date": "2026-04-01",
            "expense_type": "外食",
            "expense_amount": 2000,
            "expense_memo": "夕食",
        }
        self.assertEqual(response.status_code, 303)
        self.assertIn("status=True", response.headers["location"])
        tools.gspread_handler.edit_expense.assert_not_called()
        tools.expense_handler.edit_expense.assert_called_once_with(
            target_expense=target, new_expense=new
        )
        clear_cache.assert_called_once_with()

    def test_edit_reports_local_history_miss(self) -> None:
        tools = self.make_server_tools()
        tools.expense_handler.edit_expense.return_value = False

        response, clear_cache = self.post(
            "/edit",
            {
                "target_date": "2026-03-31",
                "target_type": "食費",
                "target_amount": "1000",
                "target_memo": "昼食",
                "new_expense_date": "2026-04-01",
                "new_expense_type": "外食",
                "new_expense_amount": "2000",
                "new_expense_memo": "夕食",
            },
            tools,
        )

        self.assertIn("status=False", response.headers["location"])
        tools.gspread_handler.edit_expense.assert_not_called()
        tools.expense_handler.edit_expense.assert_called_once()
        clear_cache.assert_called_once_with()

    def test_missing_register_fields_are_rejected_before_request_processing(
        self,
    ) -> None:
        with patch("expense.api.server.ServerTools") as server_tools:
            response = TestClient(app, follow_redirects=False).post(
                "/register", data={}
            )

        self.assertEqual(response.status_code, 422)
        server_tools.assert_not_called()

    def test_ocr_registers_fixed_result_and_caches_it_in_temp_directory(
        self,
    ) -> None:
        tools = self.make_server_tools()
        tools.expense_handler.get_ocr_expense.return_value = {}
        ocr = Mock()
        ocr.main.return_value = {
            "expense_type": "食費",
            "expense_amount": "1234",
            "expense_memo": "昼食",
            "expense_date": "2026-04-01",
        }
        with tempfile.TemporaryDirectory() as directory:
            tools.cache_path = Path(directory)
            with (
                patch("expense.api.server.Ocr", return_value=ocr),
                patch(
                    "expense.api.server.get_latest_screenshot",
                    return_value="/screenshots/receipt.jpg",
                ),
                patch("builtins.open", mock_open()) as open_file,
            ):
                response, clear_cache = self.post("/ocr", {}, tools)

            self.assertEqual(response.status_code, 303)
            self.assertIn("status=True", response.headers["location"])
            tools.gspread_handler.register_expense.assert_not_called()
            tools.expense_handler.store_expense.assert_called_once_with(
                "食費", "昼食", 1234, "2026-04-01"
            )
            open_file.assert_called_once_with(
                Path(directory) / "ocr_data.json", "w"
            )
            serialized_cache = "".join(
                call.args[0] for call in open_file().write.call_args_list
            )
            self.assertEqual(
                json.loads(serialized_cache), ocr.main.return_value
            )
            clear_cache.assert_called_once_with()

    def test_ocr_failure_does_not_write_history_and_clears_cache(self) -> None:
        tools = self.make_server_tools()
        tools.expense_handler.get_ocr_expense.return_value = {}
        tools.expense_handler.store_expense.side_effect = RuntimeError(
            "SQLite unavailable"
        )
        ocr = Mock()
        ocr.main.return_value = {
            "expense_type": "食費",
            "expense_amount": "1234",
            "expense_memo": "昼食",
            "expense_date": "2026-04-01",
        }
        with tempfile.TemporaryDirectory() as directory:
            tools.cache_path = Path(directory)
            with (
                patch("expense.api.server.Ocr", return_value=ocr),
                patch(
                    "expense.api.server.get_latest_screenshot",
                    return_value="/screenshots/receipt.jpg",
                ),
                patch("builtins.open", mock_open()) as open_file,
            ):
                response, clear_cache = self.post("/ocr", {}, tools)

            self.assertEqual(response.status_code, 303)
            self.assertIn("status=False", response.headers["location"])
            tools.expense_handler.store_expense.assert_called_once_with(
                "食費", "昼食", 1234, "2026-04-01"
            )
            open_file.assert_not_called()
            clear_cache.assert_called_once_with()

    def test_ocr_skips_a_screenshot_already_registered(self) -> None:
        tools = self.make_server_tools()
        tools.expense_handler.get_ocr_expense.return_value = {
            "screenshot_name": "receipt.jpg",
            "expense_type": "食費",
            "expense_amount": 1234,
            "expense_memo": "昼食",
            "expense_date": "2026-04-01",
        }
        ocr = Mock()
        with (
            patch("expense.api.server.Ocr", return_value=ocr),
            patch(
                "expense.api.server.get_latest_screenshot",
                return_value="/screenshots/receipt.jpg",
            ),
        ):
            response, clear_cache = self.post("/ocr", {}, tools)

        self.assertEqual(response.status_code, 303)
        self.assertIn("status=False", response.headers["location"])
        ocr.main.assert_not_called()
        tools.gspread_handler.register_expense.assert_not_called()
        tools.expense_handler.store_expense.assert_not_called()
        clear_cache.assert_not_called()


class TestLatestScreenshotData(unittest.TestCase):
    def test_returns_screenshot_and_registration_state(self) -> None:
        server_tools = ServerTools.__new__(ServerTools)
        server_tools.expense_handler = Mock(
            get_ocr_expense=Mock(return_value={})
        )
        with (
            patch(
                "expense.api.server_tools.get_latest_screenshot",
                return_value="/screenshots/receipt.png",
            ),
            patch("builtins.open", mock_open(read_data=b"png")),
        ):
            result = server_tools.get_latest_screenshot_data()

        self.assertEqual(result["screenshot_name"], "/screenshots/receipt.png")
        self.assertEqual(result["screenshot_base64"], "cG5n")
        self.assertFalse(result["disable_ocr"])

    def test_returns_empty_data_when_screenshot_is_missing(self) -> None:
        server_tools = ServerTools.__new__(ServerTools)
        with patch(
            "expense.api.server_tools.get_latest_screenshot",
            return_value="",
        ):
            result = server_tools.get_latest_screenshot_data()

        self.assertEqual(result["screenshot_name"], "")
        self.assertTrue(result["disable_ocr"])


class TestReportSummary(unittest.TestCase):
    def test_monthly_total_includes_expenses_later_on_today(self) -> None:
        server_tools = ServerTools.__new__(ServerTools)
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(
                    [
                        "2026-08-01 12:00",
                        "2026-08-25 00:01",
                        "2026-08-25 23:59",
                        "2026-07-31 23:59",
                    ]
                ),
                "expense_type": ["食費", "食費", "家賃", "食費"],
                "expense_amount": [100, 200, 300, 400],
            }
        )

        fixed_now = dt.datetime(2026, 8, 25, 18)
        server_tools.variable_types = ["食費"]
        with patch("expense.api.server_tools.dt.datetime") as datetime_mock:
            datetime_mock.today.return_value = fixed_now
            result = server_tools.generate_report_summary(df)

        self.assertEqual(result["today_total"], 500)
        self.assertEqual(result["monthly_total"], 600)
        self.assertEqual(result["monthly_daily_average"], 150)
        self.assertEqual(result["prev_monthly_total"], 400)
        self.assertEqual(result["prev_monthly_daily_average"], 400)

    def test_monthly_total_uses_next_year_as_december_end(self) -> None:
        server_tools = ServerTools.__new__(ServerTools)
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(
                    [
                        "2026-12-01 00:00",
                        "2026-12-14 18:30",
                        "2027-01-01 00:00",
                        "2026-11-30 00:00",
                    ]
                ),
                "expense_type": ["食費", "家賃", "食費", "食費"],
                "expense_amount": [100, 200, 300, 400],
            }
        )

        fixed_now = dt.datetime(2026, 12, 14, 18)
        server_tools.variable_types = ["食費"]
        with patch("expense.api.server_tools.dt.datetime") as datetime_mock:
            datetime_mock.today.return_value = fixed_now
            result = server_tools.generate_report_summary(df)

        self.assertEqual(result["today_total"], 200)
        self.assertEqual(result["monthly_total"], 300)
        self.assertEqual(result["monthly_daily_average"], 100)
        self.assertEqual(result["prev_monthly_total"], 400)
        self.assertEqual(result["prev_monthly_daily_average"], 400)

    def test_variable_daily_average_is_zero_without_variable_expenses(
        self,
    ) -> None:
        server_tools = ServerTools.__new__(ServerTools)
        server_tools.variable_types = ["食費"]
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-08-25"]),
                "expense_type": ["家賃"],
                "expense_amount": [100_000],
            }
        )

        fixed_now = dt.datetime(2026, 8, 25)
        with patch("expense.api.server_tools.dt.datetime") as datetime_mock:
            datetime_mock.today.return_value = fixed_now
            result = server_tools.generate_report_summary(df)

        self.assertEqual(result["monthly_total"], 100_000)
        self.assertEqual(result["monthly_daily_average"], 0)


class TestSimulationAverages(unittest.TestCase):
    def test_uses_regular_and_investment_income_only(self) -> None:
        records = [
            {
                "date": "2026-07-10",
                "expense_type": "給与",
                "expense_amount": 300_000,
            },
            {
                "date": "2026-07-15",
                "expense_type": "配当",
                "expense_amount": 50_000,
            },
            {
                "date": "2026-07-20",
                "expense_type": "賞与",
                "expense_amount": 1_000_000,
            },
            {
                "date": "2026-07-25",
                "expense_type": "譲渡益",
                "expense_amount": 2_000_000,
            },
            {
                "date": "2026-07-25",
                "expense_type": "生活防衛資金",
                "expense_amount": 100_000,
            },
        ]

        result = get_simulation_averages(
            records,
            ["給与", "配当"],
            ["生活防衛資金", "賞与", "譲渡益"],
            dt.date(2026, 8, 25),
            1,
        )

        self.assertEqual(result, (35, 0, 35))


class TestLocalOnlyExpenseTypes(unittest.TestCase):
    def test_salary_is_not_local_only(self) -> None:
        server_tools = Mock(
            irregular_income_types=["賞与"],
            investment_income_types=["配当"],
            capital_gain_types=["譲渡益"],
        )

        self.assertFalse(_is_local_only_type(server_tools, "給与"))
        self.assertFalse(_is_local_only_type(server_tools, "雑所得"))
        self.assertTrue(_is_local_only_type(server_tools, "賞与"))


if __name__ == "__main__":
    unittest.main()
