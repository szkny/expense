import os
import re
import base64
import logging
import pandas as pd
import datetime as dt
from typing import Any
from markupsafe import Markup, escape

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from ..core.base import Base
from ..core.expense import Expense, get_fiscal_year
from ..core.gspread_wrapper import GspreadHandler
from ..core.ocr import get_latest_screenshot
from ..core.termux_api import TermuxAPI
from ..core.notification import NotificationManager
from ..core.graph_generator import GraphGenerator

log: logging.Logger = logging.getLogger("expense")


class ServerTools(Base):
    @staticmethod
    def setup_app(app: FastAPI) -> None:
        """アプリケーション共通の静的ファイルとテンプレートを設定する。"""
        app.mount(
            "/static",
            StaticFiles(directory="src/expense/static"),
            name="static",
        )
        templates = Jinja2Templates(directory="src/expense/templates")
        templates.env.filters["info_to_html"] = ServerTools.info_to_html
        app.state.templates = templates

    def __init__(self, app: FastAPI, gspread_handler: GspreadHandler) -> None:
        super().__init__()
        expense_config: dict[str, Any] = self.config.get("expense", {})
        expense_types_all: dict[str, list] = expense_config.get(
            "expense_types", {}
        )
        self.expense_type_order: list[str] = [
            expense_type
            for configured_types in expense_types_all.values()
            for expense_type in configured_types
        ]
        self.income_types: list[str] = expense_types_all.get("income", [])
        self.irregular_income_types: list[str] = expense_types_all.get(
            "irregular_income", []
        )
        self.investment_income_types: list[str] = expense_types_all.get(
            "investment_income", []
        )
        self.capital_gain_types: list[str] = expense_types_all.get(
            "capital_gain", []
        )
        self.all_income_types: list[str] = (
            self.income_types
            + self.irregular_income_types
            + self.investment_income_types
            + self.capital_gain_types
        )
        self.simulation_income_types: list[str] = (
            self.income_types + self.investment_income_types
        )
        self.fixed_types: list[str] = expense_types_all.get("fixed", [])
        self.variable_types: list[str] = expense_types_all.get("variable", [])
        self.expense_types: list[str] = (
            self.all_income_types + self.fixed_types + self.variable_types
        )
        self.record_type_groups: list[dict[str, Any]] = [
            {"name": "収入", "types": self.all_income_types},
            {"name": "固定費", "types": self.fixed_types},
            {"name": "変動費", "types": self.variable_types},
        ]
        self.exclude_types: list[str] = expense_config.get("exclude_types", [])
        self.simulation_exclude_types: list[str] = (
            self.exclude_types
            + self.irregular_income_types
            + self.capital_gain_types
        )
        webui_config: dict[str, Any] = self.config.get("web_ui", {})
        self.icons: dict[str, str] = webui_config.get("icons", {})
        self.icons = self.icons | expense_config.get("icons", {})
        graph_config: dict[str, dict[str, str]] = webui_config.get("graph", {})

        self.expense_handler = Expense()
        self.gspread_handler: GspreadHandler = gspread_handler
        self.termux_api: TermuxAPI = TermuxAPI()
        self.notification: NotificationManager = NotificationManager()

        self.graph_generator = GraphGenerator(
            expense_types=self.expense_types,
            fixed_types=self.fixed_types,
            variable_types=self.variable_types,
            income_types=self.income_types,
            exclude_types=self.exclude_types,
            graph_config=graph_config,
            irregular_income_types=self.irregular_income_types,
            investment_income_types=self.investment_income_types,
            capital_gain_types=self.capital_gain_types,
        )

        self.templates: Jinja2Templates = app.state.templates

    @staticmethod
    def info_to_html(info: str) -> Markup:
        """
        「 ▶ 」を安全に改行＋▼ブロックに変換
        info内のHTMLはすべてエスケープする（XSS対策）
        """
        # HTMLエスケープ
        escaped = escape(info)
        # 置換対象をマークアップ安全なタグで置換
        html = escaped.replace(
            " ▶ ", Markup("<br><div class='msg-arrow'>▼</div><br>")
        )
        return Markup(html)

    def generate_items(self) -> list[str]:
        """
        インスタント登録用のアイテムを生成
        """
        log.info("start 'generate_items' method")
        items: list[str] = []
        try:
            favorite_expenses = self.expense_handler.get_favorite_expenses()
        except Exception:
            favorite_expenses = []
        expense_config: dict[str, Any] = self.config.get("expense", {})
        num_items: dict[str, int] = expense_config.get("num_instant_items", {})
        try:
            frequent_expenses = self.expense_handler.get_frequent_expenses(30)
        except Exception:
            frequent_expenses = []
        try:
            recent_expenses = self.expense_handler.get_recent_expenses(30)
        except Exception:
            recent_expenses = []
        favorite_expenses, frequent_expenses, recent_expenses = (
            self.expense_handler.prepare_expense_suggestions(
                favorite_expenses,
                recent_expenses,
                frequent_expenses,
                num_frequent_items=int(num_items.get("frequent", 5)),
                num_recent_items=int(num_items.get("recent", 5)),
                filter_duplicated_items=expense_config.get(
                    "filter_duplicated_items", True
                ),
            )
        )
        item_list = [
            {"icon": self.icons.get("favorite"), "items": favorite_expenses},
            {"icon": self.icons.get("frequent"), "items": frequent_expenses},
            {"icon": self.icons.get("recent"), "items": recent_expenses},
        ]
        instant_items: list[str] = []
        for item_data in item_list:
            icon: str = item_data.get("icon", "")
            for i in item_data.get("items", []):
                item_str = f'{icon} {i["expense_type"]}/{i["expense_memo"]}/¥{i["expense_amount"]}'
                item_str = item_str.replace("//", "/")
                instant_items.append(item_str)

        items = []
        items.append("")
        if instant_items:
            items.append("[HEAD] インスタント登録")
            items.extend(instant_items)

        if self.expense_types:
            items.append("[HEAD] 支出タイプ")
            items.extend(self.expense_types)

        log.info("end 'generate_items' method")
        return items

    def generate_report_summary(self, df: pd.DataFrame) -> dict[str, Any]:
        """
        レポートのサマリーを生成
        """
        log.info("start 'generate_report_summary' method")
        t = dt.datetime.today()
        today = pd.Timestamp(t.date())
        tomorrow = today + pd.Timedelta(days=1)
        month_start = pd.Timestamp(dt.date(t.year, t.month, 1))
        prev_month_start = pd.Timestamp(
            dt.date(
                t.year if t.month > 1 else t.year - 1,
                t.month - 1 if t.month > 1 else 12,
                1,
            )
        )
        next_month_start = pd.Timestamp(
            dt.date(
                t.year + (1 if t.month == 12 else 0),
                t.month % 12 + 1,
                1,
            )
        )

        dates = pd.to_datetime(df["date"], errors="coerce")
        amounts = pd.to_numeric(df["expense_amount"], errors="coerce").fillna(0)

        def calc_total(start: pd.Timestamp, end: pd.Timestamp) -> int:
            # 終端を翌日の00:00未満にして、時刻付きの当日データも含める。
            return int(amounts[dates.ge(start) & dates.lt(end)].sum())

        def calc_variable_daily_average(
            start: pd.Timestamp, end: pd.Timestamp
        ) -> int:
            variable_mask = (
                dates.ge(start)
                & dates.lt(end)
                & df["expense_type"].isin(self.variable_types)
            )
            spend_days = dates[variable_mask].dt.normalize().nunique()
            if not spend_days:
                return 0
            return int(amounts[variable_mask].sum()) // spend_days

        today_total = calc_total(today, tomorrow)
        monthly_total = calc_total(month_start, next_month_start)
        prev_monthly_total = calc_total(prev_month_start, month_start)
        monthly_daily_average = calc_variable_daily_average(
            month_start, next_month_start
        )
        prev_monthly_daily_average = calc_variable_daily_average(
            prev_month_start, month_start
        )
        log.info("end 'generate_report_summary' method")
        return {
            "today_total": today_total,
            "monthly_total": monthly_total,
            "monthly_daily_average": monthly_daily_average,
            "prev_monthly_total": prev_monthly_total,
            "prev_monthly_daily_average": prev_monthly_daily_average,
        }

    def get_latest_screenshot_data(self) -> dict[str, Any]:
        """最新スクリーンショットとOCR登録状態を取得する。"""
        try:
            screenshot_path = get_latest_screenshot()
            if not screenshot_path:
                return {
                    "screenshot_name": "",
                    "screenshot_base64": "",
                    "disable_ocr": True,
                }

            with open(screenshot_path, "rb") as screenshot_file:
                img_base64 = base64.b64encode(screenshot_file.read()).decode(
                    "utf-8"
                )

            latest_ocr_data = self.expense_handler.get_ocr_expense()
            disable_ocr = bool(latest_ocr_data) and (
                latest_ocr_data.get("screenshot_name", "")
                == os.path.basename(screenshot_path)
            )
            return {
                "screenshot_name": screenshot_path,
                "screenshot_base64": img_base64,
                "disable_ocr": disable_ocr,
            }
        except Exception:
            log.exception("Error occurred in screenshot process.")
            return {
                "screenshot_name": "",
                "screenshot_base64": "",
                "disable_ocr": True,
            }

    def generate_commons(self, request: Request) -> dict[str, Any]:
        """
        テンプレートに渡す共通データを生成
        """
        log.info("start 'generate_commons' method")

        # テーマを取得
        theme = request.cookies.get("theme", "light")

        expense_date_range = (
            dt.date(get_fiscal_year(), 4, 1).isoformat(),
            dt.date(get_fiscal_year() + 1, 3, 31).isoformat(),
        )

        # 最新のスクリーンショットを取得してBase64エンコード
        screenshot_data = self.get_latest_screenshot_data()
        screenshot_name = screenshot_data["screenshot_name"]
        img_base64 = screenshot_data["screenshot_base64"]
        disable_ocr = screenshot_data["disable_ocr"]

        # インスタント登録用のアイテムを取得
        items = self.generate_items()

        # 最近の支出履歴を取得
        max_n_records = (
            self.config.get("web_ui", {})
            .get("record_table", {})
            .get("max_n_records", 5000)
        )
        try:
            recent_expenses = self.expense_handler.get_recent_expenses(
                max_n_records,
                drop_duplicates=False,
                with_date=True,
                with_sync_status=True,
            )
        except Exception:
            recent_expenses = []

        try:
            sync_overview = self.expense_handler.get_sync_overview(
                max_n_records
            )
        except Exception:
            log.exception("Failed to get Sheets synchronization status.")
            sync_overview = {
                "counts": {
                    "pending": 0,
                    "syncing": 0,
                    "retrying": 0,
                    "interrupted": 0,
                },
                "records": {},
            }

        try:
            recurring_expenses = self.expense_handler.get_recurring_expenses()
        except Exception:
            log.exception("Failed to get recurring expense recommendations.")
            recurring_expenses = []
        n_records = len(recent_expenses)

        # 支出レポートを計算
        df_records = pd.DataFrame(recent_expenses)
        if not df_records.empty:
            df_records = df_records.query(
                "expense_type not in @self.all_income_types and expense_type not in @self.exclude_types"
            )
            df_records["date"] = pd.to_datetime(
                df_records.loc[:, "date"].map(
                    lambda s: re.sub(r"[^\d\-]+", "", str(s))
                )
            )
            report_summary = self.generate_report_summary(df_records)
        else:
            report_summary = {
                "today_total": 0,
                "monthly_total": 0,
                "monthly_daily_average": 0,
                "prev_monthly_total": 0,
                "prev_monthly_daily_average": 0,
            }

        log.info("end 'generate_commons' method")
        return {
            "icons": self.icons,
            "theme": theme,
            "expense_date_range": expense_date_range,
            "n_records": n_records,
            "gspread_url": "",
            "items": items,
            "expense_type_order": self.expense_type_order,
            "record_type_groups": self.record_type_groups,
            "records": recent_expenses,
            "sync_overview": sync_overview,
            "recurring_expenses": recurring_expenses,
            "screenshot_name": screenshot_name,
            "screenshot_base64": img_base64,
            "disable_ocr": disable_ocr,
            "today": dt.datetime.today().date().isoformat(),
            **report_summary,
        }
