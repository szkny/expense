import asyncio
import re
import os
import json
import logging
import datetime as dt
import threading
import time
from functools import lru_cache
from typing import Any, Callable, cast
from urllib.parse import urlsplit
import pandas as pd
import plotly
from plotly.offline import get_plotlyjs

from fastapi import (
    FastAPI,
    HTTPException,
    Request,
    Form,
    Path as FastAPIPath,
)
from fastapi.responses import (
    Response,
    HTMLResponse,
    FileResponse,
    RedirectResponse,
    JSONResponse,
    StreamingResponse,
)

from .server_tools import ServerTools
from .graph_cache import get_cached_graph, get_cached_value
from .asset_advisor import (
    AssetAdviceConfigurationError,
    AssetAdviceRequestError,
    DEFAULT_MODEL,
    get_daily_asset_advice,
    render_asset_advice,
    stream_asset_advice_chat_reply,
    stream_daily_asset_advice,
)
from ..core.expense import get_fiscal_year
from ..core.asset_manager import AssetManager
from ..core.ocr import Ocr, get_latest_screenshot
from ..core.gspread_wrapper import GspreadHandler
from ..core.notification import NotificationManager
from ..core.sync_worker import SheetsSyncRouter, SheetsSyncWorker

app: FastAPI = FastAPI()
ServerTools.setup_app(app)
log: logging.Logger = logging.getLogger("expense")


class _LazyGspreadHandler:
    """Google Sheetsへの接続を最初の利用時まで遅延させる。"""

    def __init__(self, book_name: str) -> None:
        self.book_name = book_name
        self._handler: GspreadHandler | None = None
        self._lock = threading.Lock()

    def _get_handler(self) -> GspreadHandler:
        if self._handler is not None:
            return self._handler
        with self._lock:
            if self._handler is not None:
                return self._handler
            last_error: Exception | None = None
            for attempt in range(3):
                try:
                    self._handler = GspreadHandler(self.book_name)
                    return self._handler
                except Exception as error:
                    last_error = error
                    if attempt < 2:
                        time.sleep(2**attempt)
            assert last_error is not None
            raise last_error

    def get_spreadsheet_url(self) -> str:
        try:
            return cast(str, self._get_handler().get_spreadsheet_url())
        except Exception:
            log.exception("Google Sheets is unavailable.")
            return ""

    def __getattr__(self, name: str) -> Any:
        return getattr(self._get_handler(), name)


_expense_book_name = f"CF ({get_fiscal_year()}年度)"
gspread_handler: Any = _LazyGspreadHandler(_expense_book_name)
_sync_worker_task: asyncio.Task[None] | None = None
_sync_worker: SheetsSyncWorker | None = None
asset_manager: AssetManager = AssetManager()
notification_manager: NotificationManager = NotificationManager()
_df_cache_record: dict = {}
_df_cache_record_lock = threading.Lock()
_RECORD_CACHE_TTL = 300
_df_cache_asset_table: dict = {}
_df_cache_asset_table_lock = threading.Lock()
_df_cache_asset_history: dict = {}
_ASSET_HISTORY_CACHE_TTL = 300
_ASSET_CACHE_TTL: dict[str, int] = {
    "df_summary": 30,
    "df_stock": 30,
    "df_items": 300,
    "df_records": 86400,
}


@app.on_event("startup")
async def start_sheets_sync_worker() -> None:
    log.info("start 'start_sheets_sync_worker' function")
    global _sync_worker, _sync_worker_task
    try:
        if _sync_worker_task is not None:
            return
        server_tools = ServerTools(app, gspread_handler)
        _sync_worker = SheetsSyncWorker(
            server_tools.expense_handler.history_store,
            SheetsSyncRouter(_LazyGspreadHandler),
        )
        _sync_worker_task = asyncio.create_task(_sync_worker.run())
    finally:
        log.info("end 'start_sheets_sync_worker' function")


@app.on_event("shutdown")
async def stop_sheets_sync_worker() -> None:
    log.info("start 'stop_sheets_sync_worker' function")
    global _sync_worker, _sync_worker_task
    try:
        if _sync_worker_task is None:
            return
        if _sync_worker is not None:
            _sync_worker.stop()
        await _sync_worker_task
    finally:
        _sync_worker = None
        _sync_worker_task = None
        log.info("end 'stop_sheets_sync_worker' function")


def get_cached_records(
    server_tools: ServerTools,
) -> pd.DataFrame:
    return get_cached_records_with_monthly_cache(server_tools)[0]


def get_cached_records_with_monthly_cache(
    server_tools: ServerTools,
) -> tuple[pd.DataFrame, dict]:
    log.info("start 'get_cached_records' method")
    try:
        if _is_record_cache_valid():
            log.debug(f"returning cache DataFrame (< {_RECORD_CACHE_TTL}s)")
            return _get_record_cache_snapshot()

        with _df_cache_record_lock:
            if _is_record_cache_valid():
                log.debug("returning cache DataFrame after waiting for refresh")
                return _get_record_cache_snapshot()

            log.debug("generate new DataFrame")
            df_records = get_dataframes(server_tools)
            monthly_df_cache: dict = {}
            _df_cache_record["df_records"] = df_records
            _df_cache_record["record_snapshot"] = (
                df_records,
                monthly_df_cache,
            )
            _df_cache_record["graph_html"] = {}
            _df_cache_record["monthly_df"] = monthly_df_cache
            _df_cache_record["timestamp"] = dt.datetime.now()
            return _get_record_cache_snapshot()
    finally:
        log.info("end 'get_cached_records' method")


def _is_record_cache_valid() -> bool:
    if not _df_cache_record:
        return False
    now = dt.datetime.now()
    timestamp = _df_cache_record.get("timestamp", now)
    if not isinstance(timestamp, dt.datetime):
        return False
    cache_life_time = (now - timestamp).total_seconds()
    return cache_life_time < _RECORD_CACHE_TTL


def _get_record_cache_snapshot() -> tuple[pd.DataFrame, dict]:
    snapshot = _df_cache_record["record_snapshot"]
    cached_records, monthly_df_cache = snapshot
    return pd.DataFrame(cached_records), monthly_df_cache


def get_cached_monthly_df(
    server_tools: ServerTools,
    df_records: pd.DataFrame,
    monthly_df_cache: dict,
) -> pd.DataFrame:
    """同じレコードスナップショットの月別集計を一度だけ生成する。"""
    monthly_df = cast(
        pd.DataFrame,
        get_cached_value(
            _df_cache_record,
            _df_cache_record_lock,
            "monthly_df",
            ("monthly_df",),
            lambda: server_tools.graph_generator.generate_monthly_df(
                df_records
            ),
            value_cache=monthly_df_cache,
        ),
    )
    return monthly_df


def _clear_record_cache() -> None:
    """支出データと、それを元にしたグラフHTMLを破棄する。"""
    with _df_cache_record_lock:
        _df_cache_record.clear()


def get_cached_asset_table(
    asset_manager: AssetManager,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    log.info("start 'get_cached_asset_table' method")
    try:
        expired_keys = _get_expired_asset_cache_keys()
        if not expired_keys:
            log.debug("returning asset cache")
            return _get_asset_cache_dataframes()

        # Prevent concurrent requests from refreshing the same snapshot.
        with _df_cache_asset_table_lock:
            expired_keys = _get_expired_asset_cache_keys()
            if not expired_keys:
                log.debug("returning asset cache after waiting for refresh")
                return _get_asset_cache_dataframes()

            log.debug(f"refreshing asset data: {expired_keys}")
            try:
                data = asset_manager.get_asset_data(set(expired_keys))
            except Exception:
                _df_cache_asset_table["stale"] = True
                log.exception(
                    "Failed to refresh asset data; using cached data."
                )
                return _get_asset_cache_dataframes()

            failed_keys = set(expired_keys) - set(data)
            if failed_keys:
                log.warning(
                    "Asset data unavailable for: %s",
                    ", ".join(sorted(failed_keys)),
                )
            refreshed_at = dt.datetime.now()
            for key, dataframe in data.items():
                _df_cache_asset_table[key] = dataframe
                _df_cache_asset_table[f"{key}_timestamp"] = refreshed_at
            _df_cache_asset_table["stale"] = bool(failed_keys)
            if not failed_keys:
                _df_cache_asset_table["graph_html"] = {}
            return _get_asset_cache_dataframes()
    finally:
        log.info("end 'get_cached_asset_table' method")


def _get_expired_asset_cache_keys() -> list[str]:
    now = dt.datetime.now()
    return [
        key
        for key, ttl in _ASSET_CACHE_TTL.items()
        if key not in _df_cache_asset_table
        or (
            now - _df_cache_asset_table.get(f"{key}_timestamp", now)
        ).total_seconds()
        >= ttl
    ]


def _get_asset_cache_dataframes() -> (
    tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]
):
    df_summary = pd.DataFrame(_df_cache_asset_table.get("df_summary"))
    df_items = pd.DataFrame(_df_cache_asset_table.get("df_items"))
    df_records = pd.DataFrame(_df_cache_asset_table.get("df_records"))
    df_stock = pd.DataFrame(_df_cache_asset_table.get("df_stock"))
    if {"ticker", "valuation"}.issubset(df_items.columns):
        df_jpy = df_items.loc[df_items["ticker"] == "現金(日本円)"]
        if not df_jpy.empty:
            df_stock = pd.concat(
                [
                    df_stock,
                    pd.DataFrame(
                        dict(
                            ticker=["JPY"],
                            price=[pd.NA],
                            change_pct=[0],
                            change_pct_weekly=[0],
                            change_pct_monthly=[0],
                            drawdown=[0],
                            change_pct_yen=[0],
                            change_yen=[0],
                            valuation=[df_jpy["valuation"].iloc[0]],
                            profit=[0],
                            roi=[0],
                        )
                    ),
                ],
                ignore_index=True,
            )
    df_stock.index = pd.RangeIndex(1, len(df_stock) + 1)
    return df_summary, df_items, df_records, df_stock


def get_cached_asset_history_records(
    asset_manager: AssetManager,
) -> pd.DataFrame:
    """日次資産履歴をキャッシュして取得する。"""
    now = dt.datetime.now()
    timestamp = _df_cache_asset_history.get("timestamp", now)
    if (
        "df" in _df_cache_asset_history
        and (now - timestamp).total_seconds() < _ASSET_HISTORY_CACHE_TTL
    ):
        return cast(pd.DataFrame, _df_cache_asset_history["df"])
    with _df_cache_asset_table_lock:
        now = dt.datetime.now()
        timestamp = _df_cache_asset_history.get("timestamp", now)
        if (
            "df" not in _df_cache_asset_history
            or (now - timestamp).total_seconds() >= _ASSET_HISTORY_CACHE_TTL
        ):
            _df_cache_asset_history["df"] = (
                asset_manager.get_daily_asset_history_data()
            )
            _df_cache_asset_history["timestamp"] = now
        return cast(pd.DataFrame, _df_cache_asset_history["df"])


@app.middleware("http")
async def no_cache_middleware(
    request: Request, call_next: Callable[..., Any]
) -> Response:
    """
    /static/のキャッシュを無効化
    """
    response = cast(Response, await call_next(request))
    if (
        request.url.path.startswith("/static/")
        or request.url.path == "/service-worker.js"
    ):
        response.headers["Cache-Control"] = (
            "no-store, no-cache, must-revalidate, max-age=0"
        )
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


@app.get("/service-worker.js")
async def service_worker() -> FileResponse:
    """Serve the worker from the origin root so its default scope is "/"."""
    return FileResponse(
        "src/expense/static/service-worker.js",
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/manifest.json")
async def manifest() -> FileResponse:
    """
    manifest.json を返すエンドポイント
    """
    log.info("Serving manifest.json")
    return FileResponse("static/manifest.json")


@lru_cache(maxsize=1)
def _get_plotlyjs_bundle() -> str:
    return cast(str, get_plotlyjs())


@app.get("/plotly.js")
def plotlyjs() -> Response:
    return Response(
        content=_get_plotlyjs_bundle(),
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/api/notifications/config", response_class=JSONResponse)
def notification_config() -> JSONResponse:
    try:
        config = notification_manager.get_public_config()
        return JSONResponse(config)
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)


@app.post("/api/notifications/subscription", response_class=JSONResponse)
async def save_notification_subscription(request: Request) -> JSONResponse:
    subscription = await request.json()
    if not isinstance(subscription, dict):
        return JSONResponse({"error": "Invalid subscription."}, status_code=400)
    try:
        notification_manager.save_subscription(subscription)
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    return JSONResponse({"status": "ok"})


@app.delete("/api/notifications/subscription", response_class=JSONResponse)
async def delete_notification_subscription(request: Request) -> JSONResponse:
    subscription = await request.json()
    endpoint = (
        subscription.get("endpoint") if isinstance(subscription, dict) else None
    )
    if not isinstance(endpoint, str) or not endpoint:
        return JSONResponse(
            {"error": "Invalid subscription endpoint."}, status_code=400
        )
    notification_manager.delete_subscription(endpoint)
    return JSONResponse({"status": "ok"})


@app.get("/", response_class=HTMLResponse)
def read_root(
    request: Request,
    status: bool | None = None,
    msg: str | None = None,
    info: str | None = None,
) -> HTMLResponse:
    """
    トップページ
    """
    log.info("start 'read_root' method")
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    theme = request.cookies.get("theme", "light")
    fiscal_year = get_fiscal_year()
    log.info("end 'read_root' method")
    return server_tools.templates.TemplateResponse(
        "index.j2",
        {
            "request": request,
            "status": status,
            "msg": msg,
            "info": info,
            "icons": server_tools.icons,
            "theme": theme,
            "expense_date_range": (
                dt.date(fiscal_year, 4, 1).isoformat(),
                dt.date(fiscal_year + 1, 3, 31).isoformat(),
            ),
            "today": dt.date.today().isoformat(),
            "items": ["[HEAD] 支出タイプ", *server_tools.expense_types],
            "expense_type_order": server_tools.expense_type_order,
            "record_type_groups": server_tools.record_type_groups,
            "sync_overview": {
                "counts": {
                    "pending": 0,
                    "syncing": 0,
                    "retrying": 0,
                    "interrupted": 0,
                },
                "records": {},
            },
            "plotly_version": plotly.__version__,
            "home_data_loading": True,
        },
    )


@app.get("/api/home", response_class=HTMLResponse)
def home_content(request: Request) -> HTMLResponse:
    """トップページの履歴や集計をHTMLで返す。"""
    server_tools = ServerTools(app, gspread_handler)
    commons = server_tools.generate_commons(request)
    commons["home_data_loading"] = False
    commons["plotly_version"] = plotly.__version__
    response = server_tools.templates.TemplateResponse(
        "index.j2", {"request": request, **commons}
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/no_spend_days", response_class=JSONResponse)
def get_no_spend_days(month: str) -> JSONResponse:
    """Return fixed and variable expense dates for a calendar month."""
    try:
        month_start = dt.date.fromisoformat(f"{month}-01")
    except ValueError as error:
        raise HTTPException(
            status_code=422, detail="month must use YYYY-MM format"
        ) from error
    if month_start.strftime("%Y-%m") != month:
        raise HTTPException(
            status_code=422, detail="month must use YYYY-MM format"
        )

    next_month = (
        dt.date(month_start.year + 1, 1, 1)
        if month_start.month == 12
        else dt.date(month_start.year, month_start.month + 1, 1)
    )
    server_tools = ServerTools(app, gspread_handler)
    records = server_tools.expense_handler.history_store.expense_types_between(
        month_start.isoformat(), next_month.isoformat()
    )
    excluded_types = set(server_tools.exclude_types)
    expense_dates = sorted(
        {
            expense_date
            for expense_date, expense_type in records
            if expense_type in server_tools.variable_types
            and expense_type not in excluded_types
        }
    )
    fixed_expense_dates = sorted(
        {
            expense_date
            for expense_date, expense_type in records
            if expense_type in server_tools.fixed_types
            and expense_type not in excluded_types
        }
    )
    return JSONResponse(
        content={
            "month": month,
            "expense_dates": expense_dates,
            "fixed_expense_dates": fixed_expense_dates,
        },
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/no_spend_days/expenses", response_class=JSONResponse)
def get_no_spend_day_expenses(date: str) -> JSONResponse:
    """Return configured expense details for a specific calendar day."""
    try:
        target_date = dt.date.fromisoformat(date)
    except ValueError as error:
        raise HTTPException(
            status_code=422, detail="date must use YYYY-MM-DD format"
        ) from error
    if target_date.isoformat() != date:
        raise HTTPException(
            status_code=422, detail="date must use YYYY-MM-DD format"
        )

    next_date = target_date + dt.timedelta(days=1)
    server_tools = ServerTools(app, gspread_handler)
    excluded_types = set(
        server_tools.all_income_types + server_tools.exclude_types
    )
    expenses = [
        {
            "expense_type": expense_type,
            "expense_memo": expense_memo,
            "expense_amount": expense_amount,
        }
        for expense_type, expense_memo, expense_amount in (
            server_tools.expense_handler.history_store.expenses_between(
                target_date.isoformat(), next_date.isoformat()
            )
        )
        if expense_type not in excluded_types
    ]
    return JSONResponse(
        content={"date": date, "expenses": expenses},
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/no_spend_days/month_expenses", response_class=JSONResponse)
def get_no_spend_month_expenses(month: str) -> JSONResponse:
    """Return configured expense details for a calendar month."""
    try:
        month_start = dt.date.fromisoformat(f"{month}-01")
    except ValueError as error:
        raise HTTPException(
            status_code=422, detail="month must use YYYY-MM format"
        ) from error
    if month_start.strftime("%Y-%m") != month:
        raise HTTPException(
            status_code=422, detail="month must use YYYY-MM format"
        )

    next_month = (
        dt.date(month_start.year + 1, 1, 1)
        if month_start.month == 12
        else dt.date(month_start.year, month_start.month + 1, 1)
    )
    server_tools = ServerTools(app, gspread_handler)
    excluded_types = set(
        server_tools.all_income_types + server_tools.exclude_types
    )
    expenses = [
        {
            "date": expense_date,
            "expense_type": expense_type,
            "expense_memo": expense_memo,
            "expense_amount": expense_amount,
        }
        for expense_date, expense_type, expense_memo, expense_amount in (
            server_tools.expense_handler.history_store.expense_records_between(
                month_start.isoformat(), next_month.isoformat()
            )
        )
        if expense_type not in excluded_types
    ]
    return JSONResponse(
        content={"month": month, "expenses": expenses},
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/spreadsheet_url", response_class=JSONResponse)
def get_spreadsheet_url() -> JSONResponse:
    return JSONResponse(
        content={"url": gspread_handler.get_spreadsheet_url()},
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/sync/status", response_class=JSONResponse)
def get_sync_status() -> JSONResponse:
    log.info("start 'get_sync_status' method")
    try:
        server_tools = ServerTools(app, gspread_handler)
        max_n_records = (
            server_tools.config.get("web_ui", {})
            .get("record_table", {})
            .get("max_n_records", 5000)
        )
        return JSONResponse(
            content=server_tools.expense_handler.get_sync_overview(
                max_n_records
            ),
            headers={"Cache-Control": "no-store"},
        )
    finally:
        log.info("end 'get_sync_status' method")


@app.post("/api/sync/retry", response_class=JSONResponse)
def retry_sheets_sync() -> JSONResponse:
    log.info("start 'retry_sheets_sync' method")
    try:
        server_tools = ServerTools(app, gspread_handler)
        retried = (
            server_tools.expense_handler.history_store.retry_all_sync_events()
        )
        return JSONResponse(
            content={"retried": retried},
            headers={"Cache-Control": "no-store"},
        )
    finally:
        log.info("end 'retry_sheets_sync' method")


@app.post("/api/sync/interrupt", response_class=JSONResponse)
def interrupt_sheets_sync() -> JSONResponse:
    log.info("start 'interrupt_sheets_sync' method")
    try:
        server_tools = ServerTools(app, gspread_handler)
        interrupted = (
            server_tools.expense_handler.history_store.interrupt_failed_sync_events()
        )
        return JSONResponse(
            content={"interrupted": interrupted},
            headers={"Cache-Control": "no-store"},
        )
    finally:
        log.info("end 'interrupt_sheets_sync' method")


@app.post(
    "/api/sync/records/{record_id}/interrupt", response_class=JSONResponse
)
def interrupt_record_sheets_sync(
    record_id: int = FastAPIPath(gt=0),
) -> JSONResponse:
    try:
        server_tools = ServerTools(app, gspread_handler)
        interrupted = (
            server_tools.expense_handler.history_store.interrupt_sync_events(
                record_id
            )
        )
        return JSONResponse(
            content={"interrupted": interrupted},
            headers={"Cache-Control": "no-store"},
        )
    finally:
        log.info("end 'interrupt_record_sheets_sync' method")


@app.post("/api/sync/records/{record_id}/retry", response_class=JSONResponse)
def retry_record_sheets_sync(
    record_id: int = FastAPIPath(gt=0),
) -> JSONResponse:
    try:
        server_tools = ServerTools(app, gspread_handler)
        retried = server_tools.expense_handler.history_store.retry_sync_events(
            record_id
        )
        return JSONResponse(
            content={"retried": retried},
            headers={"Cache-Control": "no-store"},
        )
    finally:
        log.info("end 'retry_record_sheets_sync' method")


@app.get("/api/ocr/latest", response_class=JSONResponse)
def get_latest_ocr_screenshot() -> JSONResponse:
    """最新のOCR対象画像を返すエンドポイント"""
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    screenshot_data = server_tools.get_latest_screenshot_data()
    screenshot_name = screenshot_data["screenshot_name"]
    if screenshot_name:
        screenshot_data["screenshot_name"] = os.path.basename(screenshot_name)
    return JSONResponse(content=screenshot_data)


def build_asset_summary_dict(
    df_summary: pd.DataFrame, df_items: pd.DataFrame, df_stock: pd.DataFrame
) -> dict:
    df_usdjpy = (
        df_stock.loc[df_stock["ticker"] == "USDJPY"]
        if "ticker" in df_stock.columns
        else pd.DataFrame()
    )
    if not df_usdjpy.empty and "change_pct" in df_usdjpy.columns:
        usdjpy_chg = df_usdjpy["change_pct"].iloc[0]
    else:
        usdjpy_chg = None

    summary_list = df_summary.to_dict(orient="records")
    summary = summary_list[0] if summary_list else {}
    unavailable = "取得不可"

    if "valuation" in df_items.columns:
        summary["total"] = f"¥{df_items['valuation'].sum():,.0f}"
    else:
        summary["total"] = unavailable
    if {"change_jpy", "change_pct"}.issubset(summary):
        summary["change"] = (
            f" {'+' if summary['change_jpy'] >= 0 else '-'}"
            f"¥{abs(summary['change_jpy']):,.0f}"
            f" ( {'+' if summary['change_pct'] >= 0 else '-'}"
            f"{abs(summary['change_pct']):,.2f}% )"
        )
    else:
        summary["change"] = unavailable
    summary["drawdown"] = (
        f"{summary['drawdown']:,.2f}%" if "drawdown" in summary else "-"
    )
    summary["usdjpy"] = (
        f"¥{summary['usdjpy']:,.2f}" if "usdjpy" in summary else unavailable
    )
    summary["change_usdjpy"] = (
        f"{'+' if usdjpy_chg >= 0 else '-'}{abs(usdjpy_chg):,.2f}%"
        if usdjpy_chg is not None
        else unavailable
    )
    if "profit" in df_items.columns:
        profit = df_items["profit"].sum()
        summary["profit"] = f"{'+' if profit >= 0 else '-'}¥{abs(profit):,.0f}"
    else:
        summary["profit"] = unavailable
    summary["profit_etf"] = (
        f"{'+' if summary['profit_etf'] >= 0 else '-'}"
        f"¥{abs(summary['profit_etf']):,.0f}"
        if "profit_etf" in summary
        else unavailable
    )
    summary["roi"] = (
        f"{'+' if summary['roi'] >= 0 else '-'}" f"{abs(summary['roi']):,.2f}%"
        if "roi" in summary
        else unavailable
    )
    return summary


def _get_asset_management_context(
    request: Request,
    server_tools: ServerTools,
    status: bool | None = None,
    msg: str | None = None,
    info: str | None = None,
    data_loading: bool = False,
) -> dict[str, Any]:
    context: dict[str, Any] = {
        "request": request,
        "status": status,
        "msg": msg,
        "info": info,
        "icons": server_tools.icons,
        "theme": request.cookies.get("theme", "light"),
        "plotly_version": plotly.__version__,
        "asset_data_loading": data_loading,
    }
    if data_loading:
        return context

    df_summary, df_items, _, df_stock = get_cached_asset_table(asset_manager)
    context["asset_data_stale"] = bool(
        _df_cache_asset_table.get("stale", False)
    )
    summary = build_asset_summary_dict(df_summary, df_items, df_stock)
    items = df_items.to_dict(orient="records")
    allocation_config = server_tools.config.get("asset_management", {}).get(
        "allocation", {}
    )
    target_weights = allocation_config.get("target_weights", {})
    tolerance_percent = allocation_config.get("tolerance_percent", 0.0)
    asset_allocation = (
        asset_manager.build_asset_allocation(
            df_items, target_weights, tolerance_percent, df_summary
        )
        if not df_items.empty
        else []
    )
    allocation_adjustments = [
        allocation["ticker"]
        for allocation in asset_allocation
        if allocation["action"] != "調整不要"
    ]
    asset_tickers = (
        [
            ticker
            for ticker in df_stock["ticker"].dropna().unique().tolist()
            if ticker != "JPY"
        ]
        if "ticker" in df_stock.columns
        else []
    )
    asset_tickers.extend(["VIX", "High Yield Spread"])
    context.update(
        {
            "today": dt.datetime.today(),
            "asset_summary": summary,
            "asset_items": items,
            "asset_allocation": asset_allocation,
            "allocation_adjustments": allocation_adjustments,
            "allocation_tolerance_percent": tolerance_percent,
            "asset_tickers": asset_tickers,
        }
    )
    return context


@app.get("/asset_management", response_class=HTMLResponse)
def asset_management(
    request: Request,
    status: bool | None = None,
    msg: str | None = None,
    info: str | None = None,
) -> HTMLResponse:
    """
    資産管理ページ
    """
    log.info("start 'asset_management' method")
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    log.info("end 'asset_management' method")
    return server_tools.templates.TemplateResponse(
        "asset_management.j2",
        _get_asset_management_context(
            request, server_tools, status, msg, info, data_loading=True
        ),
    )


@app.get("/api/asset_management/content", response_class=HTMLResponse)
def asset_management_content(request: Request) -> HTMLResponse:
    server_tools = ServerTools(app, gspread_handler)
    response = server_tools.templates.TemplateResponse(
        "asset_management.j2",
        _get_asset_management_context(request, server_tools),
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/asset_spreadsheet_url", response_class=JSONResponse)
def get_asset_spreadsheet_url() -> JSONResponse:
    return JSONResponse(
        content={"url": asset_manager.get_spreadsheet_url()},
        headers={"Cache-Control": "no-store"},
    )


def _get_asset_advice_payload() -> tuple[dict[str, Any], str]:
    df_summary, df_items, df_records, df_stock = get_cached_asset_table(
        asset_manager
    )
    df_daily_records = get_cached_asset_history_records(asset_manager)
    if not df_daily_records.empty:
        df_daily_records = df_daily_records.sort_values("date").tail(14)
    allocation_config = asset_manager.config.get("asset_management", {}).get(
        "allocation", {}
    )
    advisor_config = asset_manager.config.get("asset_management", {}).get(
        "ai_advisor", {}
    )
    configured_model = advisor_config.get("model", DEFAULT_MODEL)
    model = (
        configured_model.strip()
        if isinstance(configured_model, str) and configured_model.strip()
        else DEFAULT_MODEL
    )
    allocations = asset_manager.build_asset_allocation(
        df_items,
        allocation_config.get("target_weights", {}),
        allocation_config.get("tolerance_percent", 0.0),
        df_summary,
    )
    payload = {
        "as_of": dt.date.today().isoformat(),
        "portfolio_summary": json.loads(
            df_summary.to_json(orient="records", date_format="iso")
        ),
        "holdings": json.loads(
            df_items.to_json(orient="records", date_format="iso")
        ),
        "allocation_tolerance_percent": allocation_config.get(
            "tolerance_percent", 0.0
        ),
        "allocation_targets_and_actions": allocations,
        "market_indicators": json.loads(
            df_stock.to_json(orient="records", date_format="iso")
        ),
        "monthly_asset_history": json.loads(
            df_records.to_json(orient="records", date_format="iso")
        ),
        "recent_daily_asset_history": json.loads(
            df_daily_records.to_json(orient="records", date_format="iso")
        ),
    }
    return payload, model


@app.post("/api/asset_advice", response_class=JSONResponse)
def get_asset_advice(force: bool = False) -> JSONResponse:
    """資産情報をもとに当日分のAIアドバイスを取得する。"""
    payload, model = _get_asset_advice_payload()

    try:
        advice, cached = get_daily_asset_advice(
            payload,
            asset_manager.cache_path,
            os.getenv("OPENAI_API_KEY"),
            model=model,
            force=force,
        )
    except AssetAdviceConfigurationError as error:
        return JSONResponse(
            status_code=503,
            content={"error": str(error), "code": "missing_api_key"},
        )
    except AssetAdviceRequestError:
        log.exception("Failed to generate asset advice.")
        return JSONResponse(
            status_code=502,
            content={
                "error": "OpenAIから分析結果を取得できませんでした。",
                "code": "openai_unavailable",
            },
        )

    return JSONResponse(
        content={
            "advice_html": render_asset_advice(advice),
            "cached": cached,
        }
    )


@app.post("/api/asset_advice/stream")
def stream_asset_advice(force: bool = False) -> StreamingResponse:
    """AIアドバイスをSSEで逐次配信する。"""
    payload, model = _get_asset_advice_payload()

    def events() -> Any:
        try:
            for (
                advice_html,
                done,
                cached,
                generated_at,
            ) in stream_daily_asset_advice(
                payload,
                asset_manager.cache_path,
                os.getenv("OPENAI_API_KEY"),
                model=model,
                force=force,
            ):
                yield "data: " + json.dumps(
                    {
                        "advice_html": advice_html,
                        "done": done,
                        "cached": cached,
                        "generated_at": generated_at,
                    },
                    ensure_ascii=False,
                ) + "\n\n"
        except AssetAdviceConfigurationError as error:
            yield "data: " + json.dumps(
                {"error": str(error), "code": "missing_api_key"},
                ensure_ascii=False,
            ) + "\n\n"
        except AssetAdviceRequestError:
            log.exception("Failed to stream asset advice.")
            yield "data: " + json.dumps(
                {
                    "error": "OpenAIから分析結果を取得できませんでした。",
                    "code": "openai_unavailable",
                },
                ensure_ascii=False,
            ) + "\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _stream_asset_advice_chat_events(
    payload: dict[str, Any],
    advice: Any,
    messages: Any,
    api_key: str,
    model: str,
) -> Any:
    reply_parts: list[str] = []
    sources: list[dict[str, str]] = []
    source_urls: set[str] = set()
    try:
        for event_type, value in stream_asset_advice_chat_reply(
            payload, advice, messages, api_key, model=model
        ):
            if event_type == "delta":
                reply_parts.append(value)
                yield "data: " + json.dumps(
                    {
                        "reply_html": render_asset_advice("".join(reply_parts)),
                        "done": False,
                    },
                    ensure_ascii=False,
                ) + "\n\n"
            elif event_type == "citation" and len(sources) < 8:
                url = value.get("url")
                if not isinstance(url, str) or len(url) > 2048:
                    continue
                try:
                    parsed_url = urlsplit(url)
                except ValueError:
                    continue
                if (
                    parsed_url.scheme != "https"
                    or not parsed_url.hostname
                    or url in source_urls
                ):
                    continue
                title = value.get("title")
                sources.append(
                    {
                        "title": (
                            title[:200]
                            if isinstance(title, str) and title.strip()
                            else parsed_url.hostname
                        ),
                        "url": url,
                    }
                )
                source_urls.add(url)
        reply = "".join(reply_parts).strip()
        if not reply:
            raise AssetAdviceRequestError("OpenAI returned no chat reply.")
        yield "data: " + json.dumps(
            {
                "reply_markdown": reply,
                "reply_html": render_asset_advice(reply),
                "sources": sources,
                "done": True,
            },
            ensure_ascii=False,
        ) + "\n\n"
    except AssetAdviceConfigurationError as error:
        yield "data: " + json.dumps(
            {"error": str(error), "done": True}, ensure_ascii=False
        ) + "\n\n"
    except AssetAdviceRequestError:
        log.exception("Failed to stream asset advisor chat reply.")
        yield "data: " + json.dumps(
            {
                "error": "アドバイザーから返答を取得できませんでした。",
                "code": "openai_unavailable",
                "done": True,
            },
            ensure_ascii=False,
        ) + "\n\n"


@app.post("/api/asset_advice/chat", response_class=StreamingResponse)
def chat_with_asset_advisor(body: dict[str, Any]) -> Response:
    """Answer a follow-up question using the current advice and asset data."""
    validation_error = _validate_asset_advice_chat(body)
    if validation_error is not None:
        return validation_error

    advice = body.get("advice")
    messages = body.get("messages")
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return JSONResponse(
            status_code=503,
            content={
                "error": "OPENAI_API_KEYが設定されていません。",
                "code": "missing_api_key",
            },
            headers={"Cache-Control": "no-store"},
        )

    payload, model = _get_asset_advice_payload()
    return StreamingResponse(
        _stream_asset_advice_chat_events(
            payload, advice, messages, api_key, model
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


def _validate_asset_advice_chat(
    body: dict[str, Any],
) -> JSONResponse | None:
    advice = body.get("advice")
    messages = body.get("messages")
    if (
        not isinstance(advice, str)
        or not advice.strip()
        or len(advice) > 12000
        or not isinstance(messages, list)
        or not 1 <= len(messages) <= 20
    ):
        return JSONResponse(
            status_code=400,
            content={"error": "アドバイスか会話内容を確認してください。"},
            headers={"Cache-Control": "no-store"},
        )

    for message in messages:
        role = message.get("role") if isinstance(message, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if (
            not isinstance(message, dict)
            or not isinstance(role, str)
            or role not in {"user", "assistant"}
            or not isinstance(content, str)
            or not content.strip()
        ):
            return JSONResponse(
                status_code=400,
                content={"error": "会話メッセージの形式を確認してください。"},
                headers={"Cache-Control": "no-store"},
            )
        max_message_length = 1500 if role == "user" else 6000
        if len(content) > max_message_length:
            return JSONResponse(
                status_code=400,
                content={"error": "会話メッセージが長すぎます。"},
                headers={"Cache-Control": "no-store"},
            )
    if messages[-1].get("role") != "user":
        return JSONResponse(
            status_code=400,
            content={"error": "質問を入力してから送信してください。"},
            headers={"Cache-Control": "no-store"},
        )
    return None


def get_simulation_averages(
    records: list[dict],
    income_types: list[str],
    exclude_types: list[str],
    today: dt.date,
    average_months: int,
) -> tuple[int, int, int]:
    """今月を除く直近Nカ月の月次収支平均を万円で返す"""
    months = max(1, average_months)
    month_totals: dict[str, list[int]] = {}
    for offset in range(1, months + 1):
        month = today.replace(day=1)
        month -= dt.timedelta(days=month.day)
        for _ in range(offset - 1):
            month = month.replace(day=1) - dt.timedelta(days=1)
        month_totals[month.strftime("%Y-%m")] = [0, 0]

    for record in records:
        record_date = str(record.get("date", ""))[:10]
        month_key = record_date[:7]
        if month_key not in month_totals:
            continue
        amount = int(record.get("expense_amount", 0))
        if record.get("expense_type") in income_types:
            month_totals[month_key][0] += amount
        elif record.get("expense_type") not in exclude_types:
            month_totals[month_key][1] += amount

    income_average_man_yen = round(
        sum(v[0] for v in month_totals.values()) / months / 10000
    )
    expense_average_man_yen = round(
        sum(v[1] for v in month_totals.values()) / months / 10000
    )
    surplus_average_man_yen = max(
        0, income_average_man_yen - expense_average_man_yen
    )
    return (
        income_average_man_yen,
        expense_average_man_yen,
        surplus_average_man_yen,
    )


def _is_local_only_type(server_tools: ServerTools, expense_type: str) -> bool:
    """スプレッドシート未対応の収入タイプか判定する。"""
    return expense_type in (
        server_tools.irregular_income_types
        + server_tools.investment_income_types
        + server_tools.capital_gain_types
    )


@app.get("/simulator", response_class=HTMLResponse)
def simulator(
    request: Request,
    status: bool | None = None,
    msg: str | None = None,
    info: str | None = None,
) -> HTMLResponse:
    """
    独立後シミュレーターページ
    """
    log.info("start 'simulator' method")
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    commons = server_tools.generate_commons(request)
    _, df_items, _, _ = get_cached_asset_table(asset_manager)

    current_assets_val = df_items["valuation"].sum()
    current_assets_man_yen = int(current_assets_val / 10000)
    simulation_config = server_tools.config.get("simulation", {})
    average_months = int(simulation_config.get("average_months", 3))
    (
        average_income_man_yen,
        average_expense_man_yen,
        average_surplus_man_yen,
    ) = get_simulation_averages(
        commons["records"],
        server_tools.simulation_income_types,
        server_tools.simulation_exclude_types,
        dt.date.today(),
        average_months,
    )
    log.info("end 'simulator' method")
    return server_tools.templates.TemplateResponse(
        "simulator.j2",
        {
            "request": request,
            "status": status,
            "msg": msg,
            "info": info,
            "current_assets_man_yen": current_assets_man_yen,
            "average_months": max(1, average_months),
            "average_income_man_yen": average_income_man_yen,
            "average_expense_man_yen": average_expense_man_yen,
            "average_surplus_man_yen": average_surplus_man_yen,
            **commons,
        },
    )


def get_dataframes(
    server_tools: ServerTools,
) -> pd.DataFrame:
    log.info("start 'get_dataframes' method")
    max_n_records = (
        server_tools.config.get("web_ui", {})
        .get("record_table", {})
        .get("max_n_records", 5000)
    )
    try:
        recent_expenses = server_tools.expense_handler.get_recent_expenses(
            max_n_records, drop_duplicates=False, with_date=True
        )
    except Exception:
        recent_expenses = []

    df_records = pd.DataFrame(recent_expenses)
    if not df_records.empty:
        df_records = df_records.loc[
            ~df_records["expense_type"].isin(server_tools.exclude_types)
        ].copy()
        df_records["date"] = pd.to_datetime(
            df_records["date"].map(lambda s: re.sub(r"[^\d\-]+", "", str(s))),
            errors="coerce",
        )
        df_records.dropna(subset=["date"], inplace=True)
    log.info("end 'get_dataframes' method")
    return df_records


@app.get("/api/pie_chart", response_class=JSONResponse)
def get_pie_chart(request: Request, month: str | None = None) -> JSONResponse:
    log.info("start 'get_pie_chart' method")
    server_tools = ServerTools(app, gspread_handler)
    theme = request.cookies.get("theme", "light")
    df_records, monthly_df_cache = get_cached_records_with_monthly_cache(
        server_tools
    )
    graph_html, available_months = get_cached_graph(
        _df_cache_record,
        _df_cache_record_lock,
        ("pie", theme, month or ""),
        lambda: server_tools.graph_generator.generate_pie_chart(
            get_cached_monthly_df(server_tools, df_records, monthly_df_cache),
            df_records,
            target_month=month,
            theme=theme,
            include_plotlyjs=False,
        ),
    )
    log.info("end 'get_pie_chart' method")
    return JSONResponse(
        content={"html": graph_html, "months": available_months}
    )


@app.get("/api/daily_chart", response_class=JSONResponse)
def get_daily_chart(request: Request, month: str | None = None) -> JSONResponse:
    log.info("start 'get_daily_chart' method")
    server_tools = ServerTools(app, gspread_handler)
    theme = request.cookies.get("theme", "light")
    df_records = get_cached_records(server_tools)
    graph_html, available_months = get_cached_graph(
        _df_cache_record,
        _df_cache_record_lock,
        ("daily", theme, month or ""),
        lambda: server_tools.graph_generator.generate_daily_chart(
            df_records,
            target_month=month,
            theme=theme,
            include_plotlyjs=False,
        ),
    )
    log.info("end 'get_daily_chart' method")
    return JSONResponse(
        content={"html": graph_html, "months": available_months}
    )


@app.get("/api/bar_chart", response_class=HTMLResponse)
def get_monthly_bar_chart(request: Request) -> HTMLResponse:
    log.info("start 'get_monthly_bar_chart' method")
    server_tools = ServerTools(app, gspread_handler)
    theme = request.cookies.get("theme", "light")
    df_records, monthly_df_cache = get_cached_records_with_monthly_cache(
        server_tools
    )
    graph_html = get_cached_graph(
        _df_cache_record,
        _df_cache_record_lock,
        ("bar", theme),
        lambda: server_tools.graph_generator.generate_monthly_bar_chart(
            get_cached_monthly_df(server_tools, df_records, monthly_df_cache),
            theme=theme,
            include_plotlyjs=False,
        ),
    )
    log.info("end 'get_monthly_bar_chart' method")
    return HTMLResponse(content=graph_html)


@app.get("/api/no_spend_scatter_chart", response_class=JSONResponse)
def get_no_spend_scatter_chart(
    request: Request, view: str | None = None
) -> JSONResponse:
    log.info("start 'get_no_spend_scatter_chart' method")
    if view is not None and view not in {
        "no_spend_days",
        "previous_month_income",
        "variable_spend_days",
        "average_variable_spend_per_day",
    }:
        raise HTTPException(status_code=422, detail="Unsupported scatter view")

    server_tools = ServerTools(app, gspread_handler)
    df_records = get_cached_records(server_tools)
    views = (
        server_tools.graph_generator.get_no_spend_scatter_views_by_correlation(
            df_records
        )
    )
    view = view or views[0]

    theme = request.cookies.get("theme", "light")
    graph_html = get_cached_graph(
        _df_cache_record,
        _df_cache_record_lock,
        ("no_spend_scatter", theme, view),
        lambda: server_tools.graph_generator.generate_no_spend_scatter_chart(
            df_records, view=view, theme=theme, include_plotlyjs=False
        ),
    )
    log.info("end 'get_no_spend_scatter_chart' method")
    return JSONResponse(content={"html": graph_html, "views": views})


@app.get("/api/monthly_expense_variance_chart", response_class=JSONResponse)
def get_monthly_expense_variance_chart(
    request: Request, month: str | None = None
) -> JSONResponse:
    log.info("start 'get_monthly_expense_variance_chart' method")
    if month is not None:
        try:
            target_month = pd.Period(month, freq="M")
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail="Invalid month"
            ) from exc
        if target_month.strftime(
            "%Y-%m"
        ) != month or target_month > pd.Timestamp.today().to_period("M"):
            raise HTTPException(status_code=422, detail="Invalid month")

    server_tools = ServerTools(app, gspread_handler)
    df_records = get_cached_records(server_tools)
    theme = request.cookies.get("theme", "light")
    graph_html, available_months = get_cached_graph(
        _df_cache_record,
        _df_cache_record_lock,
        ("monthly_expense_variance", theme, month or ""),
        lambda: server_tools.graph_generator.generate_monthly_expense_variance_chart(
            df_records,
            target_month=month,
            theme=theme,
            include_plotlyjs=False,
        ),
    )
    log.info("end 'get_monthly_expense_variance_chart' method")
    return JSONResponse(
        content={"html": graph_html, "months": available_months}
    )


@app.get("/api/annual_fiscal_report_chart", response_class=JSONResponse)
def get_annual_fiscal_report_chart(
    request: Request, year: str | None = None
) -> JSONResponse:
    log.info("start 'get_annual_fiscal_report_chart' method")
    server_tools = ServerTools(app, gspread_handler)
    theme = request.cookies.get("theme", "light")
    df_records = get_cached_records(server_tools)
    graph_html, available_years = get_cached_graph(
        _df_cache_record,
        _df_cache_record_lock,
        ("annual_fiscal_report", theme, year or ""),
        lambda: server_tools.graph_generator.generate_annual_fiscal_report_chart(
            df_records, target_year=year, theme=theme, include_plotlyjs=False
        ),
    )
    log.info("end 'get_annual_fiscal_report_chart' method")
    return JSONResponse(content={"html": graph_html, "years": available_years})


@app.get("/api/annual_fiscal_sankey_chart", response_class=JSONResponse)
def get_annual_fiscal_sankey_chart(
    request: Request, year: str | None = None
) -> JSONResponse:
    log.info("start 'get_annual_fiscal_sankey_chart' method")
    server_tools = ServerTools(app, gspread_handler)
    theme = request.cookies.get("theme", "light")
    df_records = get_cached_records(server_tools)
    graph_html, available_years = get_cached_graph(
        _df_cache_record,
        _df_cache_record_lock,
        ("annual_fiscal_sankey", theme, year or ""),
        lambda: server_tools.graph_generator.generate_annual_fiscal_sankey_chart(
            df_records,
            target_year=year,
            theme=theme,
            include_plotlyjs=False,
        ),
    )
    log.info("end 'get_annual_fiscal_sankey_chart' method")
    return JSONResponse(content={"html": graph_html, "years": available_years})


@app.get("/api/fiscal_asset_history_chart", response_class=JSONResponse)
def get_fiscal_asset_history_chart(
    request: Request, year: str | None = None
) -> JSONResponse:
    log.info("start 'get_fiscal_asset_history_chart' method")
    server_tools = ServerTools(app, gspread_handler)
    theme = request.cookies.get("theme", "light")
    df_records = get_cached_records(server_tools)
    graph_html, available_years = get_cached_graph(
        _df_cache_record,
        _df_cache_record_lock,
        ("fiscal_asset_history", theme, year or ""),
        lambda: server_tools.graph_generator.generate_fiscal_asset_history_chart(
            df_records,
            target_year=year,
            theme=theme,
            include_plotlyjs=False,
        ),
    )
    log.info("end 'get_fiscal_asset_history_chart' method")
    return JSONResponse(content={"html": graph_html, "years": available_years})


@app.get("/api/asset_summary", response_class=HTMLResponse)
def get_asset_summary(request: Request) -> HTMLResponse:
    log.info("start 'get_asset_summary' method")
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    df_summary, df_items, df_records, df_stock = get_cached_asset_table(
        asset_manager
    )
    summary = build_asset_summary_dict(df_summary, df_items, df_stock)
    log.info("end 'get_asset_summary' method")
    return server_tools.templates.TemplateResponse(
        "asset_summary_content.j2",
        {
            "request": request,
            "icons": server_tools.icons,
            "today": dt.datetime.today(),
            "asset_summary": summary,
        },
    )


@app.get("/api/asset_pie_chart", response_class=HTMLResponse)
def get_asset_pie_chart(request: Request) -> HTMLResponse:
    log.info("start 'get_asset_pie_chart' method")
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    theme = request.cookies.get("theme", "light")
    df_summary, df_items, df_records, df_stock = get_cached_asset_table(
        asset_manager
    )
    graph_html = get_cached_graph(
        _df_cache_asset_table,
        _df_cache_asset_table_lock,
        ("asset_pie", theme),
        lambda: server_tools.graph_generator.generate_asset_pie_chart(
            df_items,
            theme=theme,
            include_plotlyjs=False,
        ),
    )
    log.info("end 'get_asset_pie_chart' method")
    return HTMLResponse(content=graph_html)


@app.get("/api/asset_waterfall_chart", response_class=HTMLResponse)
def get_asset_waterfall_chart(request: Request) -> HTMLResponse:
    log.info("start 'get_asset_waterfall_chart' method")
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    theme = request.cookies.get("theme", "light")
    df_summary, df_items, df_records, df_stock = get_cached_asset_table(
        asset_manager
    )
    graph_html = get_cached_graph(
        _df_cache_asset_table,
        _df_cache_asset_table_lock,
        ("asset_waterfall", theme),
        lambda: server_tools.graph_generator.generate_asset_waterfall_chart(
            df_items, theme=theme, include_plotlyjs=False
        ),
    )
    log.info("end 'get_asset_waterfall_chart' method")
    return HTMLResponse(content=graph_html)


@app.get("/api/asset_recently_history_chart", response_class=HTMLResponse)
def get_asset_recently_history_chart(request: Request) -> HTMLResponse:
    log.info("start 'get_asset_recently_history_chart' method")
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    theme = request.cookies.get("theme", "light")
    _, df_items, df_monthly, _ = get_cached_asset_table(asset_manager)
    df_records = get_cached_asset_history_records(asset_manager)
    if df_records.empty:
        df_records = df_monthly
    if df_records.empty:
        log.info("No asset history data for recent history graph.")
        return HTMLResponse(content="")

    latest_invest_amount = df_records["invest_amount"].iloc[-1]
    current_valuation = df_items["valuation"].sum()
    df_records = pd.concat(
        [
            df_records,
            pd.DataFrame(
                [
                    {
                        "date": dt.date.today(),
                        "invest_amount": latest_invest_amount,
                        "valuation": current_valuation,
                        "profit": current_valuation - latest_invest_amount,
                    }
                ]
            ),
        ],
        ignore_index=True,
    )
    graph_html = get_cached_graph(
        _df_cache_asset_table,
        _df_cache_asset_table_lock,
        ("asset_recently_history", theme, dt.date.today()),
        lambda: server_tools.graph_generator.generate_asset_recently_history_chart(
            df_records, theme=theme, include_plotlyjs=False
        ),
    )
    log.info("end 'get_asset_recently_history_chart' method")
    return HTMLResponse(content=graph_html)


@app.get("/api/asset_heatmap_chart", response_class=HTMLResponse)
def get_asset_heatmap_chart(request: Request) -> HTMLResponse:
    log.info("start 'get_asset_heatmap_chart' method")
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    theme = request.cookies.get("theme", "light")
    df_summary, df_items, df_records, df_stock = get_cached_asset_table(
        asset_manager
    )
    graph_html = get_cached_graph(
        _df_cache_asset_table,
        _df_cache_asset_table_lock,
        ("asset_heatmap", theme),
        lambda: server_tools.graph_generator.generate_asset_heatmap_chart(
            df_stock,
            total_value=int(df_items["valuation"].sum()),
            total_change_pct=df_summary["change_pct"].iloc[0],
            theme=theme,
            include_plotlyjs=False,
        ),
    )
    log.info("end 'get_asset_heatmap_chart' method")
    return HTMLResponse(content=graph_html)


@app.get("/api/asset_monthly_history_chart", response_class=HTMLResponse)
def get_asset_monthly_history_chart(
    request: Request,
    annual_yield: float = 0.0,
    monthly_investment: float = 0.0,
    duration_years: float = 0,
) -> HTMLResponse:
    log.info("start 'get_asset_monthly_history_chart' method")
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    theme = request.cookies.get("theme", "light")
    df_summary, df_items, df_monthly, df_stock = get_cached_asset_table(
        asset_manager
    )
    df_records = get_cached_asset_history_records(asset_manager)
    if df_records.empty:
        df_records = df_monthly
    invest_amount = float(df_records["invest_amount"].iloc[-1])
    valuation = float(df_items["valuation"].sum())
    profit = valuation - invest_amount
    roi = float(pd.Series([profit]).div(invest_amount).iloc[0] * 100)
    _df_add = pd.DataFrame(
        {
            "date": [dt.date.today()],
            "invest_amount": [invest_amount],
            "valuation": [valuation],
            "profit": [profit],
            "roi": [roi],
        }
    )
    df_records = pd.concat([df_records, _df_add])
    df_records.index = pd.Index(range(len(df_records)))
    graph_html = get_cached_graph(
        _df_cache_asset_table,
        _df_cache_asset_table_lock,
        (
            "asset_monthly_history",
            theme,
            dt.date.today(),
            annual_yield,
            monthly_investment,
            duration_years,
        ),
        lambda: server_tools.graph_generator.generate_asset_monthly_history_chart(
            df_records,
            theme=theme,
            include_plotlyjs=False,
            simulation_annual_yield=annual_yield,
            simulation_monthly_investment=monthly_investment,
            simulation_years=duration_years,
        ),
    )
    log.info("end 'get_asset_monthly_history_chart' method")
    return HTMLResponse(content=graph_html)


@app.get("/api/asset_profit_history_chart", response_class=HTMLResponse)
def get_asset_profit_history_chart(request: Request) -> HTMLResponse:
    log.info("start 'get_asset_profit_history_chart' method")
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    theme = request.cookies.get("theme", "light")
    df_summary, df_items, df_monthly, df_stock = get_cached_asset_table(
        asset_manager
    )
    df_records = get_cached_asset_history_records(asset_manager)
    if df_records.empty:
        df_records = df_monthly
    invest_amount = float(df_records["invest_amount"].iloc[-1])
    valuation = float(df_items["valuation"].sum())
    _df_add = pd.DataFrame(
        {
            "date": [dt.date.today()],
            "invest_amount": [invest_amount],
            "valuation": [valuation],
            "profit": [valuation - invest_amount],
        }
    )
    df_records = pd.concat([df_records, _df_add])
    df_records.index = pd.Index(range(len(df_records)))
    graph_html = get_cached_graph(
        _df_cache_asset_table,
        _df_cache_asset_table_lock,
        ("asset_profit_history", theme, dt.date.today()),
        lambda: server_tools.graph_generator.generate_asset_profit_history_chart(
            df_records, theme=theme, include_plotlyjs=False
        ),
    )
    log.info("end 'get_asset_profit_history_chart' method")
    return HTMLResponse(content=graph_html)


@app.get("/api/asset_drawdown_history_chart", response_class=HTMLResponse)
def get_asset_drawdown_history_chart(request: Request) -> HTMLResponse:
    log.info("start 'get_asset_drawdown_history_chart' method")
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    theme = request.cookies.get("theme", "light")
    df_summary, df_items, df_monthly, df_stock = get_cached_asset_table(
        asset_manager
    )
    df_records = get_cached_asset_history_records(asset_manager)
    if df_records.empty:
        df_records = df_monthly
    if df_records.empty:
        log.info("No asset history data for drawdown graph.")
        return HTMLResponse(content="")
    invest_amount = float(df_records["invest_amount"].iloc[-1])
    valuation = float(df_items["valuation"].sum())
    _df_add = pd.DataFrame(
        {
            "date": [dt.date.today()],
            "invest_amount": [invest_amount],
            "valuation": [valuation],
            "profit": [valuation - invest_amount],
        }
    )
    df_records = pd.concat([df_records, _df_add], ignore_index=True)
    graph_html = get_cached_graph(
        _df_cache_asset_table,
        _df_cache_asset_table_lock,
        ("asset_drawdown_history", theme, dt.date.today()),
        lambda: server_tools.graph_generator.generate_asset_drawdown_history_chart(
            df_records, theme=theme, include_plotlyjs=False
        ),
    )
    log.info("end 'get_asset_drawdown_history_chart' method")
    return HTMLResponse(content=graph_html)


@app.post("/register")
def register(
    request: Request,
    expense_type: str = Form(...),
    expense_amount: str = Form(...),
    expense_memo: str = Form(...),
    expense_date: str = Form(...),
) -> RedirectResponse:
    """
    レコード登録を実行するエンドポイント
    """
    log.info("start 'register' method")
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    status = True
    msg = ""
    info = ""
    try:
        icons: list[str] = [
            server_tools.icons.get("favorite", ""),
            server_tools.icons.get("frequent", ""),
            server_tools.icons.get("recent", ""),
        ]
        if any([emoji in expense_type for emoji in icons]):
            data = re.sub(f"({'|'.join(icons)}) ", "", expense_type).split("/")
            if len(data) == 3:
                expense_type = data[0]
                expense_memo = data[1]
                expense_amount = data[2]
            elif len(data) == 2:
                expense_type = data[0]
                expense_memo = ""
                expense_amount = data[1]
        expense_amount_num = int(re.sub(r"[^\d]", "", expense_amount))
        log.debug(f"Expense Type: {expense_type}")
        log.debug(f"Expense Amount: {expense_amount_num}")
        log.debug(f"Expense Memo: {expense_memo}")
        log.debug(f"Expense Date: {expense_date}")
        if expense_type and expense_amount and expense_date:
            try:
                server_tools.termux_api.toast("登録中..")
            except Exception:
                log.info("Toast notification failed.")
            try:
                server_tools.expense_handler.store_expense(
                    expense_type, expense_memo, expense_amount_num, expense_date
                )
            finally:
                _clear_record_cache()
            msg = "✅ 家計簿に登録しました。"
            info = (
                f"[{expense_date}] "
                f"{expense_type}: "
                f"¥{expense_amount_num:,}"
                f"{' -  '+expense_memo if expense_memo else ''}"
            )
            try:
                server_tools.notification.notify(
                    msg,
                    info,
                )
            except Exception:
                log.info("Notification failed.")
        else:
            status = False
            msg = "🚫 家計簿の登録処理に失敗ました。"
    except Exception:
        log.exception("Error occurred")
        status = False
        msg = "🚫 家計簿の登録処理に失敗ました。"
    finally:
        log.info("end 'register' method")
    return RedirectResponse(
        url=f"/?status={status}&msg={msg}&info={info}", status_code=303
    )


def _get_duplicate_ocr_result(
    latest_ocr_data: dict[str, Any],
    recent_screenshot: str,
    server_tools: ServerTools,
) -> tuple[str, str] | None:
    if not latest_ocr_data or (
        latest_ocr_data.get("screenshot_name") != recent_screenshot
    ):
        return None

    log.info("OCR data already exists, skipping registration.")
    expense_date = latest_ocr_data.get("expense_date")
    expense_type = latest_ocr_data.get("expense_type")
    expense_amount_value = latest_ocr_data.get("expense_amount")
    if not isinstance(expense_amount_value, (str, int, float)):
        return None
    expense_amount = int(expense_amount_value)
    expense_memo = latest_ocr_data.get("expense_memo", "")
    msg = "🚫 OCRデータは登録済のためスキップされました。"
    info = (
        f"[{expense_date}] "
        f"{expense_type}: "
        f"¥{expense_amount:,}"
        f"{' -  '+expense_memo if expense_memo else ''}"
    )
    try:
        server_tools.notification.notify(msg, info)
    except Exception:
        log.info("Notification failed.")
    return msg, info


def _register_ocr_result(
    ocr_data: dict[str, Any], server_tools: ServerTools
) -> tuple[str, str]:
    expense_type = ocr_data.get("expense_type")
    expense_amount_value = ocr_data.get("expense_amount")
    if not isinstance(expense_amount_value, (str, int, float)):
        raise ValueError("OCR expense amount must be numeric.")
    expense_amount = int(expense_amount_value)
    expense_memo = ocr_data.get("expense_memo", "")
    expense_date = ocr_data.get("expense_date", "")
    try:
        server_tools.termux_api.toast("登録中..")
    except Exception:
        log.info("Toast notification failed.")
    try:
        server_tools.expense_handler.store_expense(
            expense_type,
            expense_memo,
            expense_amount,
            expense_date,
        )
    finally:
        _clear_record_cache()
    try:
        with open(server_tools.cache_path / "ocr_data.json", "w") as cache_file:
            json.dump(ocr_data, cache_file, ensure_ascii=False, indent=2)
    except OSError:
        log.exception("Failed to save OCR duplicate-prevention data.")
    msg = "✅ 家計簿に登録しました。"
    info = (
        f"[{expense_date}] "
        f"{expense_type}: "
        f"¥{expense_amount:,}"
        f"{' -  '+expense_memo if expense_memo else ''}"
    )
    try:
        server_tools.notification.notify(msg, info)
    except Exception:
        log.info("Notification failed.")
    return msg, info


@app.post("/ocr")
def ocr_process(
    request: Request,
) -> RedirectResponse:
    """
    OCRを実行するエンドポイント
    """
    log.info("start 'ocr' method")
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    status = True
    msg = ""
    info = ""
    ocr = Ocr()
    try:
        recent_screenshot = os.path.basename(get_latest_screenshot())
        latest_ocr_data = server_tools.expense_handler.get_ocr_expense()
        duplicate_result = _get_duplicate_ocr_result(
            latest_ocr_data, recent_screenshot, server_tools
        )
        if duplicate_result is not None:
            status = False
            msg, info = duplicate_result
        else:
            try:
                ocr_data = ocr.main()
            except Exception:
                log.exception("Error occurred")
                status = False
                msg = "🚫 画像の読み取り処理に失敗ました。"
                ocr_data = {}
            if ocr_data:
                msg, info = _register_ocr_result(ocr_data, server_tools)
    except Exception:
        log.exception("Error occurred")
        status = False
        msg = "🚫 家計簿の登録処理に失敗ました。"
    finally:
        log.info("end 'ocr' method")
    return RedirectResponse(
        url=f"/?status={status}&msg={msg}&info={info}", status_code=303
    )


@app.post("/ocr/complete")
def ocr_complete() -> RedirectResponse:
    """手動登録済みのOCR画像を登録済みとして扱う。"""
    log.info("start 'ocr_complete' method")
    status = True
    msg = ""
    try:
        screenshot_name = os.path.basename(get_latest_screenshot())
        if not screenshot_name:
            status = False
            msg = "🚫 OCR対象画像が見つかりません。"
        else:
            server_tools = ServerTools(app, gspread_handler)
            with open(
                server_tools.cache_path / "ocr_data.json", "w"
            ) as cache_file:
                json.dump(
                    {"screenshot_name": screenshot_name},
                    cache_file,
                    ensure_ascii=False,
                    indent=2,
                )
            msg = "✅ OCR画像を登録済みにしました。"
    except Exception:
        log.exception("Error occurred")
        status = False
        msg = "🚫 OCR画像を登録済みにできませんでした。"
    finally:
        log.info("end 'ocr_complete' method")
    return RedirectResponse(
        url=f"/?status={status}&msg={msg}&info=", status_code=303
    )


@app.post("/delete")
def delete_process(
    request: Request,
    expense_date: str = Form(...),
    expense_type: str = Form(...),
    expense_amount: str | int = Form(...),
    expense_memo: str = Form(...),
) -> RedirectResponse:
    """
    登録レコードを削除するエンドポイント
    """
    log.info("start 'delete' method")
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    status = True
    msg = ""
    info = ""
    try:
        try:
            server_tools.termux_api.toast("削除中..")
        except Exception:
            log.info("Toast notification failed.")
        if not expense_date or not expense_type or not expense_amount:
            status = False
        # parse date
        expense_date = re.sub(r"\(.+\)", "", expense_date)
        # parse amount
        expense_amount = int(re.sub(r"[^\d]", "", str(expense_amount)))

        if status:
            try:
                if not server_tools.expense_handler.delete_expense(
                    expense_date, expense_type, expense_amount, expense_memo
                ):
                    status = False
            finally:
                _clear_record_cache()
        if status:
            msg = "✅ 家計簿から削除しました。"
        else:
            msg = "🚫 家計簿の削除処理に失敗しました。"
        info = (
            f"[{expense_date}] "
            f"{expense_type}: "
            f"¥{expense_amount:,}"
            f"{' -  '+expense_memo if expense_memo else ''}"
        )
        try:
            server_tools.notification.notify(msg, info)
        except Exception:
            log.info("Notification failed.")
    except Exception:
        log.exception("Error occurred")
        status = False
        msg = "🚫 家計簿の削除処理に失敗しました。"
    finally:
        log.info("end 'delete' method")
    return RedirectResponse(
        url=f"/?status={status}&msg={msg}&info={info}", status_code=303
    )


@app.post("/edit")
def edit_process(
    request: Request,
    target_date: str = Form(...),
    target_type: str = Form(...),
    target_amount: str | int = Form(...),
    target_memo: str = Form(...),
    new_expense_date: str = Form(...),
    new_expense_type: str = Form(...),
    new_expense_amount: str | int = Form(...),
    new_expense_memo: str = Form(...),
) -> RedirectResponse:
    """
    登録レコードを修正するエンドポイント
    """
    log.info("start 'edit' method")
    server_tools: ServerTools = ServerTools(app, gspread_handler)
    status = True
    msg = ""
    info = ""
    try:
        # parse date
        target_date = re.sub(r"\(.+\)", "", target_date)
        new_expense_date = re.sub(r"\(.+\)", "", new_expense_date)
        # parse amount
        target_amount = int(re.sub(r"[^\d]", "", str(target_amount)))
        new_expense_amount = int(re.sub(r"[^\d]", "", str(new_expense_amount)))

        log.debug(f"target_date: {target_date}")
        log.debug(f"target_type: {target_type}")
        log.debug(f"target_amount: {target_amount}")
        log.debug(f"target_memo: {target_memo}")
        log.debug(f"new_expense_date: {new_expense_date}")
        log.debug(f"new_expense_type: {new_expense_type}")
        log.debug(f"new_expense_amount: {new_expense_amount}")
        log.debug(f"new_expense_memo: {new_expense_memo}")
        if (
            target_date != new_expense_date
            or target_type != new_expense_type
            or target_amount != new_expense_amount
            or target_memo != new_expense_memo
        ):
            try:
                server_tools.termux_api.toast("修正中..")
            except Exception:
                log.info("Toast notification failed.")
            target_expense = dict(
                expense_date=target_date,
                expense_type=target_type,
                expense_amount=target_amount,
                expense_memo=target_memo,
            )
            new_expense = dict(
                expense_date=new_expense_date,
                expense_type=new_expense_type,
                expense_amount=new_expense_amount,
                expense_memo=new_expense_memo,
            )
            try:
                if not server_tools.expense_handler.edit_expense(
                    target_expense=target_expense,
                    new_expense=new_expense,
                ):
                    status = False
            finally:
                _clear_record_cache()
            if status:
                msg = "✅ 家計簿を修正しました。"
            else:
                msg = "🚫 家計簿の修正処理に失敗しました。"
            info = (
                f"[{target_date}] "
                f"{target_type}: "
                f"¥{target_amount:,}"
                f"{' -  '+target_memo if target_memo else ''}"
                " ▶ "
                f"[{new_expense_date}] "
                f"{new_expense_type}: "
                f"¥{new_expense_amount:,}"
                f"{' -  '+new_expense_memo if new_expense_memo else ''}"
            )
            try:
                server_tools.notification.notify(msg, info)
            except Exception:
                log.info("Notification failed.")
        else:
            log.debug("Nothing to do.")
            try:
                server_tools.termux_api.toast("修正点なし")
            except Exception:
                log.info("Toast notification failed.")
            status = False
    except Exception:
        log.exception("Error occurred")
        status = False
    finally:
        log.info("end 'edit' method")
    return RedirectResponse(
        url=f"/?status={status}&msg={msg}&info={info}", status_code=303
    )
