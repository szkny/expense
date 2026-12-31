import re
import math
import logging
import numpy as np
import pandas as pd
import datetime as dt
from typing import Any, cast

import plotly.io as pio
from plotly import express as px
from plotly import graph_objects as go

from ..core.base import Base
from .fitting import FittingModel

log: logging.Logger = logging.getLogger("expense")


class GraphGenerator(Base):
    _FORECAST_HALF_LIFE_DAYS = 90
    _AVERAGE_DAYS_PER_MONTH = 365.0 / 12.0
    _MONTHLY_AVERAGE_OPTION = "average"
    _MAX_MONTHLY_AVERAGE_MONTHS = 12

    def __init__(
        self,
        expense_types: list[str],
        fixed_types: list[str],
        variable_types: list[str],
        income_types: list[str],
        exclude_types: list[str],
        graph_config: dict[str, dict[str, str]],
        irregular_income_types: list[str] | None = None,
        investment_income_types: list[str] | None = None,
        capital_gain_types: list[str] | None = None,
    ):
        super().__init__()
        self.expense_types = expense_types
        self.fixed_types = fixed_types
        self.variable_types = variable_types
        self.exclude_types = exclude_types
        self.income_types = income_types
        self.irregular_income_types = irregular_income_types or []
        self.investment_income_types = investment_income_types or []
        self.capital_gain_types = capital_gain_types or []
        self.all_income_types = (
            self.income_types
            + self.irregular_income_types
            + self.investment_income_types
            + self.capital_gain_types
        )
        self.forecast_income_types = (
            self.income_types + self.investment_income_types
        )
        self.graph_color = graph_config.get("color", {})
        self.asset_management_config = self.config.get("asset_management", {})
        self.fitting_duration_multiplier = self.asset_management_config.get(
            "fitting_duration_multiplier", 1.0
        )
        # NOTE: サーバー起動の初回アクセス時に、plotlyのテンプレート関連の処理でエラーが発生することがあるため
        #       デフォルトのテンプレートを明示的に指定しておく
        pio.templates.default = "plotly_white"

    def get_plotlyjs(self) -> str:
        log.info("start 'get_plotlyjs' method")
        dummy_fig: dict = dict(data=[], layout={})
        html: str = pio.to_html(
            dummy_fig, include_plotlyjs=True, full_html=False
        )
        scripts = re.findall(
            r'(<script type="text/javascript">.*?</script>)', html, re.DOTALL
        )
        script_html: str = scripts[0] + scripts[1] if len(scripts) >= 2 else ""
        log.info("end 'get_plotlyjs' method")
        return script_html

    @staticmethod
    def _calculate_monthly_returns(df: pd.DataFrame) -> pd.Series:
        """月初の積立額を除いた月次リターンを計算する。"""
        df_returns = df.copy()
        df_returns["date"] = pd.to_datetime(df_returns["date"])
        df_returns = df_returns.sort_values("date")
        valuation = pd.to_numeric(df_returns["valuation"], errors="coerce")
        invested = pd.to_numeric(df_returns["invest_amount"], errors="coerce")
        contribution = invested.diff()
        monthly_returns = valuation / (valuation.shift(1) + contribution) - 1
        return monthly_returns.replace([np.inf, -np.inf], np.nan).dropna()

    @classmethod
    def _calculate_weighted_daily_rates(
        cls, df: pd.DataFrame, end_date: pd.Timestamp
    ) -> tuple[float, float]:
        """全履歴から直近ほど重くした収入・支出の日平均を計算する。"""
        history = df.loc[df["date"] <= end_date]
        if history.empty:
            return 0.0, 0.0
        daily = (
            history.groupby("date")[["income", "expense"]]
            .sum()
            .reindex(
                pd.date_range(history["date"].min(), end_date), fill_value=0
            )
        )
        daily_dates = pd.DatetimeIndex(daily.index)
        age_days = (daily_dates - end_date).days.to_numpy() * -1
        weights = np.exp(-np.log(2) * age_days / cls._FORECAST_HALF_LIFE_DAYS)
        return (
            float(np.average(daily["income"], weights=weights)),
            float(np.average(daily["expense"], weights=weights)),
        )

    @classmethod
    def _calculate_weighted_monthly_totals(
        cls, df: pd.DataFrame, end_date: pd.Timestamp
    ) -> tuple[float, float]:
        """直近ほど重くした、完了済み月の収入・支出月額を計算する。"""
        history = df.loc[df["date"] <= end_date]
        if history.empty:
            return 0.0, 0.0
        monthly = history.groupby(history["date"].dt.to_period("M"))[
            ["income", "expense"]
        ].sum()
        current_month = end_date.to_period("M")
        completed = monthly.loc[monthly.index < current_month]
        if completed.empty:
            completed = monthly
        month_starts = pd.PeriodIndex(completed.index).to_timestamp()
        age_days = (month_starts - end_date).days.to_numpy() * -1
        weights = np.exp(-np.log(2) * age_days / cls._FORECAST_HALF_LIFE_DAYS)
        return (
            float(np.average(completed["income"], weights=weights)),
            float(np.average(completed["expense"], weights=weights)),
        )

    @classmethod
    def _calculate_monthly_forecast_totals(
        cls,
        df: pd.DataFrame,
        start_date: pd.Timestamp,
        end_date: pd.Timestamp,
    ) -> tuple[float, float]:
        """指定期間に見込む収入・支出を月額予測から計算する。"""
        if start_date > end_date:
            return 0.0, 0.0
        actual_end = start_date - pd.Timedelta(days=1)
        monthly_income, monthly_expense = (
            cls._calculate_weighted_monthly_totals(df, actual_end)
        )
        actual_month = actual_end.to_period("M")
        actual_month_totals = df.loc[
            (df["date"] <= actual_end)
            & (df["date"].dt.to_period("M") == actual_month),
            ["income", "expense"],
        ].sum()
        monthly_totals = {
            "income": monthly_income,
            "expense": monthly_expense,
        }
        forecast_dates = pd.date_range(start_date, end_date)
        forecast_totals = {"income": 0.0, "expense": 0.0}
        for month in forecast_dates.to_period("M").unique():
            target_total = dict(monthly_totals)
            if month == actual_month:
                for column in target_total:
                    target_total[column] -= actual_month_totals[column]
            for column in target_total:
                target_total[column] = max(target_total[column], 0.0)
            for column in forecast_totals:
                forecast_totals[column] += target_total[column]
        return forecast_totals["income"], forecast_totals["expense"]

    @staticmethod
    def _format_savings_rate(cash_flow: float, income: float) -> str:
        """キャッシュフローの収入に対する割合を表示用に整形する。"""
        if income == 0:
            return "-"
        return f"{cash_flow / income * 100:.1f}%"

    @staticmethod
    def _create_income_hover_summary(df_income: pd.DataFrame) -> pd.Series:
        """月ごとの収入費目とメモをホバー表示用にまとめる。"""
        income_details = (
            df_income.groupby(["month", "expense_type"], as_index=False)
            .agg(
                income_amount=("expense_amount", "sum"),
                expense_memo=("expense_memo", "first"),
            )
            .sort_values(["month", "income_amount"], ascending=[True, False])
        )
        income_details["summary"] = income_details.apply(
            lambda row: (
                f"■ {row['expense_type']}: ¥{row['income_amount']:,.0f}"
                f"{row['expense_memo']}"
            ),
            axis=1,
        )
        return income_details.groupby("month")["summary"].apply(
            lambda summaries: "<br>-----<br>" + "<br>".join(summaries)
        )

    def generate_monthly_df(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        月別のDataFrameを生成
        """
        log.info("start 'generate_monthly_df' method")
        if df.empty:
            return pd.DataFrame(
                columns=[
                    "month",
                    "expense_type",
                    "expense_amount",
                    "expense_memo",
                ]
            )
        df_new = df.copy()
        df_new.loc[:, "date"] = pd.to_datetime(df_new.loc[:, "date"])
        df_new.loc[:, "month"] = pd.to_datetime(
            df_new.loc[:, "date"]
        ).dt.strftime("%Y-%m")
        df_ref = df_new.copy()
        df_new = (
            df_new.groupby(["month", "expense_type"])["expense_amount"]
            .sum()
            .reset_index()
        )
        # extract memos for hover text of monthly chart
        df_new = self._add_expense_memo_summary(df_new, df_ref, "month")
        log.info("end 'generate_monthly_df' method")
        return df_new

    def _add_expense_memo_summary(
        self,
        df: pd.DataFrame,
        df_ref: pd.DataFrame,
        date_or_month: str,
        len_memo_text: int = 50,
    ) -> pd.DataFrame:
        # Make sure the grouping key column exists in the reference dataframe
        df_ref_copy = df_ref.copy()
        if date_or_month == "month" and "month" not in df_ref_copy.columns:
            df_ref_copy["month"] = pd.to_datetime(
                df_ref_copy["date"]
            ).dt.strftime("%Y-%m")

        # Filter out rows with no memo, as they don't contribute to the summary
        df_ref_copy = df_ref_copy[
            df_ref_copy["expense_memo"].str.len() > 0
        ].copy()
        if df_ref_copy.empty:
            df["expense_memo"] = "<br>"
            return df

        # Pre-calculate counts and sums for each memo within the main grouping keys
        memo_stats = (
            df_ref_copy.groupby([date_or_month, "expense_type", "expense_memo"])
            .agg(
                total_amount=("expense_amount", "sum"),
                count=("expense_memo", "size"),
            )
            .reset_index()
        )

        # Sort by amount to prioritize important memos when building the summary string
        memo_stats.sort_values("total_amount", ascending=False, inplace=True)

        # Create the display memo string (e.g., "Lunch ×3")
        memo_stats["display_memo"] = memo_stats.apply(
            lambda r: (
                f"{r['expense_memo']} ×{r['count']}"
                if r["count"] > 1
                else r["expense_memo"]
            ),
            axis=1,
        )

        # Use groupby().apply() to build the truncated summary string for each group.
        # This is significantly faster than iterating over the main dataframe.
        def create_summary_string(group: pd.DataFrame) -> str:
            memos: list[str] = []
            char_count = 0
            for memo in group["display_memo"]:
                # Length check includes the separator ",<br>"
                if memos and char_count + len(memo) + 5 > len_memo_text:
                    memos.append("⋯")
                    break
                memos.append(memo)
                char_count += len(memo)
            result = ",<br>".join(memos)
            result = "<br>" + result if len(memos) else ""
            return result

        summaries = (
            memo_stats.groupby([date_or_month, "expense_type"])
            .apply(create_summary_string, include_groups=False)
            .rename("expense_memo")
            .reset_index()
        )

        # Merge the generated summaries back into the original aggregated dataframe
        if "expense_memo" in df.columns:
            df.drop(columns=["expense_memo"], inplace=True)
        df = df.merge(summaries, on=[date_or_month, "expense_type"], how="left")

        # Set default value for groups that had no memos
        df.fillna({"expense_memo": "<br>"}, inplace=True)

        return df

    def _get_month_boundaries(self, t: dt.datetime) -> tuple[str, str]:
        month_start = dt.date(t.year, t.month, 1).isoformat()
        month_end = (
            dt.date(
                t.year if t.month < 12 else t.year + 1,
                t.month + 1 if t.month < 12 else 1,
                1,
            )
            - dt.timedelta(days=1)
        ).isoformat()
        return month_start, month_end

    def _prepare_graph_dataframe(
        self, df: pd.DataFrame, month_start: str, month_end: str
    ) -> pd.DataFrame:
        df_graph = df.copy()
        df_graph["date"] = pd.to_datetime(df_graph["date"])
        df_graph = df_graph.query(
            f"date >= @pd.Timestamp('{month_start}') and date <= @pd.Timestamp('{month_end}')"
        )
        df_graph = df_graph.sort_values("date")
        df_graph["cumsum"] = df_graph["expense_amount"].cumsum()
        return df_graph

    def _prepare_bar_dataframe(self, df_graph: pd.DataFrame) -> pd.DataFrame:
        df_graph = df_graph.sort_values(
            ["date", "expense_type", "expense_amount"]
        )
        df_bar = (
            df_graph.groupby(["date", "expense_type"])["expense_amount"]
            .sum()
            .reset_index()
        )
        df_bar.index = pd.Index(range(len(df_bar)))
        # extract memos for hover text of bar chart
        df_bar = self._add_expense_memo_summary(df_bar, df_graph, "date")
        # add offset to `date` column
        df_bar["date"] = pd.to_datetime(df_bar["date"]) + pd.Timedelta(hours=12)
        return df_bar

    def _add_month_start_point(
        self, df_graph: pd.DataFrame, month_start: str
    ) -> pd.DataFrame:
        if pd.to_datetime(month_start) < df_graph["date"].iloc[0]:
            df_graph = pd.concat(
                [
                    pd.DataFrame(
                        {
                            "date": [pd.to_datetime(month_start)],
                            "cumsum": [0],
                        }
                    ),
                    df_graph,
                ],
                ignore_index=True,
            )
        return df_graph

    def _handle_predictions(
        self,
        df_graph: pd.DataFrame,
        t: dt.datetime,
        month_start: str,
        month_end: str,
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        latest_date = df_graph.iloc[-1]["date"]
        latest_date = t if t > latest_date else latest_date
        if latest_date < pd.to_datetime(month_end):
            df_graph = pd.concat(
                [
                    df_graph,
                    pd.DataFrame(
                        {
                            "date": [pd.to_datetime(month_end)],
                            "cumsum": [df_graph["cumsum"].iloc[-1]],
                        }
                    ),
                ],
                ignore_index=True,
            )
            total_monthly_expense = df_graph["expense_amount"].sum()
            days_passed = (
                pd.to_datetime(latest_date.date()) - pd.to_datetime(month_start)
            ).days + 1
            df_predict = pd.DataFrame(
                {
                    "date": [
                        pd.to_datetime(month_start),
                        pd.to_datetime(month_end),
                    ],
                    "predict": [
                        0,
                        df_graph["cumsum"].iloc[-1]
                        + (
                            pd.to_datetime(month_end)
                            - pd.to_datetime(latest_date.date())
                        ).days
                        * total_monthly_expense
                        / days_passed,
                    ],
                }
            )
        else:
            df_predict = pd.DataFrame(columns=["date", "predict"])
        return df_graph, df_predict

    def _create_bar_figure(
        self,
        df_bar: pd.DataFrame,
        month_start: str,
        month_end: str,
        min_yrange: int,
        df_graph: pd.DataFrame,
        df_predict: pd.DataFrame,
        theme: str,
    ) -> go.Figure:
        month_str = pd.Timestamp(month_start).strftime("%Y年%-m月")
        return px.bar(
            df_bar,
            x="date",
            y="expense_amount",
            color="expense_type",
            title=f"支出内訳 日別（{month_str}）",
            hover_data=["expense_memo"],
            category_orders={"expense_type": self.expense_types},
            color_discrete_map=self.graph_color,
            opacity=0.8,
            barmode="stack",
            range_x=[
                pd.Timestamp(month_start) - pd.Timedelta(days=2),
                pd.Timestamp(month_end) + pd.Timedelta(days=2),
            ],
            range_y=[
                0,
                max(
                    min_yrange,
                    df_graph["cumsum"].max() * 1.2,
                    df_predict["predict"].max() * 1.2,
                ),
            ],
            # NOTE: テンプレートを明示的に指定しないと、稀に無限ループ→Invalid valueエラーが発生することがある
            template="plotly_dark" if theme == "dark" else "plotly_white",
        )

    def _create_line_figure(
        self, df_graph: pd.DataFrame, theme: str
    ) -> go.Figure:
        return px.line(
            df_graph,
            x="date",
            y="cumsum",
            line_shape="hv",
            color_discrete_sequence=[
                "#3b82f6" if theme == "dark" else "#2277bb"
            ],
        )

    def _create_prediction_figure(
        self, df_predict: pd.DataFrame, theme: str
    ) -> go.Figure:
        return px.line(
            df_predict,
            x="date",
            y="predict",
            color_discrete_sequence=[
                "#dd4433" if theme == "dark" else "#ff5544"
            ],
        )

    def _add_bar_chart_labels(
        self,
        fig: go.Figure,
        df_bar: pd.DataFrame,
        key: str,
        theme: str,
        fontsize: int = 10,
        label_nlags: int = 3,
        label_threshold: int = 1000,
        label_offset: int = 2000,
        offsetgroup: str | None = None,
    ) -> None:
        totals = df_bar.groupby(key, as_index=False)["expense_amount"].sum()
        label = totals["expense_amount"].map(
            lambda x: f"¥{x:,}" if x >= label_threshold else ""
        )
        y = totals["expense_amount"].to_list()
        for _ in range(label_nlags):
            for i, v in enumerate(y):
                if label.iloc[i] and any(
                    [
                        abs(y[i] - y[i - j - 1]) < label_threshold
                        and label.iloc[i - j - 1]
                        for j in range(min(i, label_nlags))
                    ]
                ):
                    y[i] = y[i] + label_offset
        label_trace_kwargs = dict(
            x=totals[key],
            y=y,
            text=label,
            textfont=dict(
                size=fontsize,
                weight="bold",
                color="#ffffff" if theme == "dark" else "#4b5563",
            ),
            name="値ラベル",
            showlegend=True,
            hoverinfo="skip",
        )
        if offsetgroup is None:
            fig.add_trace(
                go.Scatter(
                    mode="text",
                    textposition="top center",
                    **label_trace_kwargs,
                )
            )
        else:
            # 透明な棒を同じ offsetgroup に置き、ラベルも支出バーに揃える。
            fig.add_trace(
                go.Bar(
                    marker=dict(
                        color="rgba(0, 0, 0, 0)",
                        line=dict(color="rgba(0, 0, 0, 0)"),
                    ),
                    offsetgroup=offsetgroup,
                    cliponaxis=False,
                    textposition="outside",
                    constraintext="none",
                    **{
                        **label_trace_kwargs,
                        "y": [0] * len(y),
                        "base": y,
                    },
                )
            )

    def _update_traces(
        self, fig_bar: go.Figure, fig_line: go.Figure, fig_predict: go.Figure
    ) -> None:
        fig_bar.update_traces(
            hovertemplate="%{x|%-m月%-d日} ¥%{y:,.0f}%{customdata[0]}",
            textfont=dict(size=14),
        )
        fig_line.update_traces(
            line=dict(dash="solid", width=1.5),
            hovertemplate="¥%{y:,.0f}",
            name="累積合計",
            showlegend=True,
        )
        fig_predict.update_traces(
            line=dict(dash="dot", width=1.5),
            hovertemplate="¥%{y:,.0f}",
            name="予測",
            showlegend=True,
        )

    def _get_yaxis_range(
        self,
        fig: go.Figure,
        ymax_override: float | None,
        axis_name: str = "yaxis",
    ) -> tuple[float, float] | None:
        """Get y-axis range from override or figure layout."""
        axis = getattr(fig.layout, axis_name)
        if ymax_override is not None:
            ymax = ymax_override
            ymin = 0.0
            if axis and axis.range and axis.range[0] is not None:
                ymin = axis.range[0]
            return ymin, ymax
        elif axis and axis.range and axis.range[1] is not None:
            yrange: tuple[float, float] = axis.range
            return yrange
        return None

    def _calculate_tick_step(
        self, ymin: float, ymax: float, num_ticks: int = 5
    ) -> int:
        """Calculate a 'nice' tick step for the y-axis."""
        if ymax <= ymin:
            return 0
        tick_step = (ymax - ymin) / num_ticks
        if tick_step <= 0:
            return 0
        power: int = 10 ** math.floor(math.log10(tick_step))
        if tick_step / power < 1.5:
            return power
        elif tick_step / power < 3:
            return 2 * power
        elif tick_step / power < 7:
            return 5 * power
        else:
            return 10 * power

    def _format_tick_label(self, value: float, unit: float, suffix: str) -> str:
        """Formats a single tick label with the appropriate unit and prefix."""
        if abs(value) < 1:
            return "¥0"

        opr = "" if value >= 0 else "-"
        val_in_unit = abs(value / unit)
        if val_in_unit == int(val_in_unit):
            return f"{opr}¥{int(val_in_unit):,}{suffix}"
        else:
            return f"{opr}¥{val_in_unit:,.1f}{suffix}"

    def _format_yaxis_ticks(
        self,
        fig: go.Figure,
        ymax_override: float | None = None,
        axis_name: str = "yaxis",
    ) -> dict[str, Any]:
        """
        Format y-axis ticks to use '万' or '億' units.
        """
        try:
            range_val = self._get_yaxis_range(fig, ymax_override, axis_name)
            if not range_val:
                return {}
            ymin, ymax = range_val

            max_abs_value = max(abs(ymin), abs(ymax))
            if max_abs_value < 10000:
                return {}

            unit, suffix = (
                (100_000_000, "億")
                if max_abs_value >= 100_000_000
                else (10_000, "万")
            )

            tick_step = self._calculate_tick_step(ymin, ymax)
            if tick_step <= 0:
                return {}

            import math

            start = math.floor(ymin / tick_step) * tick_step

            tickvals = []
            val = start
            while val <= ymax + tick_step * 0.01:
                tickvals.append(val)
                val += tick_step

            if not tickvals:
                return {}

            ticktext = [
                self._format_tick_label(
                    v,
                    10_000 if abs(v) < 100_000_000 else unit,
                    "万" if abs(v) < 100_000_000 else suffix,
                )
                for v in tickvals
            ]

            return {
                "tickvals": tickvals,
                "ticktext": ticktext,
                "tickprefix": None,
                "tickformat": None,
            }

        except Exception as e:
            log.warning(f"Failed to apply custom y-axis formatting: {e}")
            return {}

    def _update_layout(
        self,
        fig: go.Figure,
        theme: str,
        ymax_for_format: float | None = None,
        yaxis_type: str = "linear",
        uniformtext: dict = dict(minsize=10, mode="hide"),
    ) -> None:
        yaxis_settings = {
            "autorange": True,
            "fixedrange": False,
            "tickprefix": "¥",
            "tickformat": ",",
            "type": yaxis_type,
        }
        yaxis_settings.update(**self._format_yaxis_ticks(fig, ymax_for_format))
        fig.update_layout(
            height=500,
            xaxis_title="",
            yaxis_title="",
            title_y=0.98,
            legend_title="",
            xaxis=dict(fixedrange=True),
            yaxis=yaxis_settings,
            dragmode=False,
            legend=dict(orientation="h"),
            margin=dict(l=10, r=10, t=50, b=0),
            paper_bgcolor="#1f2937" if theme == "dark" else "#f1f5fb",
            plot_bgcolor="#1f2937" if theme == "dark" else "#f1f5fb",
            template="plotly_dark" if theme == "dark" else "plotly_white",
            uniformtext=uniformtext,
        )

    @staticmethod
    def _plotly_yaxis_autoscale_script() -> str:
        """外部JSで表示範囲変更時のY軸自動調整を有効にする。"""
        return "window.attachPlotlyYAxisAutoscale('{plot_id}');"

    def _figure_to_html(
        self,
        fig: go.Figure,
        include_plotlyjs: bool | str,
        config: dict[str, Any] | None = None,
        autoscale_yaxis: bool = False,
        clear_hover_on_leave: bool = False,
    ) -> str:
        """Plotlyグラフを共通の表示設定でHTMLへ変換する。"""
        plotly_config = {
            "responsive": True,
            "displayModeBar": False,
            **(config or {}),
        }
        post_scripts = []
        if autoscale_yaxis:
            post_scripts.append(self._plotly_yaxis_autoscale_script())
        if clear_hover_on_leave:
            post_scripts.append(
                "const graph = document.getElementById('{plot_id}');"
                "graph.addEventListener('pointerleave', () => "
                "Plotly.Fx.unhover(graph));"
            )
        graph_html = fig.to_html(
            full_html=False,
            include_plotlyjs=include_plotlyjs,
            config=plotly_config,
            post_script="".join(post_scripts) or None,
        )
        return (
            '<div style="-webkit-tap-highlight-color: transparent; '
            'user-select: none;">'
            f"{graph_html}</div>"
        )

    def generate_daily_chart(
        self,
        df_org: pd.DataFrame,
        target_month: str | None = None,
        theme: str = "light",
        min_yrange: int = 50000,
        include_plotlyjs: bool | str = True,
    ) -> tuple[str, list[str]]:
        """
        累積折れ線グラフを生成
        """
        log.info("start 'generate_daily_chart' method")
        df = df_org.copy()
        if df.empty:
            log.info("DataFrame is empty, skipping graph generation.")
            return "", []

        today = pd.Timestamp(dt.date.today())
        current_period = today.to_period("M")
        df["date"] = pd.to_datetime(df["date"])
        unique_months = [current_period] + sorted(
            set(df["date"].dt.to_period("M").unique()) - {current_period},
            reverse=True,
        )
        available_months = [m.strftime("%Y-%m") for m in unique_months]

        # 月の候補は固定費しかない月も含める。日次グラフ自体は従来通り
        # 可変費だけを表示する。
        df.query("expense_type in @self.variable_types", inplace=True)

        if not unique_months:
            return "", []

        log.debug(f"target_month: {target_month}")
        target_period = (
            pd.Period(target_month, "M") if target_month else current_period
        )

        t = target_period.to_timestamp()
        month_start, month_end = self._get_month_boundaries(t)
        df_graph = self._prepare_graph_dataframe(df, month_start, month_end)

        if df_graph.empty:
            # Return empty graph but with available months for dropdown
            return "", available_months

        df_bar = self._prepare_bar_dataframe(df_graph)
        df_graph = self._add_month_start_point(df_graph, month_start)
        df_graph, df_predict = self._handle_predictions(
            df_graph, today, month_start, month_end
        )
        fig = self._create_bar_figure(
            df_bar,
            month_start,
            month_end,
            min_yrange,
            df_graph,
            df_predict,
            theme,
        )
        fig_line = self._create_line_figure(df_graph, theme)
        fig_predict = self._create_prediction_figure(df_predict, theme)
        self._update_traces(fig, fig_line, fig_predict)

        fig.add_traces(fig_line.data)
        if today.to_period("M") == target_period:
            fig.add_traces(fig_predict.data)

        self._add_bar_chart_labels(
            fig,
            df_bar,
            "date",
            theme,
            fontsize=10,
            label_nlags=3,
            label_threshold=max(fig.layout.yaxis.range[1] * 0.02, 1000),
            label_offset=max(fig.layout.yaxis.range[1] * 0.04, 2000),
        )

        self._update_layout(fig, theme)
        fig.update_layout(
            barmode="stack",
            dragmode="pan",
            yaxis=dict(fixedrange=True),
        )
        fig.update_xaxes(fixedrange=False)

        graph_html: str = self._figure_to_html(
            fig,
            include_plotlyjs,
            config={"scrollZoom": True},
            autoscale_yaxis=True,
        )
        log.info("end 'generate_daily_chart' method")
        return graph_html, available_months

    def generate_pie_chart(
        self,
        df: pd.DataFrame,
        df_records: pd.DataFrame,
        target_month: str | None = None,
        theme: str = "light",
        include_plotlyjs: bool | str = True,
    ) -> tuple[str, list[str]]:
        """
        円グラフを生成
        """
        log.info("start 'generate_pie_chart' method")
        if df.empty:
            log.info("DataFrame is empty, skipping graph generation.")
            return "", []

        df_pie = df.copy()
        _df_records = df_records.copy()
        df_pie.query(
            "expense_type in @self.fixed_types or expense_type in @self.variable_types",
            inplace=True,
        )
        _df_records.query(
            "expense_type in @self.fixed_types or expense_type in @self.variable_types",
            inplace=True,
        )
        _df_records["date"] = pd.to_datetime(
            _df_records["date"], errors="coerce"
        )
        _df_records.dropna(subset=["date"], inplace=True)
        date_index = _df_records["date"]
        _, t_month_end = self._get_month_boundaries(dt.datetime.today())
        date_index = date_index[date_index <= t_month_end]
        unique_months = sorted(
            date_index.dt.to_period("M").unique(),
            reverse=True,
        )
        available_months = [m.strftime("%Y-%m") for m in unique_months]

        today = pd.Timestamp(dt.date.today())
        current_period = today.to_period("M")
        completed_records = _df_records.loc[
            _df_records["date"] < current_period.start_time
        ].copy()
        first_completed_period = (
            completed_records["date"].min().to_period("M")
            if not completed_records.empty
            else None
        )
        average_end_period = current_period - 1
        average_start_period = (
            max(
                first_completed_period,
                average_end_period - (self._MAX_MONTHLY_AVERAGE_MONTHS - 1),
            )
            if first_completed_period is not None
            else None
        )
        completed_periods = (
            average_end_period.ordinal - average_start_period.ordinal + 1
            if average_start_period is not None
            else 0
        )
        has_monthly_average = completed_periods >= 2
        if has_monthly_average:
            available_months.append(self._MONTHLY_AVERAGE_OPTION)

        if not unique_months:
            return "", []

        target_month_str = target_month if target_month else available_months[0]
        log.debug(f"target_month_str: {target_month_str}")
        is_monthly_average = (
            target_month_str == self._MONTHLY_AVERAGE_OPTION
            and has_monthly_average
        )
        if (
            target_month_str == self._MONTHLY_AVERAGE_OPTION
            and not is_monthly_average
        ):
            return "", available_months

        if is_monthly_average:
            assert average_start_period is not None
            completed_records = completed_records.loc[
                completed_records["date"] >= average_start_period.start_time
            ]
            completed_records["expense_amount"] = pd.to_numeric(
                completed_records["expense_amount"], errors="coerce"
            )
            df_pie_this_month = completed_records.groupby(
                "expense_type", as_index=False
            ).agg(expense_amount=("expense_amount", "sum"))
            df_pie_this_month["expense_amount"] /= completed_periods
            df_pie_this_month["expense_memo"] = "<br>"
            period_label = (
                f"{average_start_period.year}年"
                f"{average_start_period.month}月〜"
                f"{average_end_period.year}年"
                f"{average_end_period.month}月"
            )
            n_records = completed_periods
        else:
            target_period = pd.Period(target_month_str, "M")
            t = target_period.to_timestamp()
            df_pie_this_month = df_pie.loc[
                df_pie.loc[:, "month"] == t.strftime("%Y-%m")
            ]

            if df_pie_this_month.empty:
                log.info(
                    "DataFrame (df_pie_this_month of "
                    f"{target_period}) is empty, skipping graph generation."
                )
                return "", available_months

            month_start, month_end = self._get_month_boundaries(t)
            df_records_this_month = self._prepare_graph_dataframe(
                _df_records, month_start, month_end
            )
            n_records = df_records_this_month.shape[0]
            period_label = f"{target_period.year}年{target_period.month}月"

        total_amount = df_pie_this_month["expense_amount"].sum()

        fig = px.pie(
            df_pie_this_month,
            names="expense_type",
            values="expense_amount",
            color="expense_type",
            custom_data=["expense_type", "expense_memo"],
            category_orders={"expense_type": self.expense_types},
            color_discrete_map=self.graph_color,
            opacity=0.8,
            hole=0.4,
            template="plotly_dark" if theme == "dark" else "plotly_white",
        )
        fig.update_traces(
            texttemplate="%{label}<br>¥%{value:,.0f}<br>(%{percent})",
            hovertemplate="¥%{value:,.0f} (%{percent}), %{customdata[0]}",
            textfont=dict(size=14),
            textposition="inside",
            insidetextorientation="horizontal",
            showlegend=False,
        )
        fig.add_annotation(
            x=0.5,
            y=0.5,
            xref="paper",
            yref="paper",
            text=(
                f"月平均<br>¥{total_amount: ,.0f}<br>({n_records}か月)"
                if is_monthly_average
                else f"合計<br>¥{total_amount: ,.0f}<br>({int(n_records)}件)"
            ),
            showarrow=False,
            align="center",
            font=dict(
                size=20,
                color="#ffffff" if theme == "dark" else "#4b5563",
            ),
        )

        self._update_layout(fig, theme)
        fig.update_layout(
            title_text=f"支出内訳（{period_label}）",
            uniformtext=dict(minsize=14, mode="hide"),
            xaxis=dict(visible=False),
            yaxis=dict(visible=False),
        )
        graph_html: str = self._figure_to_html(fig, include_plotlyjs)
        log.info("end 'generate_pie_chart' method")
        return graph_html, available_months

    def generate_monthly_bar_chart(
        self,
        df: pd.DataFrame,
        theme: str = "light",
        max_monthes: int = 6,
        include_plotlyjs: bool | str = True,
    ) -> str:
        """
        月別の棒グラフを生成
        """
        log.info("start 'generate_monthly_bar_chart' method")
        if df.empty:
            log.info("DataFrame is empty, skipping graph generation.")
            return ""
        df_graph = df.copy()
        df_graph.query(
            "expense_type in @self.fixed_types or expense_type in @self.variable_types",
            inplace=True,
        )
        for i, r in df_graph.iterrows():
            df_graph.at[i, "label"] = (
                f"{r['expense_type']}<br>¥{r['expense_amount']:,.0f}"
            )
        df_graph["month"] = pd.to_datetime(df_graph["month"], format="%Y-%m")

        # 収入を月ごとに集計
        df_income = df.query("expense_type in @self.all_income_types").copy()
        df_income["month"] = pd.to_datetime(df_income["month"], format="%Y-%m")
        income_hover_summary = self._create_income_hover_summary(df_income)
        df_income = (
            df_income.groupby("month")["expense_amount"]
            .sum()
            .reset_index(name="income_amount")
        )
        df_income["income_hover_summary"] = df_income["month"].map(
            income_hover_summary
        )
        df_income["label"] = df_income["income_amount"].map(
            lambda x: f"収入<br>¥{x:,.0f}"
        )

        # 支出を月ごとに集計
        df_expense = (
            df_graph.groupby("month")["expense_amount"]
            .sum()
            .reset_index(name="expense_amount")
        )

        # CF = 収入 - 支出
        df_cf = (
            df_income.merge(df_expense, on="month", how="left")
            .fillna({"expense_amount": 0})
            .sort_values("month")
        )
        df_cf["cf"] = df_cf["income_amount"] - df_cf["expense_amount"]
        df_cf["cf_positive"] = df_cf["cf"].clip(lower=0)
        df_cf["cf_negative"] = (-df_cf["cf"]).clip(lower=0)

        df_cf["expense_base"] = df_cf["expense_amount"]
        df_cf["income_base"] = df_cf["income_amount"]

        df_cf["cf_positive_label"] = df_cf["cf_positive"].apply(
            lambda x: f"ｷｬｯｼｭﾌﾛｰ<br>¥{x:,.0f}" if x > 0 else ""
        )
        df_cf["cf_negative_label"] = df_cf["cf_negative"].apply(
            lambda x: f"ｷｬｯｼｭﾌﾛｰ<br>-¥{x:,.0f}" if x > 0 else ""
        )
        df_cf["cf_text"] = df_cf["cf"].apply(
            lambda x: f"-¥{abs(x):,.0f}" if x < 0 else f"+¥{x:,.0f}"
        )
        df_cf["savings_rate"] = df_cf.apply(
            lambda row: self._format_savings_rate(
                row["cf"], row["income_amount"]
            ),
            axis=1,
        )

        ymax = 0.0
        if not df_graph.empty:
            ymax = df_graph.groupby("month")["expense_amount"].sum().max()
        if not df_income.empty:
            _ymax = df_income.groupby("month")["income_amount"].sum().max()
            ymax = _ymax if _ymax > ymax else ymax
        ymax *= 1.2

        fig = px.bar(
            df_graph,
            x="month",
            y="expense_amount",
            color="expense_type",
            text="label",
            title="月別収支",
            hover_data=["expense_memo"],
            range_y=[0, None],
            category_orders={"expense_type": self.expense_types},
            color_discrete_map=self.graph_color,
            opacity=0.5,
            # NOTE: テンプレートを明示的に指定しないと、稀に無限ループ→Invalid valueエラーが発生することがある
            template="plotly_dark" if theme == "dark" else "plotly_white",
        )
        fig.update_traces(
            texttemplate="%{text}",
            hovertemplate="%{x|%-Y年%-m月}<br>¥%{value:,.0f}%{customdata[0]}",
            textfont=dict(size=14),
            textposition="inside",
            textangle=0,
        )
        # 支出を左側の棒にする
        for trace in fig.data:
            trace.offsetgroup = "expense"

        # 収入を右側の棒として追加
        fig.add_trace(
            go.Bar(
                x=df_income["month"],
                y=df_income["income_amount"],
                name="収入",
                offsetgroup="income",
                marker_color="#4466bb" if theme == "dark" else "#6699ee",
                text=df_income["label"],
                texttemplate="%{text}",
                textposition="inside",
                textangle=0,
                customdata=df_income[["income_hover_summary"]],
                hovertemplate=(
                    "%{x|%-Y年%-m月}<br>税引後収入: ¥%{y:,.0f}"
                    "%{customdata[0]}<extra></extra>"
                ),
            )
        )

        # キャッシュフローを追加
        # CF(プラス): 支出の上に積み上げ
        fig.add_trace(
            go.Bar(
                x=df_cf["month"],
                y=df_cf["cf_positive"],
                offsetgroup="expense",
                name="ｷｬｯｼｭﾌﾛｰ",
                marker_color="#baa44b" if theme == "dark" else "#eecc55",
                customdata=df_cf[["cf_text", "savings_rate"]],
                hovertemplate=(
                    "%{x|%-Y年%-m月}<br>ｷｬｯｼｭﾌﾛｰ: %{customdata[0]} "
                    "(%{customdata[1]})<extra></extra>"
                ),
                text=df_cf["cf_positive_label"],
                texttemplate="%{text}",
                textposition="inside",
                textangle=0,
                legendgroup="CF",
            )
        )
        # CF(マイナス): 収入の上に積み上げ
        fig.add_trace(
            go.Bar(
                x=df_cf["month"],
                y=df_cf["cf_negative"],
                offsetgroup="income",
                name="ｷｬｯｼｭﾌﾛｰ",
                marker_color="#bb3333" if theme == "dark" else "#ee5555",
                customdata=df_cf[["cf_text", "savings_rate"]],
                hovertemplate=(
                    "%{x|%-Y年%-m月}<br>ｷｬｯｼｭﾌﾛｰ: %{customdata[0]} "
                    "(%{customdata[1]})<extra></extra>"
                ),
                text=df_cf["cf_negative_label"],
                texttemplate="%{text}",
                textposition="inside",
                textangle=0,
                showlegend=False,
                legendgroup="CF",
            )
        )

        # 支出の合計を折れ線として追加
        fig.add_trace(
            go.Scatter(
                x=df_expense["month"],
                y=df_expense["expense_amount"],
                mode="lines+markers",
                name="支出",
                line=dict(
                    color="#cccccc" if theme == "dark" else "#666666",
                    dash="dot",
                    width=1.0,
                ),
                marker=dict(size=4),
                hovertemplate="%{x|%-Y年%-m月}<br>支出: ¥%{y:,.0f}<extra></extra>",
            )
        )

        self._add_bar_chart_labels(
            fig,
            df_graph,
            "month",
            theme,
            fontsize=12,
            label_threshold=10_000,
            label_offset=30_000,
            offsetgroup="expense",
        )

        self._update_layout(fig, theme, ymax_for_format=ymax)
        fig.update_layout(
            dragmode="pan",
        )

        cutoff_date = dt.datetime.today() - dt.timedelta(
            days=30 * (max_monthes - 1)
        )
        cutoff_date_str: str = cutoff_date.strftime("%Y-%m-01")
        fig.update_xaxes(
            fixedrange=False,
            range=[cutoff_date_str, df_graph["month"].iloc[-1]],
        )
        fig.update_yaxes(
            fixedrange=True,
        )
        graph_html: str = self._figure_to_html(
            fig,
            include_plotlyjs,
            config={"scrollZoom": True},
            autoscale_yaxis=True,
        )
        log.info("end 'generate_monthly_bar_chart' method")
        return graph_html

    def get_no_spend_scatter_views_by_correlation(
        self, df_records: pd.DataFrame
    ) -> list[str]:
        """相関係数の絶対値が大きい順に散布図の指標を返す。"""
        views = [
            "no_spend_days",
            "previous_month_income",
            "variable_spend_days",
            "average_variable_spend_per_day",
        ]
        if df_records.empty:
            return views

        df_graph = df_records.loc[
            df_records["expense_type"].isin(
                self.fixed_types + self.variable_types + self.all_income_types
            )
        ].copy()
        df_graph["date"] = pd.to_datetime(df_graph["date"], errors="coerce")
        df_graph["expense_amount"] = pd.to_numeric(
            df_graph["expense_amount"], errors="coerce"
        )
        df_graph.dropna(subset=["date", "expense_amount"], inplace=True)
        if df_graph.empty:
            return views

        df_graph["month"] = df_graph["date"].dt.to_period("M")
        current_month = pd.Timestamp.today().to_period("M")
        completed = df_graph.loc[df_graph["month"] < current_month]
        expenses = completed.loc[
            completed["expense_type"].isin(
                self.fixed_types + self.variable_types
            )
        ]
        variable_expenses = completed.loc[
            completed["expense_type"].isin(self.variable_types)
        ]
        monthly = expenses.groupby("month")["expense_amount"].sum()
        if monthly.empty:
            return views

        variable_spend_days = variable_expenses.groupby("month")[
            "date"
        ].nunique()
        variable_amounts = variable_expenses.groupby("month")[
            "expense_amount"
        ].sum()
        spend_days = expenses.groupby("month")["date"].nunique()
        days_in_month = pd.PeriodIndex(spend_days.index).days_in_month
        no_spend_days = pd.Series(
            days_in_month - spend_days.to_numpy(),
            index=spend_days.index,
        ).reindex(monthly.index)
        income = completed.loc[
            completed["expense_type"].isin(self.all_income_types)
        ]
        monthly_income = income.groupby("month")["expense_amount"].sum()
        previous_month_income = monthly_income.reindex(
            monthly.index - 1
        ).fillna(0)
        variable_spend_days = variable_spend_days.reindex(
            monthly.index, fill_value=0
        )
        average_monthly = monthly.loc[variable_spend_days > 0]
        average_variable_spend = (
            variable_amounts.reindex(average_monthly.index)
            / variable_spend_days.loc[average_monthly.index]
        )

        series = {
            "no_spend_days": (no_spend_days, monthly),
            "previous_month_income": (previous_month_income, monthly),
            "variable_spend_days": (variable_spend_days, monthly),
            "average_variable_spend_per_day": (
                average_variable_spend,
                average_monthly,
            ),
        }
        correlations: dict[str, float | None] = {}
        for view, (x_values, y_values) in series.items():
            x_data = np.asarray(x_values, dtype=float)
            y_data = np.asarray(y_values, dtype=float)
            correlation = None
            if len(x_data) > 1 and np.ptp(x_data) > 0 and np.ptp(y_data) > 0:
                value = float(np.corrcoef(x_data, y_data)[0, 1])
                if np.isfinite(value):
                    correlation = abs(value)
            correlations[view] = correlation

        return sorted(
            views,
            key=lambda view: (
                correlations[view] is not None,
                correlations[view] if correlations[view] is not None else -1,
            ),
            reverse=True,
        )

    def generate_no_spend_scatter_chart(
        self,
        df_records: pd.DataFrame,
        view: str = "no_spend_days",
        theme: str = "light",
        include_plotlyjs: bool | str = True,
    ) -> str:
        """完了月ごとの支出額を選択した指標と比較する。"""
        log.info("start 'generate_no_spend_scatter_chart' method")
        if df_records.empty or view not in {
            "no_spend_days",
            "previous_month_income",
            "variable_spend_days",
            "average_variable_spend_per_day",
        }:
            return ""

        df_graph = df_records.loc[
            df_records["expense_type"].isin(
                self.fixed_types + self.variable_types + self.all_income_types
            )
        ].copy()
        if df_graph.empty:
            return ""

        df_graph["date"] = pd.to_datetime(df_graph["date"], errors="coerce")
        df_graph["expense_amount"] = pd.to_numeric(
            df_graph["expense_amount"], errors="coerce"
        )
        df_graph.dropna(subset=["date", "expense_amount"], inplace=True)
        if df_graph.empty:
            return ""

        df_graph["month"] = df_graph["date"].dt.to_period("M")
        current_month = pd.Timestamp.today().to_period("M")
        completed = df_graph.loc[df_graph["month"] < current_month]
        expenses = completed.loc[
            completed["expense_type"].isin(
                self.fixed_types + self.variable_types
            )
        ]
        variable_expenses = completed.loc[
            completed["expense_type"].isin(self.variable_types)
        ]
        monthly = expenses.groupby("month").agg(
            expense_amount=("expense_amount", "sum"),
        )
        if monthly.empty:
            return ""

        variable_spend_days = variable_expenses.groupby("month")[
            "date"
        ].nunique()
        variable_amounts = variable_expenses.groupby("month")[
            "expense_amount"
        ].sum()

        if view == "no_spend_days":
            spend_days = expenses.groupby("month")["date"].nunique()
            monthly["no_spend_days"] = [
                cast(pd.Period, month).days_in_month - count
                for month, count in spend_days.items()
            ]
            x_values = monthly["no_spend_days"]
            x_title = "ノーマネーデー（日数）"
            x_axis_settings = {
                "fixedrange": False,
                "rangemode": "tozero",
                "dtick": 5,
            }
            hover_x = "ノーマネーデー %{x}日"
        elif view == "previous_month_income":
            income = completed.loc[
                completed["expense_type"].isin(self.all_income_types)
            ]
            monthly_income = income.groupby("month")["expense_amount"].sum()
            previous_month_income = monthly_income.reindex(
                monthly.index - 1
            ).fillna(0)
            monthly["previous_month_income"] = previous_month_income.to_numpy()
            x_values = monthly["previous_month_income"]
            x_title = "前月収入"
            x_axis_settings = {
                "tickprefix": "¥",
                "tickformat": ",",
                "fixedrange": False,
                "rangemode": "tozero",
            }
            hover_x = "前月収入 ¥%{x:,.0f}"
        elif view == "variable_spend_days":
            monthly["variable_spend_days"] = variable_spend_days.reindex(
                monthly.index, fill_value=0
            )
            x_values = monthly["variable_spend_days"]
            x_title = "変動費の支出日数"
            x_axis_settings = {
                "fixedrange": False,
                "rangemode": "tozero",
                "dtick": 5,
            }
            hover_x = "変動費の支出日数 %{x}日"
        else:
            monthly["variable_spend_days"] = variable_spend_days.reindex(
                monthly.index, fill_value=0
            )
            monthly = monthly.loc[monthly["variable_spend_days"] > 0].copy()
            if monthly.empty:
                return ""
            monthly["average_variable_spend"] = (
                variable_amounts.reindex(monthly.index)
                / monthly["variable_spend_days"]
            )
            x_values = monthly["average_variable_spend"]
            x_title = "変動費の支出日平均"
            x_axis_settings = {
                "tickprefix": "¥",
                "tickformat": ",",
                "fixedrange": False,
                "rangemode": "tozero",
            }
            hover_x = "変動費の支出日平均 ¥%{x:,.0f}"

        month_labels = [
            f"{month.year}年{month.month}月" for month in monthly.index
        ]
        x_data = np.asarray(x_values, dtype=float)
        y_data = np.asarray(monthly["expense_amount"], dtype=float)
        has_x_variance = bool(len(x_data) > 1 and np.ptp(x_data) > 0)
        has_fit = has_x_variance
        correlation_text = "相関係数 r = 算出不可"
        fig = go.Figure()
        fit_color = "#e07a5f" if theme != "dark" else "#ff9b7d"

        if has_fit:
            slope, intercept = np.polyfit(x_data, y_data, 1)
            fit_x = np.linspace(x_data.min(), x_data.max(), 100)
            fig.add_trace(
                go.Scatter(
                    x=fit_x,
                    y=slope * fit_x + intercept,
                    mode="lines",
                    name="線形フィット",
                    line=dict(color=fit_color, width=2, dash="dash"),
                    hoverinfo="skip",
                )
            )
            if np.ptp(y_data) > 0:
                correlation = float(np.corrcoef(x_data, y_data)[0, 1])
                correlation_text = f"相関係数 r = {correlation:.2f}"

        fig.add_trace(
            go.Scatter(
                x=x_data,
                y=y_data,
                customdata=month_labels,
                mode="markers",
                name="各月",
                showlegend=False,
                marker=dict(
                    size=11,
                    color="#6699ee" if theme != "dark" else "#8ab4f8",
                    opacity=0.8,
                ),
                hovertemplate=(
                    f"%{{customdata}}<br>{hover_x}"
                    "<br>月間支出額 ¥%{y:,.0f}<extra></extra>"
                ),
            )
        )
        if view in {
            "previous_month_income",
            "average_variable_spend_per_day",
        }:
            x_axis_settings.update(
                self._format_yaxis_ticks(
                    fig,
                    ymax_override=float(x_values.max()),
                    axis_name="xaxis",
                )
            )
        self._update_layout(
            fig,
            theme,
            ymax_for_format=float(monthly["expense_amount"].max()),
        )
        fig.update_layout(
            xaxis_title=x_title,
            yaxis_title="月間支出額",
            xaxis=x_axis_settings,
            yaxis=dict(fixedrange=False, rangemode="tozero"),
            height=420,
            showlegend=False,
        )
        fig.add_annotation(
            x=0.98,
            y=0.98,
            xref="paper",
            yref="paper",
            text=correlation_text,
            xanchor="right",
            yanchor="top",
            showarrow=False,
            bgcolor="#f3f4f6" if theme != "dark" else "#374151",
            bordercolor=fit_color,
            borderwidth=1,
            borderpad=4,
            font=dict(size=12),
        )
        graph_html = self._figure_to_html(
            fig, include_plotlyjs, clear_hover_on_leave=True
        )
        log.info("end 'generate_no_spend_scatter_chart' method")
        return graph_html

    def generate_monthly_expense_variance_chart(
        self,
        df_records: pd.DataFrame,
        target_month: str | None = None,
        theme: str = "light",
        include_plotlyjs: bool | str = True,
    ) -> tuple[str, list[str]]:
        """選択月（当月は月末見込み）の費目別支出を月平均と比較する。"""
        log.info("start 'generate_monthly_expense_variance_chart' method")
        expense_types = list(
            dict.fromkeys(self.fixed_types + self.variable_types)
        )
        if df_records.empty or not expense_types:
            return "", []

        df_expenses = df_records.loc[
            df_records["expense_type"].isin(expense_types)
        ].copy()
        df_expenses["date"] = pd.to_datetime(
            df_expenses["date"], errors="coerce"
        )
        df_expenses["expense_amount"] = pd.to_numeric(
            df_expenses["expense_amount"], errors="coerce"
        )
        df_expenses.dropna(subset=["date", "expense_amount"], inplace=True)
        if df_expenses.empty:
            return "", []

        today = pd.Timestamp.today().normalize()
        current_month = today.to_period("M")
        df_expenses["month"] = df_expenses["date"].dt.to_period("M")
        completed = df_expenses.loc[df_expenses["month"] < current_month]
        if completed.empty:
            return "", []

        monthly = completed.pivot_table(
            index="month",
            columns="expense_type",
            values="expense_amount",
            aggfunc="sum",
            fill_value=0,
        ).reindex(columns=expense_types, fill_value=0)
        first_month = completed["month"].min()
        last_complete_month = current_month - 1
        if last_complete_month.ordinal - first_month.ordinal < 1:
            return "", []

        available_months = [current_month.strftime("%Y-%m")] + [
            month.strftime("%Y-%m")
            for month in reversed(
                list(
                    pd.period_range(
                        first_month + 1, last_complete_month, freq="M"
                    )
                )
            )
        ]
        selected_month = (
            target_month
            if target_month in available_months
            else (available_months[0])
        )
        target_period = pd.Period(selected_month, freq="M")
        baseline_start = max(first_month, target_period - 12)
        baseline_periods = pd.period_range(
            baseline_start, target_period - 1, freq="M"
        )
        baseline_month_count = len(baseline_periods)
        baseline = monthly.reindex(baseline_periods, fill_value=0).mean()
        is_current_month = target_period == current_month
        if is_current_month:
            current_expenses = df_expenses.loc[
                (df_expenses["month"] == current_month)
                & (df_expenses["date"] < today + pd.Timedelta(days=1))
            ]
            actual = (
                current_expenses.groupby("expense_type")["expense_amount"]
                .sum()
                .reindex(expense_types, fill_value=0)
            )
            comparison = actual * current_month.days_in_month / today.day
        else:
            actual = monthly.reindex([target_period], fill_value=0).iloc[0]
            comparison = actual
        difference = comparison - baseline
        visible_types = [
            expense_type
            for expense_type in expense_types
            if comparison[expense_type] != 0 or baseline[expense_type] != 0
        ]
        if not visible_types:
            return "", available_months

        visible_types.sort(
            key=lambda expense_type: abs(difference[expense_type]),
            reverse=True,
        )
        differences = [
            float(difference[expense_type]) for expense_type in visible_types
        ]
        baselines = [
            float(baseline[expense_type]) for expense_type in visible_types
        ]
        actuals = [
            float(actual[expense_type]) for expense_type in visible_types
        ]
        comparison_amounts = [
            float(comparison[expense_type]) for expense_type in visible_types
        ]
        formatted_differences = [
            f"-¥{abs(amount):,.0f}" if amount < 0 else f"¥{amount:,.0f}"
            for amount in differences
        ]
        increase_color = "#e07a5f" if theme != "dark" else "#ff9b7d"
        decrease_color = "#6699ee" if theme != "dark" else "#8ab4f8"
        colors = [
            increase_color if amount > 0 else decrease_color
            for amount in differences
        ]
        target_label = f"{target_period.year}年{target_period.month}月"
        baseline_end = target_period - 1

        hover_target_amount = (
            "<br>月末見込み: ¥%{customdata[2]:,.0f}"
            "<br>今月累計: ¥%{customdata[1]:,.0f}"
            if is_current_month
            else "<br>対象月: ¥%{customdata[2]:,.0f}"
        )
        axis_limit = max(max(map(abs, differences)) * 1.15, 1)
        tick_step = self._calculate_tick_step(-axis_limit, axis_limit)
        tick_count = int(axis_limit / tick_step)
        x_tickvals = [
            value * tick_step for value in range(-tick_count, tick_count + 1)
        ]
        x_ticktext = []
        for value in x_tickvals:
            if abs(value) < 10_000:
                label = self._format_tick_label(value, 1, "")
            elif abs(value) < 100_000_000:
                label = self._format_tick_label(value, 10_000, "万")
            else:
                label = self._format_tick_label(value, 100_000_000, "億")
            x_ticktext.append(f"+{label}" if value > 0 else label)

        fig = go.Figure(
            go.Bar(
                x=differences,
                y=visible_types,
                orientation="h",
                marker_color=colors,
                customdata=list(
                    zip(
                        baselines,
                        actuals,
                        comparison_amounts,
                        formatted_differences,
                    )
                ),
                hovertemplate=(
                    "%{y}<br>平均との差: %{customdata[3]}"
                    f"<br>直前{baseline_month_count}か月平均: "
                    "¥%{customdata[0]:,.0f}"
                    f"{hover_target_amount}<extra></extra>"
                ),
            )
        )
        self._update_layout(fig, theme)
        fig.update_layout(
            title_text=(
                f"費目別支出の平均との差（{target_label}）"
                f"<br><sup>直前{baseline_month_count}か月平均"
                f"（{baseline_start.year}年{baseline_start.month}月〜"
                f"{baseline_end.year}年{baseline_end.month}月）との差</sup>"
            ),
            height=max(460, min(940, len(visible_types) * 36 + 160)),
            margin=dict(l=10, r=10, t=90, b=0),
            title_y=0.95,
            showlegend=False,
            xaxis=dict(
                fixedrange=True,
                range=[-axis_limit, axis_limit],
                tickvals=x_tickvals,
                ticktext=x_ticktext,
                zeroline=True,
                zerolinewidth=2,
                zerolinecolor="#9ca3af",
            ),
            yaxis=dict(
                type="category",
                fixedrange=True,
                tickprefix="",
                tickformat="",
                categoryorder="array",
                categoryarray=list(reversed(visible_types)),
            ),
        )
        graph_html = self._figure_to_html(
            fig, include_plotlyjs, clear_hover_on_leave=True
        )
        log.info("end 'generate_monthly_expense_variance_chart' method")
        return graph_html, available_months

    def generate_annual_fiscal_report_chart(
        self,
        df_records: pd.DataFrame,
        target_year: str | None = None,
        theme: str = "light",
        include_plotlyjs: bool | str = True,
    ) -> tuple[str, list[str]]:
        """
        年度の収支サマリのレポートグラフを生成
        """
        log.info("start 'generate_annual_fiscal_report_chart' method")
        if df_records.empty:
            log.info("DataFrame is empty, skipping graph generation.")
            return "", []

        today = pd.Timestamp(dt.date.today())
        df_annual = df_records.copy()
        df_annual["date"] = pd.to_datetime(df_annual["date"], errors="coerce")
        df_annual["expense_amount"] = pd.to_numeric(
            df_annual["expense_amount"], errors="coerce"
        )
        df_annual.dropna(subset=["date", "expense_amount"], inplace=True)
        df_annual["date"] = df_annual["date"].dt.normalize()
        df_annual = df_annual.loc[
            df_annual["expense_type"].isin(
                self.all_income_types + self.fixed_types + self.variable_types
            )
        ].copy()
        if df_annual.empty:
            return "", []

        df_annual["income"] = df_annual["expense_amount"].where(
            df_annual["expense_type"].isin(self.forecast_income_types), 0
        )
        df_annual["expense"] = df_annual["expense_amount"].where(
            df_annual["expense_type"].isin(
                self.fixed_types + self.variable_types
            ),
            0,
        )
        df_history = df_annual.copy()
        fiscal_years = df_annual["date"].dt.year - (
            df_annual["date"].dt.month < 4
        ).astype(int)
        current_fiscal_year = today.year - int(today.month < 4)
        available_years = sorted(
            set(fiscal_years.unique()) | {current_fiscal_year}, reverse=True
        )
        available_year_strings = [str(year) for year in available_years]
        fiscal_year = (
            int(target_year)
            if target_year in available_year_strings
            else available_years[0]
        )
        fiscal_start = pd.Timestamp(fiscal_year, 4, 1)
        fiscal_end = (
            today
            if fiscal_year == current_fiscal_year
            else pd.Timestamp(fiscal_year + 1, 3, 31)
        )
        elapsed_months = (
            (fiscal_end.year - fiscal_start.year) * 12
            + fiscal_end.month
            - fiscal_start.month
            + 1
        )
        remaining_months = max(12 - elapsed_months, 1)
        df_annual = df_annual.loc[
            (df_annual["date"] >= fiscal_start)
            & (df_annual["date"] <= fiscal_end)
        ]
        df_completed = df_annual

        income = int(
            df_completed.loc[
                df_completed["expense_type"].isin(self.all_income_types),
                "expense_amount",
            ].sum()
        )
        expense = -int(
            df_completed.loc[
                df_completed["expense_type"].isin(
                    self.fixed_types + self.variable_types
                ),
                "expense_amount",
            ].sum()
        )
        actual = [
            income,
            expense,
        ]
        actual.append(actual[0] + actual[1])
        labels = ["収入", "支出", "ｷｬｯｼｭﾌﾛｰ"]

        df_history = df_history.loc[df_history["date"] <= today]
        forecast_income, forecast_expense = (
            self._calculate_monthly_forecast_totals(
                df_history,
                today + pd.Timedelta(days=1),
                pd.Timestamp(fiscal_year + 1, 3, 31),
            )
            if fiscal_year == current_fiscal_year
            else (0.0, 0.0)
        )
        forecast_total = [
            int(actual[0] + forecast_income),
            int(actual[1] - forecast_expense),
            int(actual[0] + actual[1] + forecast_income - forecast_expense),
        ]
        forecast = [
            total - amount for total, amount in zip(forecast_total, actual)
        ]

        income, expense, cash_flow = actual
        forecast_bases = [income, expense, cash_flow]
        actual_bases = [0, 0, 0]
        actual_colors = [
            "#4466bb" if theme == "dark" else "#6699ee",
            "#bb3333" if theme == "dark" else "#ee5555",
            "#baa44b" if theme == "dark" else "#eecc55",
        ]
        forecast_colors = [
            (
                "rgba(68, 102, 187, 0.35)"
                if theme == "dark"
                else "rgba(102, 153, 238, 0.45)"
            ),
            (
                "rgba(187, 51, 51, 0.35)"
                if theme == "dark"
                else "rgba(238, 85, 85, 0.45)"
            ),
            (
                "rgba(186, 164, 75, 0.35)"
                if theme == "dark"
                else "rgba(238, 204, 85, 0.45)"
            ),
        ]

        def signed_amount(amount: int | float) -> str:
            operator = "+" if amount >= 0 else "-"
            return f"{operator}¥{abs(amount):,.0f}"

        def monthly_amount(amount: int, months: int) -> str:
            formatted_amount = signed_amount(amount / months).removeprefix("+")
            return f"({formatted_amount}/月)"

        def amount_label(label: str, amount: int, prefix: str = "") -> str:
            return f"{prefix}{label}<br>{signed_amount(amount)}"

        actual_savings_rate = self._format_savings_rate(cash_flow, income)
        forecast_savings_rate = self._format_savings_rate(
            forecast_total[2], forecast_total[0]
        )
        remaining_savings_rate = self._format_savings_rate(
            forecast[2], forecast[0]
        )

        fig = go.Figure()
        fig.add_trace(
            go.Bar(
                x=labels,
                y=actual,
                base=actual_bases,
                marker_color=actual_colors,
                text=[
                    amount_label(label, amount)
                    for label, amount in zip(labels, actual)
                ],
                textposition="inside",
                insidetextanchor="middle",
                textangle=0,
                textfont=dict(
                    size=14,
                    color="#ffffff" if theme == "dark" else "#4b5563",
                ),
                constraintext="none",
                hovertemplate=[
                    (
                        f"{label}<br>実績: {signed_amount(amount)} "
                        f"({actual_savings_rate})"
                        f"<br>{monthly_amount(amount, elapsed_months)}"
                        if label == "ｷｬｯｼｭﾌﾛｰ"
                        else (
                            f"{label}<br>実績: {signed_amount(amount)}"
                            f"<br>{monthly_amount(amount, elapsed_months)}"
                        )
                    )
                    + "<extra></extra>"
                    for label, amount in zip(labels, actual)
                ],
                name="実績",
                showlegend=True,
            )
        )
        fig.add_trace(
            go.Bar(
                x=labels,
                y=forecast,
                base=forecast_bases,
                marker_color=forecast_colors,
                text=[
                    amount_label("年間予測", total)
                    for label, total in zip(labels, forecast_total)
                ],
                textposition="inside",
                insidetextanchor="middle",
                textangle=0,
                textfont=dict(
                    size=14,
                    color="#ffffff" if theme == "dark" else "#4b5563",
                ),
                constraintext="none",
                hovertemplate=[
                    (
                        f"{label}<br>年間予測: {signed_amount(total)} "
                        f"({forecast_savings_rate})"
                        f"<br>{monthly_amount(total, 12)}"
                        f"<br>残り予測: {signed_amount(amount)} "
                        f"({remaining_savings_rate})"
                        f"<br>{monthly_amount(amount, remaining_months)}"
                        if label == "ｷｬｯｼｭﾌﾛｰ"
                        else (
                            f"{label}<br>年間予測: {signed_amount(total)}"
                            f"<br>{monthly_amount(total, 12)}"
                            f"<br>残り予測: {signed_amount(amount)}"
                            f"<br>{monthly_amount(amount, remaining_months)}"
                        )
                    )
                    + "<extra></extra>"
                    for label, total, amount in zip(
                        labels, forecast_total, forecast
                    )
                ],
                name="年間予測",
                showlegend=True,
            )
        )
        endpoints = (
            actual_bases
            + forecast_bases
            + [actual_bases[i] + actual[i] for i in range(len(actual))]
            + [forecast_bases[i] + forecast[i] for i in range(len(forecast))]
        )
        ymin = min(0, min(endpoints)) * 1.1
        ymax = max(0, max(endpoints)) * 1.1
        fig.update_xaxes(showline=False, showticklabels=False, showgrid=False)
        fig.update_yaxes(range=(ymin, ymax))
        self._update_layout(fig, theme, ymax_for_format=ymax)
        fig.update_layout(
            title=f"{fiscal_year}年度の収支サマリ",
            barmode="overlay",
            bargap=0.4,
            height=400,
            showlegend=False,
            legend=dict(
                orientation="h",
                y=0.0,
                x=0.5,
                xanchor="center",
            ),
            margin=dict(b=0),
        )
        graph_html: str = self._figure_to_html(fig, include_plotlyjs)
        log.info("end 'generate_annual_fiscal_report_chart' method")
        return graph_html, available_year_strings

    def _create_annual_fiscal_sankey_trace(
        self,
        income: float,
        expenses: pd.Series,
        elapsed_months: int,
        theme: str,
    ) -> tuple[go.Sankey, bool]:
        total_expenses = float(expenses.sum())
        percentage_base = income if income > 0 else total_expenses

        def format_node_label(label: str, amount: float) -> str:
            percentage = (
                amount / percentage_base * 100 if percentage_base > 0 else 0.0
            )
            return f"{label}<br>¥{amount:,.0f} ({percentage:.1f}%)"

        source_labels: list[str] = []
        income_source_index: int | None = None
        if income > 0:
            income_source_index = len(source_labels)
            source_labels.append(format_node_label("収入", income))
        target_labels = [
            format_node_label(str(expense_type), float(amount))
            for expense_type, amount in expenses.items()
        ]
        sources: list[int] = []
        targets: list[int] = []
        values: list[float] = []
        monthly_values: list[float] = []
        link_colors: list[str] = []
        income_color = "#4466bb" if theme == "dark" else "#6699ee"
        savings_color = "#baa44b" if theme == "dark" else "#d6ad22"
        deficit_color = "#bb3333" if theme == "dark" else "#ee5555"
        expense_colors = [
            self.graph_color.get(expense_type, "#94a3b8")
            for expense_type in expenses.index
        ]

        if income >= total_expenses:
            for index, amount in enumerate(expenses.values, start=1):
                sources.append(income_source_index or 0)
                targets.append(index)
                values.append(float(amount))
                monthly_values.append(float(amount) / elapsed_months)
                link_colors.append("rgba(102, 153, 238, 0.45)")
            savings = income - total_expenses
            if savings > 0:
                savings_index = len(source_labels) + len(target_labels)
                target_labels.append(format_node_label("ｷｬｯｼｭﾌﾛｰ", savings))
                sources.append(income_source_index or 0)
                targets.append(savings_index)
                values.append(savings)
                monthly_values.append(savings / elapsed_months)
                link_colors.append("rgba(214, 173, 34, 0.55)")
            node_labels = source_labels + target_labels
            node_colors = [income_color] + expense_colors
            if savings > 0:
                node_colors.append(savings_color)
        else:
            deficit = total_expenses - income
            deficit_source_index = len(source_labels)
            source_labels.append(format_node_label("収入外・不足分", deficit))
            node_labels = source_labels + target_labels
            node_colors = (
                ([income_color] if income_source_index is not None else [])
                + [deficit_color]
                + expense_colors
            )
            for index, amount in enumerate(expenses.values):
                income_share = float(amount) * income / total_expenses
                deficit_share = float(amount) - income_share
                target_index = len(source_labels) + index
                if income_share > 0:
                    sources.append(income_source_index or 0)
                    targets.append(target_index)
                    values.append(income_share)
                    monthly_values.append(float(amount) / elapsed_months)
                    link_colors.append("rgba(102, 153, 238, 0.45)")
                if deficit_share > 0:
                    sources.append(deficit_source_index)
                    targets.append(target_index)
                    values.append(deficit_share)
                    monthly_values.append(float(amount) / elapsed_months)
                    link_colors.append("rgba(238, 85, 85, 0.45)")

        sankey = go.Sankey(
            arrangement="snap",
            node=dict(
                label=node_labels,
                color=node_colors,
                pad=18,
                thickness=18,
                line=dict(color="rgba(128, 128, 128, 0.35)", width=0.5),
            ),
            link=dict(
                source=sources,
                target=targets,
                value=values,
                customdata=monthly_values,
                color=link_colors,
                hovertemplate=(
                    "%{target.label}<br>(¥%{customdata:,.0f}/月)"
                    "<extra></extra>"
                ),
            ),
            valueformat=",.0f",
            valuesuffix="円",
        )
        return sankey, income < total_expenses

    def generate_annual_fiscal_sankey_chart(
        self,
        df_records: pd.DataFrame,
        target_year: str | None = None,
        theme: str = "light",
        include_plotlyjs: bool | str = True,
    ) -> tuple[str, list[str]]:
        """年度の収入から支出タイプ・貯蓄への流れを生成する。"""
        log.info("start 'generate_annual_fiscal_sankey_chart' method")
        if df_records.empty:
            return "", []

        df_sankey = df_records.copy()
        df_sankey["date"] = pd.to_datetime(df_sankey["date"], errors="coerce")
        df_sankey["expense_amount"] = pd.to_numeric(
            df_sankey["expense_amount"], errors="coerce"
        )
        df_sankey.dropna(subset=["date", "expense_amount"], inplace=True)
        expense_types = self.fixed_types + self.variable_types
        included_types = self.all_income_types + expense_types
        df_sankey = df_sankey.loc[
            df_sankey["expense_type"].isin(included_types)
        ].copy()
        if df_sankey.empty:
            return "", []

        today = pd.Timestamp(dt.date.today())
        fiscal_years = df_sankey["date"].dt.year - (
            df_sankey["date"].dt.month < 4
        ).astype(int)
        current_fiscal_year = today.year - int(today.month < 4)
        available_years = sorted(
            set(fiscal_years.unique()) | {current_fiscal_year}, reverse=True
        )
        available_year_strings = [str(year) for year in available_years]
        fiscal_year = (
            int(target_year)
            if target_year in available_year_strings
            else available_years[0]
        )
        fiscal_start = pd.Timestamp(fiscal_year, 4, 1)
        fiscal_end = (
            today
            if fiscal_year == current_fiscal_year
            else pd.Timestamp(fiscal_year + 1, 3, 31)
        )
        elapsed_months = (
            (fiscal_end.year - fiscal_start.year) * 12
            + fiscal_end.month
            - fiscal_start.month
            + 1
        )
        df_sankey = df_sankey.loc[
            (df_sankey["date"] >= fiscal_start)
            & (df_sankey["date"] <= fiscal_end)
        ]
        if fiscal_year == current_fiscal_year:
            has_current_month_salary = (
                df_sankey["expense_type"].eq("給与")
                & df_sankey["expense_amount"].gt(0)
                & (df_sankey["date"].dt.to_period("M") == today.to_period("M"))
            ).any()
            if not has_current_month_salary:
                elapsed_months = max(elapsed_months - 1, 1)

        income = float(
            df_sankey.loc[
                df_sankey["expense_type"].isin(self.all_income_types),
                "expense_amount",
            ].sum()
        )
        income = max(income, 0.0)
        expenses = (
            df_sankey.loc[df_sankey["expense_type"].isin(expense_types)]
            .groupby("expense_type", sort=False)["expense_amount"]
            .sum()
            .reindex(expense_types, fill_value=0)
        )
        expenses = expenses.loc[expenses > 0]
        total_expenses = float(expenses.sum())
        if income <= 0 and total_expenses <= 0:
            return "", available_year_strings

        sankey, has_deficit = self._create_annual_fiscal_sankey_trace(
            income, expenses, elapsed_months, theme
        )
        fig = go.Figure(sankey)
        self._update_layout(fig, theme)
        fig.update_layout(
            title=f"{fiscal_year}年度の収支内訳",
            height=max(420, 42 * len(sankey.node.label)),
            margin=dict(l=12, r=12, t=55, b=12),
        )
        if has_deficit:
            fig.add_annotation(
                text="※収入外の不足分は支出額に応じて按分",
                x=1,
                y=0,
                xref="paper",
                yref="paper",
                xanchor="right",
                yanchor="bottom",
                showarrow=False,
                font=dict(size=11),
            )
            fig.update_layout(margin=dict(l=12, r=12, t=55, b=32))
        graph_html = self._figure_to_html(fig, include_plotlyjs)
        log.info("end 'generate_annual_fiscal_sankey_chart' method")
        return graph_html, available_year_strings

    def _add_fiscal_forecast_traces(
        self,
        fig: go.Figure,
        daily: pd.DataFrame,
        df_history: pd.DataFrame,
        actual_end: pd.Timestamp,
        fiscal_end: pd.Timestamp,
        colors: list[str],
    ) -> list[np.ndarray]:
        """年度末までの予測トレースを追加し、予測値を返す。"""
        forecast_dates = pd.date_range(
            actual_end + pd.Timedelta(days=1), fiscal_end
        )
        income_column = (
            "forecast_income"
            if "forecast_income" in df_history.columns
            else "income"
        )
        forecast_history = df_history.copy()
        forecast_history["income"] = forecast_history[income_column]
        history_daily = (
            df_history.groupby("date")[[income_column, "expense"]]
            .sum()
            .rename(columns={income_column: "income"})
            .reindex(
                pd.date_range(df_history["date"].min(), actual_end, freq="D"),
                fill_value=0,
            )
        )
        # 月による季節変動は使わず、直近ほど重くした日番号ごとの
        # 典型的な1か月を作る。
        history_dates = pd.DatetimeIndex(history_daily.index)
        age_days = (history_dates - actual_end).days.to_numpy() * -1
        pattern_weights = np.exp(
            -np.log(2) * age_days / self._FORECAST_HALF_LIFE_DAYS
        )
        weighted_values = history_daily[["income", "expense"]].mul(
            pattern_weights, axis=0
        )
        pattern_days = history_dates.day
        weight_totals = (
            pd.Series(pattern_weights, index=history_dates)
            .groupby(pattern_days)
            .sum()
        )
        daily_pattern = (
            weighted_values.groupby(pattern_days)
            .sum()
            .div(weight_totals, axis=0)
        )
        overall_pattern = history_daily[["income", "expense"]].mean()
        monthly_income, monthly_expense = (
            self._calculate_weighted_monthly_totals(
                forecast_history, actual_end
            )
        )

        # 月額を先に決めてから日番号パターンへ配分する。これにより、
        # 給料日・家賃日以外の日々の実績で年度末予測が動かない。
        forecast_increments: dict[str, np.ndarray] = {}
        pattern_index = forecast_dates.day
        actual_month = actual_end.to_period("M")
        actual_month_totals = history_daily.loc[
            history_dates.to_period("M") == actual_month,
            ["income", "expense"],
        ].sum()
        monthly_totals = {"income": monthly_income, "expense": monthly_expense}
        for daily_column in ["income", "expense"]:
            increments = np.zeros(len(forecast_dates), dtype=float)
            for month in forecast_dates.to_period("M").unique():
                positions = np.flatnonzero(
                    forecast_dates.to_period("M") == month
                )
                pattern_values = daily_pattern.reindex(
                    pattern_index[positions]
                )[daily_column].to_numpy(dtype=float)
                pattern_values = np.nan_to_num(
                    pattern_values, nan=float(overall_pattern[daily_column])
                )
                target_total = monthly_totals[daily_column]
                if month == actual_month:
                    target_total -= actual_month_totals[daily_column]
                target_total = max(target_total, 0.0)
                pattern_total = pattern_values.sum()
                if pattern_total:
                    increments[positions] = (
                        pattern_values * target_total / pattern_total
                    )
                elif len(positions):
                    increments[positions] = target_total / len(positions)
            increments = np.maximum(increments, 0)
            forecast_increments[daily_column] = increments

        forecast_y_values: list[np.ndarray] = []
        trace_dates = pd.DatetimeIndex([actual_end]).append(forecast_dates)
        for column, daily_column, name, color in zip(
            ["income_cumulative", "expense_cumulative", "balance"],
            ["income", "expense", "cash_flow"],
            ["収入", "支出", "ｷｬｯｼｭﾌﾛｰ"],
            colors,
        ):
            if daily_column == "cash_flow":
                increments = (
                    forecast_increments["income"]
                    - forecast_increments["expense"]
                )
            else:
                increments = forecast_increments[daily_column]
            forecast_values = daily[column].iloc[-1] + np.cumsum(increments)
            forecast_y_values.append(forecast_values)
            trace_values = np.concatenate(
                ([daily[column].iloc[-1]], forecast_values)
            )
            customdata = None
            if daily_column == "cash_flow":
                customdata = [
                    self._format_savings_rate(cash_flow, income)
                    for cash_flow, income in zip(
                        trace_values,
                        np.concatenate(
                            (
                                [daily["income_cumulative"].iloc[-1]],
                                forecast_y_values[0],
                            )
                        ),
                    )
                ]
            fig.add_trace(
                go.Scatter(
                    x=trace_dates,
                    y=trace_values,
                    customdata=customdata,
                    mode="lines",
                    name=f"{name}（予測）",
                    line=dict(color=color, dash="dot", shape="hv", width=1.5),
                    hovertemplate=(
                        f"{name}（予測）: ¥%{{y:,.0f}}"
                        + (
                            " (%{customdata})"
                            if daily_column == "cash_flow"
                            else ""
                        )
                        + "<extra></extra>"
                    ),
                )
            )
        return forecast_y_values

    def generate_fiscal_asset_history_chart(
        self,
        df: pd.DataFrame,
        target_year: str | None = None,
        theme: str = "light",
        include_plotlyjs: bool | str = True,
    ) -> tuple[str, list[str]]:
        """今年度の収入・支出・収支の累積推移を生成する。"""
        log.info("start 'generate_fiscal_asset_history_chart' method")
        if df.empty:
            log.info("DataFrame is empty, skipping graph generation.")
            return "", []

        today = pd.Timestamp(dt.date.today())
        df_graph = df.copy()
        df_graph["date"] = pd.to_datetime(df_graph["date"], errors="coerce")
        df_graph["expense_amount"] = pd.to_numeric(
            df_graph["expense_amount"], errors="coerce"
        )
        df_graph.dropna(subset=["date", "expense_amount"], inplace=True)
        df_graph = df_graph.loc[
            df_graph["expense_type"].isin(
                self.all_income_types + self.fixed_types + self.variable_types
            )
        ].copy()
        if df_graph.empty:
            log.info("No records for the fiscal asset history graph.")
            return "", []

        df_graph["date"] = df_graph["date"].dt.normalize()
        df_graph["income"] = df_graph["expense_amount"].where(
            df_graph["expense_type"].isin(self.all_income_types), 0
        )
        df_graph["forecast_income"] = df_graph["expense_amount"].where(
            df_graph["expense_type"].isin(self.forecast_income_types), 0
        )
        df_graph["expense"] = df_graph["expense_amount"].where(
            df_graph["expense_type"].isin(
                self.fixed_types + self.variable_types
            ),
            0,
        )
        # 予測には、選択年度に限らず過去の記録も周期性の学習に使う。
        df_history = df_graph.copy()
        fiscal_years = df_graph["date"].dt.year - (
            df_graph["date"].dt.month < 4
        ).astype(int)
        current_fiscal_year = today.year - int(today.month < 4)
        available_years = sorted(
            set(fiscal_years.unique()) | {current_fiscal_year}, reverse=True
        )
        available_year_strings = [str(year) for year in available_years]
        fiscal_year = (
            int(target_year)
            if target_year in available_year_strings
            else available_years[0]
        )
        fiscal_start = pd.Timestamp(fiscal_year, 4, 1)
        fiscal_end = pd.Timestamp(fiscal_year + 1, 3, 31)
        actual_end = today if fiscal_year == current_fiscal_year else fiscal_end
        df_history = df_history.loc[df_history["date"] <= actual_end]
        df_graph = df_graph.loc[
            (df_graph["date"] >= fiscal_start)
            & (df_graph["date"] <= actual_end)
        ]
        if df_graph.empty:
            log.info("No records in the selected fiscal year.")
            return "", available_year_strings

        daily = (
            df_graph.groupby("date")[["income", "expense"]]
            .sum()
            .reindex(pd.date_range(fiscal_start, actual_end), fill_value=0)
        )
        daily["income_cumulative"] = daily["income"].cumsum()
        daily["expense_cumulative"] = daily["expense"].cumsum()
        daily["balance"] = (
            daily["income_cumulative"] - daily["expense_cumulative"]
        )
        daily["cash_flow"] = daily["income"] - daily["expense"]

        colors = (
            ["#6699ee", "#ee5555", "#eecc55"]
            if theme != "dark"
            else ["#4466bb", "#bb3333", "#baa44b"]
        )
        fig = go.Figure()
        forecast_y_values: list[np.ndarray] = []
        for column, name, color in zip(
            ["income_cumulative", "expense_cumulative", "balance"],
            ["収入", "支出", "ｷｬｯｼｭﾌﾛｰ"],
            colors,
        ):
            customdata = None
            if column == "balance":
                customdata = [
                    self._format_savings_rate(cash_flow, income)
                    for cash_flow, income in zip(
                        daily["balance"], daily["income_cumulative"]
                    )
                ]
            fig.add_trace(
                go.Scatter(
                    x=daily.index,
                    y=daily[column],
                    customdata=customdata,
                    mode="lines",
                    name=name,
                    line=dict(color=color, shape="hv", width=2),
                    hovertemplate=(
                        f"{name}: ¥%{{y:,.0f}}"
                        + (" (%{customdata})" if column == "balance" else "")
                        + "<extra></extra>"
                    ),
                )
            )

        if fiscal_year == current_fiscal_year and actual_end < fiscal_end:
            forecast_y_values = self._add_fiscal_forecast_traces(
                fig, daily, df_history, actual_end, fiscal_end, colors
            )

        y_values = daily[
            [
                "income_cumulative",
                "expense_cumulative",
                "balance",
            ]
        ].to_numpy()
        if fiscal_year == current_fiscal_year and actual_end < fiscal_end:
            y_values = np.concatenate([y_values, np.array(forecast_y_values).T])
        y_min = float(y_values.min())
        y_max = float(y_values.max())
        y_margin = max((y_max - y_min) * 0.1, 1)
        fig.update_layout(
            title=f"{target_year if target_year else '今'}年度の収支推移",
            xaxis=dict(
                range=[fiscal_start, fiscal_end],
                fixedrange=True,
                showspikes=True,
                spikemode="across",
                spikecolor="#ffffff" if theme == "dark" else "#000000",
                spikethickness=1,
                spikedash="dot",
            ),
            yaxis=dict(range=[y_min - y_margin, y_max + y_margin]),
            hovermode="x unified",
            hoverdistance=1,
        )
        self._update_layout(fig, theme, ymax_for_format=max(abs(y_min), y_max))
        fig.update_xaxes(range=[fiscal_start, fiscal_end], fixedrange=True)
        fig.update_yaxes(
            range=[y_min - y_margin, y_max + y_margin], fixedrange=True
        )
        graph_html: str = self._figure_to_html(
            fig, include_plotlyjs, autoscale_yaxis=True
        )
        log.info("end 'generate_fiscal_asset_history_chart' method")
        return graph_html, available_year_strings

    def generate_asset_pie_chart(
        self,
        df: pd.DataFrame,
        theme: str = "light",
        include_plotlyjs: bool | str = True,
    ) -> str:
        """
        ポートフォリオの円グラフを生成
        """
        log.info("start 'generate_asset_pie_chart' method")
        if df.empty:
            log.info("DataFrame is empty, skipping graph generation.")
            return ""
        df_pie = df.copy()
        df_pie["ticker"] = [s.replace("(", "<br>(") for s in df_pie["ticker"]]
        graph_color = {
            k.replace("(", "<br>("): self.graph_color[k]
            for k in self.graph_color
        }
        total = int(df_pie["valuation"].sum())
        fig = px.pie(
            df_pie,
            names="ticker",
            values="valuation",
            color="ticker",
            title="ポートフォリオ",
            category_orders={"ticker": df_pie["ticker"].to_list()},
            color_discrete_map=graph_color,
            opacity=0.8,
            hole=0.5,
            # NOTE: テンプレートを明示的に指定しないと、稀に無限ループ→Invalid valueエラーが発生することがある
            template="plotly_dark" if theme == "dark" else "plotly_white",
        )
        fig.update_traces(
            texttemplate="%{label}<br>%{percent}",
            hovertemplate="%{label}<br>¥%{value:,.0f}<br>(%{percent})",
            textfont=dict(size=12),
            textposition="inside",
            insidetextorientation="horizontal",
            showlegend=False,
        )
        fig.add_annotation(
            text=f"合計<br>¥{total: ,}",
            x=0.5,
            y=0.5,
            font_size=16,
            showarrow=False,
            font=dict(
                color="#ffffff" if theme == "dark" else "#4b5563",
                size=20,
                weight="bold",
            ),
        )
        self._update_layout(fig, theme)
        graph_html: str = self._figure_to_html(fig, include_plotlyjs)
        log.info("end 'generate_asset_pie_chart' method")
        return graph_html

    def generate_asset_heatmap_chart(
        self,
        df: pd.DataFrame,
        total_value: int | None = None,
        total_change_pct: float | None = None,
        theme: str = "light",
        include_plotlyjs: bool | str = True,
    ) -> str:
        log.info("start 'generate_asset_heatmap_chart' method")
        df_graph = df.copy()
        df_graph["change_pct"] = pd.to_numeric(
            df_graph["change_pct_yen"], errors="coerce"
        )
        df_graph["label_text"] = df_graph.apply(
            lambda r: f"{r['ticker']}<br>{r['change_pct']:+.2f}%", axis=1
        )
        df_graph["hover_text"] = df_graph.apply(
            lambda r: f"{r['ticker']}<br>¥{r['valuation']:,.0f} (前日比 {r['change_pct']:+.2f}%)",
            axis=1,
        )
        if not total_value:
            total_value = int(df_graph["valuation"].sum())
        root_label = f"合計資産<br>{total_change_pct:+,.2f}%"
        df_graph["total"] = root_label
        df_root = pd.DataFrame(
            {
                "ticker": [root_label],
                "total": [""],
                "valuation": [0],
                "change_pct": [total_change_pct],
                "label_text": [""],
                "hover_text": [
                    f"合計資産<br>¥{total_value:,.0f} (前日比 {total_change_pct:+,.2f}%)"
                ],
            }
        )
        df_graph = pd.concat([df_root, df_graph], ignore_index=True)
        colorscale_light = [
            [0.0, "#e74c3c"],
            [0.2, "#e74c3c"],
            [0.2, "#ef9a9a"],
            [0.4, "#ef9a9a"],
            [0.4, "#e0e0e0"],
            [0.6, "#e0e0e0"],
            [0.6, "#a5d6a7"],
            [0.8, "#a5d6a7"],
            [0.8, "#2ecc71"],
            [1.0, "#2ecc71"],
        ]
        colorscale_dark = [
            [0.0, "#aa3342"],
            [0.2, "#aa3342"],
            [0.2, "#663342"],
            [0.4, "#663342"],
            [0.4, "#2f3342"],
            [0.6, "#2f3342"],
            [0.6, "#2f5042"],
            [0.8, "#2f5042"],
            [0.8, "#2f7742"],
            [1.0, "#2f7742"],
        ]
        fig = go.Figure(
            go.Treemap(
                labels=df_graph["ticker"],
                parents=df_graph["total"],
                values=df_graph["valuation"],
                marker=dict(
                    colors=df_graph["change_pct"],
                    coloraxis="coloraxis",
                    line=dict(width=1),
                ),
                customdata=df_graph[["label_text", "hover_text"]].values,
                texttemplate="%{customdata[0]}",
                hovertemplate="%{customdata[1]}<extra></extra>",
                textfont=dict(
                    color="white" if theme == "dark" else "#4b5563",
                    size=18,
                ),
                textposition="middle center",
                maxdepth=2,
                tiling=dict(pad=0),
                pathbar=dict(visible=False),
            )
        )
        self._update_layout(fig, theme, uniformtext={})
        fig.update_layout(
            title="資産ヒートマップ",
            coloraxis=dict(
                colorscale=(
                    colorscale_dark if theme == "dark" else colorscale_light
                ),
                cmin=-1.25,
                cmax=1.25,
                cmid=0,
                colorbar=dict(
                    title="前日比",
                    x=0.5,
                    y=-0.1,
                    len=1.0,
                    thickness=5,
                    orientation="h",
                    tickformat=".1f",
                    ticksuffix="%",
                ),
            ),
        )
        graph_html: str = self._figure_to_html(fig, include_plotlyjs)
        log.info("end 'generate_asset_heatmap_chart' method")
        return graph_html

    def generate_asset_waterfall_chart(
        self,
        df: pd.DataFrame,
        theme: str = "light",
        include_plotlyjs: bool | str = True,
    ) -> str:
        """
        銘柄別の含み益を表すウォーターフォールチャートを生成
        """
        log.info("start 'generate_asset_waterfall_chart' method")
        df_graph = df.copy()
        invest_amount_total = df_graph["invest_amount"].sum()
        idx = df_graph[df_graph["ticker"].str.contains("現金")].index.to_list()
        df_graph.drop(idx, inplace=True)
        x = df_graph["ticker"].to_list() + ["合計"]
        x = [s.replace("(", "<br>(") for s in x]
        y = df_graph["profit"].to_list() + [df_graph["profit"].sum()]
        opr = ["+" if v >= 0 else "-" for i, v in enumerate(y)]
        roi_total = (
            y[-1] / invest_amount_total * 100 if invest_amount_total > 0 else 0
        )
        roi = [r["roi"] for _, r in df_graph.iterrows()] + [roi_total]

        profits = df_graph["profit"]
        cum_profits = profits.cumsum()
        total_profit = profits.sum()
        ymax = max(
            0, cum_profits.max() if not cum_profits.empty else 0, total_profit
        )

        fig = go.Figure(
            go.Waterfall(
                orientation="v",
                x=x,
                y=y,
                measure=["relative"] * len(df_graph) + ["total"],
                increasing=dict(
                    marker=dict(
                        color="#4466bb" if theme == "dark" else "#6699ee"
                    )
                ),
                decreasing=dict(
                    marker=dict(
                        color="#bb3333" if theme == "dark" else "#ee5555"
                    )
                ),
                totals=dict(
                    marker=dict(
                        color="#666666" if theme == "dark" else "#bbbbbb"
                    )
                ),
                connector=dict(
                    line=dict(
                        color="#ffffff" if theme == "dark" else "#000000",
                        width=0.2,
                        dash="dot",
                    )
                ),
                text=[
                    f"{x[i]}<br>{opr[i]}¥{abs(v):,.0f}<br>({opr[i]}{abs(roi[i]):.2f}%)"
                    for i, v in enumerate(y)
                ],
                textposition="none",
                hoverinfo="text",
            )
        )
        for i, v in enumerate(y):
            if i < len(y) - 1:
                _y = sum(y[:i]) + y[i] // 2
            else:
                _y = y[-1] // 2
            fig.add_annotation(
                x=x[i],
                y=_y,
                text=f"{x[i]}<br>{opr[i]}¥{abs(v):,.0f}",
                showarrow=False,
                font=dict(
                    size=10, color="#ffffff" if theme == "dark" else "#4b5563"
                ),
            )
        fig.update_xaxes(showline=False, showticklabels=False, showgrid=False)
        self._update_layout(fig, theme, ymax_for_format=ymax)
        fig.update_layout(title="含み益 内訳", waterfallgap=0.4, height=400)
        graph_html: str = self._figure_to_html(fig, include_plotlyjs)
        log.info("end 'generate_asset_waterfall_chart' method")
        return graph_html

    def generate_asset_recently_history_chart(
        self,
        df: pd.DataFrame,
        theme: str = "light",
        include_plotlyjs: bool | str = True,
    ) -> str:
        """直近1か月の資産評価額推移を生成する。"""
        log.info("start 'generate_asset_recently_history_chart' method")
        if df.empty:
            return ""

        df_graph = df.copy()
        df_graph["date"] = pd.to_datetime(df_graph["date"], errors="coerce")
        df_graph["valuation"] = pd.to_numeric(
            df_graph["valuation"], errors="coerce"
        )
        df_graph = df_graph.dropna(subset=["date", "valuation"])
        df_graph["date"] = df_graph["date"].dt.normalize()

        today = pd.Timestamp(dt.date.today())
        start_date = today - pd.DateOffset(months=1)
        df_graph = df_graph.loc[df_graph["date"] <= today].sort_values("date")
        df_graph = df_graph.drop_duplicates(subset=["date"], keep="last")
        if df_graph.empty:
            return ""

        def format_change(current: float, previous: float) -> str:
            if pd.isna(previous):
                return "-"
            difference = current - previous
            amount = f"{'+' if difference >= 0 else '-'}¥{abs(difference):,.0f}"
            percentage = (
                f"{difference / previous:+.1%}" if previous != 0 else "-"
            )
            return f"{amount} ({percentage})"

        for period, offset in (
            ("weekly", pd.Timedelta(days=7)),
            ("monthly", pd.DateOffset(months=1)),
        ):
            reference = df_graph[["date", "valuation"]].copy()
            reference["date"] += offset
            reference.rename(
                columns={"valuation": f"{period}_valuation"},
                inplace=True,
            )
            df_graph = pd.merge_asof(
                df_graph,
                reference.sort_values("date"),
                on="date",
                direction="backward",
            )
            df_graph[f"{period}_change"] = [
                format_change(current, previous)
                for current, previous in zip(
                    df_graph["valuation"], df_graph[f"{period}_valuation"]
                )
            ]

        df_graph["change_summary"] = (
            "前週比: "
            + df_graph["weekly_change"]
            + "<br>前月比: "
            + df_graph["monthly_change"]
        )
        df_visible = df_graph.loc[df_graph["date"].between(start_date, today)]
        if df_visible.empty:
            return ""

        line_color = "#60a5fa" if theme == "dark" else "#2563eb"
        paper_color = "#1f2937" if theme == "dark" else "#f1f5fb"
        fig = go.Figure(
            go.Scatter(
                x=df_graph["date"],
                y=df_graph["valuation"],
                name="評価額",
                mode="lines+markers",
                fill="tozeroy",
                fillcolor=(
                    "rgba(96, 165, 250, 0.16)"
                    if theme == "dark"
                    else "rgba(37, 99, 235, 0.10)"
                ),
                line=dict(
                    width=2.8,
                    color=line_color,
                ),
                marker=dict(
                    size=[4] * (len(df_graph) - 1) + [9],
                    color=line_color,
                    line=dict(width=2, color=paper_color),
                ),
                customdata=df_graph[["change_summary"]],
                hovertemplate=(
                    "評価額 ¥%{y:,.0f}<br>%{customdata[0]}<extra></extra>"
                ),
            )
        )
        self._update_layout(fig, theme)
        fig.update_layout(
            title=None,
            height=390,
            margin=dict(l=12, r=20, t=12, b=36),
            hovermode="x unified",
            hoverdistance=1,
            dragmode="pan",
            hoverlabel=dict(
                bgcolor="#111827" if theme == "dark" else "#1f2937",
                bordercolor=line_color,
                font=dict(color="#f9fafb", size=12),
            ),
        )
        fig.update_xaxes(
            range=[start_date, today],
            type="date",
            fixedrange=False,
            showgrid=False,
            tickfont=dict(size=11),
        )
        min_value = float(df_visible["valuation"].min())
        max_value = float(df_visible["valuation"].max())
        margin = max(
            (max_value - min_value) * 0.2,
            max(abs(min_value), abs(max_value), 1.0) * 0.01,
        )
        fig.update_yaxes(
            range=[min_value - margin, max_value + margin],
            autorange=False,
            fixedrange=True,
            gridcolor=(
                "rgba(148, 163, 184, 0.18)"
                if theme == "dark"
                else "rgba(100, 116, 139, 0.14)"
            ),
            zeroline=False,
            tickfont=dict(size=11),
        )
        fig.update_yaxes(**self._format_yaxis_ticks(fig))

        graph_html = self._figure_to_html(
            fig,
            include_plotlyjs,
            autoscale_yaxis=True,
            clear_hover_on_leave=True,
        )
        log.info("end 'generate_asset_recently_history_chart' method")
        return graph_html

    def generate_asset_monthly_history_chart(
        self,
        df: pd.DataFrame,
        theme: str = "light",
        include_plotlyjs: bool | str = True,
        simulation_annual_yield: float = 0.0,
        simulation_monthly_investment: float = 0.0,
        simulation_years: float = 0,
    ) -> str:
        """
        月単位の資産推移チャートを生成
        """
        log.info("start 'generate_asset_monthly_history_chart' method")
        df_graph = df.copy()
        opr = ["+" if r["profit"] >= 0 else "-" for _, r in df_graph.iterrows()]
        roi = [r["roi"] for _, r in df_graph.iterrows()]

        ymax = 0
        if not df_graph.empty:
            ymax = df_graph["valuation"].max()

        fig = go.Figure()
        fig.add_trace(
            go.Scatter(
                x=df_graph["date"],
                y=df_graph["valuation"],
                name="評価額",
                hovertext=[
                    (
                        f"{x.strftime('%Y年%-m月%-d日')}<br>"
                        f"<b>評価額 ¥{y:,.0f}</b>"
                        f"<br>  (含み益 {o}¥{abs(p):,.0f} ／ 損益率 {r:+.2f}%)"
                    )
                    for x, y, p, o, r in zip(
                        df_graph["date"],
                        df_graph["valuation"],
                        df_graph["profit"],
                        opr,
                        roi,
                    )
                ],
                hoverinfo="text",
                mode="lines",
                line=dict(
                    width=2, color="#4466cc" if theme == "dark" else "#3355bb"
                ),
                legendrank=7,
            )
        )
        fig.add_trace(
            go.Scatter(
                x=df_graph["date"],
                y=df_graph["invest_amount"],
                name="投資額",
                hovertext=[
                    f"投資額 ¥{y:,.0f}" for y in df_graph["invest_amount"]
                ],
                hoverinfo="text",
                mode="lines",
                line=dict(width=1.5, color="rgba(16, 185, 169, 0.6)"),
                fill="tozeroy",
                fillcolor=(
                    "rgba(16, 185, 169, 0.3)"
                    if theme == "dark"
                    else "rgba(16, 185, 169, 0.3)"
                ),
                legendrank=6,
            )
        )

        # Add simulation line
        if simulation_years > 0 and not df_graph.empty:
            latest_row = df_graph.iloc[-1]
            latest_date = pd.to_datetime(latest_row["date"])
            latest_valuation = latest_row["valuation"]
            latest_invest_amount = latest_row["invest_amount"]

            n_simulation_months = int(simulation_years * 12)
            sim_dates = [
                latest_date + pd.DateOffset(months=i)
                for i in range(n_simulation_months + 1)
            ]

            def project_values(annual_yield: float) -> list[float]:
                monthly_yield = (1 + annual_yield / 100) ** (1 / 12) - 1
                values = [latest_valuation]
                current_valuation = latest_valuation
                for i in range(1, n_simulation_months + 1):
                    current_valuation = (
                        current_valuation * (1 + monthly_yield)
                        + simulation_monthly_investment
                    )
                    values.append(max(current_valuation, 0))
                return values

            sim_values = project_values(simulation_annual_yield)
            sim_invest_amounts = [latest_invest_amount]
            sim_invest_amounts.extend(
                latest_invest_amount + simulation_monthly_investment * i
                for i in range(1, n_simulation_months + 1)
            )

            def simulation_profit_text(value: float, investment: float) -> str:
                profit = value - investment
                profit_sign = "+" if profit >= 0 else "-"
                profit_text = f"{profit_sign}¥{abs(profit):,.0f}"
                roi_text = (
                    f"{profit / investment * 100:+.2f}%" if investment else "-"
                )
                return f"(含み益 {profit_text} ／ 損益率 {roi_text})"

            # Assume contributions are made at the beginning of each month.
            # invest_amount is cumulative, so its difference is the contribution.
            monthly_returns = self._calculate_monthly_returns(df_graph)
            if len(monthly_returns) >= 2:
                observation_days = (
                    pd.to_datetime(df_graph["date"])
                    .sort_values()
                    .diff()
                    .dt.days.dropna()
                )
                median_days = (
                    float(observation_days.median())
                    if not observation_days.empty
                    else self._AVERAGE_DAYS_PER_MONTH
                )
                annualization_factor = np.sqrt(365.0 / max(median_days, 1.0))
                annual_volatility = float(
                    monthly_returns.std(ddof=1) * annualization_factor * 100
                )
            else:
                annual_volatility = 0.0
            lower_values = project_values(
                max(-99.9, simulation_annual_yield - annual_volatility)
            )
            upper_values = project_values(
                simulation_annual_yield + annual_volatility
            )
            ymax = max(ymax, max(upper_values), max(sim_invest_amounts))
            fig.add_trace(
                go.Scatter(
                    x=sim_dates,
                    y=sim_values,
                    mode="lines",
                    name="評価額シミュレーション",
                    line=dict(
                        width=2,
                        dash="dot",
                        color="#4466cc" if theme == "dark" else "#3355bb",
                    ),
                    hovertext=[
                        f"{x.strftime('%Y年%-m月%-d日')}<br>"
                        f"<b>評価額シミュレーション ¥{y:,.0f}</b><br>"
                        f"  {simulation_profit_text(y, investment)}"
                        for x, y, investment in zip(
                            sim_dates, sim_values, sim_invest_amounts
                        )
                    ],
                    hoverinfo="text",
                    legendrank=5,
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=sim_dates,
                    y=sim_invest_amounts,
                    mode="lines",
                    name="投資額シミュレーション",
                    line=dict(
                        width=1.5,
                        dash="dot",
                        color="rgba(16, 185, 169, 0.3)",
                    ),
                    fill="tozeroy",
                    fillcolor=(
                        "rgba(16, 185, 169, 0.1)"
                        if theme == "dark"
                        else "rgba(16, 185, 169, 0.1)"
                    ),
                    hovertext=[
                        f"投資額シミュレーション ¥{y:,.0f}"
                        for x, y in zip(sim_dates, sim_invest_amounts)
                    ],
                    hoverinfo="text",
                    legendrank=4,
                )
            )

            if annual_volatility > 0:
                fig.add_trace(
                    go.Scatter(
                        x=sim_dates,
                        y=lower_values,
                        mode="lines",
                        line=dict(
                            width=0,
                            color="#4466cc" if theme == "dark" else "#3355bb",
                        ),
                        hoverinfo="skip",
                        showlegend=False,
                    )
                )
                fig.add_trace(
                    go.Scatter(
                        x=sim_dates,
                        y=upper_values,
                        mode="lines",
                        name="シミュレーションのリスク範囲（±1σ）",
                        line=dict(
                            width=0,
                            color="#4466cc" if theme == "dark" else "#3355bb",
                        ),
                        fill="tonexty",
                        fillcolor=(
                            "rgba(120, 160, 255, 0.18)"
                            if theme == "dark"
                            else "rgba(50, 80, 200, 0.12)"
                        ),
                        hoverinfo="skip",
                        showlegend=True,
                        visible="legendonly",
                        legendrank=3,
                    )
                )

        # Add exponential fitting line
        if len(df_graph) > 1:
            base_date = pd.to_datetime(df_graph["date"].iloc[0])
            x_data = np.array(
                [
                    (pd.to_datetime(d) - base_date).total_seconds()
                    for d in df_graph["date"]
                ]
            )
            y_data = np.asarray(df_graph["valuation"], dtype=float)
            norm_factor = 3600 * 24 * 365 / 12
            x_data_normalized = x_data / norm_factor
            sigma = np.ones_like(y_data, dtype=float)
            sigma[-1] = 1e-1
            try:
                model = FittingModel()
                model.fit(x_data_normalized, y_data, sigma=sigma)
                x_fit = np.concatenate(
                    [
                        x_data_normalized,
                        np.linspace(
                            x_data_normalized.max(),
                            x_data_normalized.max()
                            * self.fitting_duration_multiplier,
                            100,
                        )[1:],
                    ]
                )
                y_fit = model.predict(x_fit)
                dates_fit = [
                    base_date + pd.Timedelta(seconds=round(ts * norm_factor))
                    for ts in x_fit
                ]

                if y_fit.max() > ymax:
                    ymax = y_fit.max()
                hovertext = str(model.get_hovertext())
                fig.add_trace(
                    go.Scatter(
                        x=dates_fit,
                        y=y_fit,
                        mode="lines",
                        name="指数近似",
                        line=dict(
                            width=1.5,
                            dash="dot",
                            color="#d1d5db" if theme == "dark" else "#374151",
                        ),
                        hovertext=[
                            hovertext
                            + f"<br>  ({x.strftime('%Y年%-m月%-d日')} ¥{y:,.0f})"
                            for x, y in zip(dates_fit, y_fit)
                        ],
                        hoverinfo="text",
                        visible="legendonly",
                        legendrank=2,
                    )
                )
            except RuntimeError as e:
                log.warning(f"Could not fit exponential function: {e}")

        fig.add_trace(
            go.Scatter(
                x=[df_graph.iloc[-1]["date"]],
                y=[df_graph.iloc[-1]["valuation"]],
                text=[f"¥{df_graph.iloc[-1]['valuation']:,.0f}"],
                mode="text",
                name="値ラベル",
                textposition="top left",
                textfont=dict(
                    size=14,
                    weight="bold",
                    color="#ffffff" if theme == "dark" else "#4b5563",
                ),
                hoverinfo="skip",
                showlegend=True,
                visible="legendonly",
                legendrank=1,
            )
        )

        self._update_layout(
            fig,
            theme,
            ymax_for_format=ymax,
            yaxis_type="linear",
        )

        updatemenu = dict(
            type="buttons",
            direction="right",
            active=0,
            x=1.00,
            xanchor="right",
            y=1.15,
            yanchor="top",
            buttons=list(
                [
                    dict(
                        label="Linear",
                        method="relayout",
                        args=[
                            {
                                "yaxis.type": "linear",
                                "yaxis.autorange": True,
                            }
                        ],
                    ),
                    dict(
                        label="Log",
                        method="relayout",
                        args=[
                            {
                                "yaxis.type": "log",
                                "yaxis.autorange": True,
                            }
                        ],
                    ),
                ]
            ),
        )
        if theme == "dark":
            updatemenu.update(
                bgcolor="#8791a1",
                font=dict(color="#000000"),
            )

        fig.update_layout(
            title="資産推移",
            hovermode="x unified",
            hoverdistance=1,
            xaxis=dict(
                showspikes=True,
                spikemode="across",
                spikecolor="#ffffff" if theme == "dark" else "#000000",
                spikethickness=1,
                spikedash="dot",
                fixedrange=False,
            ),
            dragmode="pan",
            updatemenus=[updatemenu],
        )
        fig.update_yaxes(fixedrange=True)
        graph_html: str = self._figure_to_html(
            fig,
            include_plotlyjs,
            config={"scrollZoom": True},
            autoscale_yaxis=True,
            clear_hover_on_leave=True,
        )
        log.info("end 'generate_asset_monthly_history_chart' method")
        return graph_html

    def generate_asset_profit_history_chart(
        self,
        df: pd.DataFrame,
        theme: str = "light",
        include_plotlyjs: bool | str = True,
    ) -> str:
        """月単位の含み益推移チャートを生成"""
        log.info("start 'generate_asset_profit_history_chart' method")
        df_graph = df.copy()
        if df_graph.empty:
            return ""
        df_graph["date"] = pd.to_datetime(df_graph["date"])
        df_graph["profit"] = pd.to_numeric(df_graph["profit"], errors="coerce")
        df_graph["invest_amount"] = pd.to_numeric(
            df_graph["invest_amount"], errors="coerce"
        )
        df_graph = df_graph.dropna(subset=["date", "profit"]).sort_values(
            "date"
        )
        if df_graph.empty:
            return ""

        profit_values = df_graph["profit"].tolist()
        roi_values = [
            (
                f"{profit / investment * 100:+.2f}%"
                if investment != 0 and not pd.isna(investment)
                else "-"
            )
            for profit, investment in zip(
                profit_values, df_graph["invest_amount"]
            )
        ]

        def format_profit(value: float) -> str:
            sign = "+" if value >= 0 else "-"
            return f"{sign}¥{abs(value):,.0f}"

        fig = go.Figure(
            go.Scatter(
                x=df_graph["date"],
                y=profit_values,
                name="含み益",
                mode="lines",
                line=dict(
                    width=2, color="#22a06b" if theme == "dark" else "#16834f"
                ),
                hovertext=[
                    f"{date.strftime('%Y年%-m月%-d日')}<br>"
                    f"<b>含み益 {format_profit(value)}</b><br>"
                    f"損益率 {roi}"
                    for date, value, roi in zip(
                        df_graph["date"], profit_values, roi_values
                    )
                ],
                hoverinfo="text",
            )
        )
        fig.add_annotation(
            x=df_graph["date"].iloc[-1],
            y=profit_values[-1],
            text=format_profit(profit_values[-1]),
            showarrow=False,
            xanchor="right",
            yanchor="bottom",
            yshift=8,
            font=dict(
                size=12,
                weight="bold",
                color="#ffffff" if theme == "dark" else "#4b5563",
            ),
        )
        fig.add_hline(y=0, line_width=1, line_dash="dot", line_color="#888888")
        self._update_layout(
            fig,
            theme,
            ymax_for_format=None,
        )
        # JavaScript側の自動調整と同じ余白を初期表示にも適用する。
        ymin = min(0.0, min(profit_values))
        ymax = max(0.0, max(profit_values))
        margin = max(abs(ymin), abs(ymax), 1) * 0.2
        y_range = [
            ymin - (margin if ymin < 0 else 0),
            ymax + margin,
        ]
        fig.update_yaxes(range=y_range, autorange=False)
        fig.update_yaxes(**self._format_yaxis_ticks(fig))
        fig.update_layout(
            title="含み益の推移",
            hovermode="x unified",
            hoverdistance=1,
            dragmode="pan",
        )
        fig.update_xaxes(fixedrange=False)
        fig.update_yaxes(fixedrange=True)
        graph_html: str = self._figure_to_html(
            fig,
            include_plotlyjs,
            config={"scrollZoom": True},
            autoscale_yaxis=True,
            clear_hover_on_leave=True,
        )
        log.info("end 'generate_asset_profit_history_chart' method")
        return graph_html

    @staticmethod
    def _calculate_asset_drawdowns(
        df: pd.DataFrame,
    ) -> tuple[pd.Series, pd.Series]:
        """含み益の最高値を基準に、率と金額のドローダウンを計算する。"""
        profit = pd.to_numeric(df["profit"], errors="coerce")
        valuation = pd.to_numeric(df["valuation"], errors="coerce")
        invest_amount = pd.to_numeric(df["invest_amount"], errors="coerce")
        drawdown_rates: list[float] = []
        drawdown_amounts: list[float] = []
        for row in range(len(df)):
            history = slice(0, row + 1)
            peak_profit = profit.iloc[history].max()
            peak_rows = profit.iloc[history] == peak_profit
            peak_valuation = valuation.iloc[history][peak_rows]
            peak_invest_amount = invest_amount.iloc[history][peak_rows]
            denominators = peak_valuation.to_numpy()
            if (
                pd.isna(peak_profit)
                or len(denominators) == 0
                or np.any(denominators == 0)
            ):
                drawdown_rates.append(0.0)
                drawdown_amounts.append(0.0)
                continue
            current_valuation = valuation.iloc[row]
            current_invest_amount = invest_amount.iloc[row]
            candidate_amounts = (
                current_valuation
                - (current_invest_amount - peak_invest_amount.to_numpy())
                - peak_valuation.to_numpy()
            )
            candidates = (
                current_valuation
                - (current_invest_amount - peak_invest_amount.to_numpy())
            ) / denominators - 1
            peak_index = int(np.argmin(candidates))
            drawdown_rates.append(float(min(candidates[peak_index], 0)))
            drawdown_amounts.append(
                float(min(candidate_amounts[peak_index], 0))
            )
        return (
            pd.Series(drawdown_rates, index=df.index),
            pd.Series(drawdown_amounts, index=df.index),
        )

    @staticmethod
    def _calculate_asset_drawdown(df: pd.DataFrame) -> pd.Series:
        """含み益の最高値を基準に、日々の資産ドローダウン率を計算する。"""
        return GraphGenerator._calculate_asset_drawdowns(df)[0]

    def generate_asset_drawdown_history_chart(
        self,
        df: pd.DataFrame,
        theme: str = "light",
        include_plotlyjs: bool | str = True,
    ) -> str:
        """ポートフォリオ全体のドローダウン推移チャートを生成する。"""
        log.info("start 'generate_asset_drawdown_history_chart' method")
        if df.empty:
            return ""
        df_graph = df.copy()
        df_graph["date"] = pd.to_datetime(df_graph["date"], errors="coerce")
        for column in ["invest_amount", "valuation", "profit"]:
            df_graph[column] = pd.to_numeric(df_graph[column], errors="coerce")
        df_graph = df_graph.dropna(
            subset=["date", "invest_amount", "valuation", "profit"]
        ).sort_values("date")
        df_graph = df_graph.loc[
            df_graph["date"] <= pd.Timestamp(dt.date.today())
        ].reset_index(drop=True)
        if df_graph.empty:
            return ""
        df_graph["drawdown"], df_graph["drawdown_amount"] = (
            self._calculate_asset_drawdowns(df_graph)
        )

        values = df_graph["drawdown"].tolist()
        # Keep rebounds in the same event until drawdown returns to zero.
        underwater = df_graph["drawdown"] < 0
        drawdown_events = (~underwater).cumsum()
        drawdown_trough_positions = (
            df_graph.loc[underwater]
            .groupby(drawdown_events[underwater], sort=False)["drawdown"]
            .idxmin()
            .to_numpy()
        )
        trough_values = df_graph.iloc[drawdown_trough_positions][
            "drawdown"
        ].to_numpy()
        major_drawdown_positions = drawdown_trough_positions[
            (trough_values <= -0.05)
            & (drawdown_trough_positions < len(df_graph) - 1)
        ]
        major_drawdowns = df_graph.iloc[major_drawdown_positions]
        fig = go.Figure(
            go.Scatter(
                x=df_graph["date"],
                y=values,
                name="ドローダウン",
                legendgroup="drawdown_rate",
                mode="lines",
                line=dict(
                    width=2,
                    color="#bb3333" if theme == "dark" else "#cc4444",
                ),
                fill="tozeroy",
                fillcolor=(
                    "rgba(187, 51, 51, 0.25)"
                    if theme == "dark"
                    else "rgba(204, 68, 68, 0.18)"
                ),
                hovertemplate="<b>ドローダウン %{y:.2%}</b><extra></extra>",
                showlegend=True,
            )
        )
        fig.add_trace(
            go.Scatter(
                x=major_drawdowns["date"],
                y=major_drawdowns["drawdown"],
                legendgroup="drawdown_rate",
                text=major_drawdowns["drawdown"].map(
                    lambda value: f"{value:.2%}"
                ),
                mode="text",
                textposition="bottom center",
                textfont=dict(
                    size=11,
                    weight="bold",
                    color="#ffffff" if theme == "dark" else "#4b5563",
                ),
                hoverinfo="skip",
                showlegend=False,
            )
        )
        fig.add_trace(
            go.Scatter(
                x=df_graph["date"],
                y=df_graph["drawdown_amount"],
                yaxis="y2",
                name="金額ドローダウン",
                legendgroup="drawdown_amount",
                mode="lines",
                visible="legendonly",
                line=dict(
                    width=1.5,
                    color="#3b82f6" if theme == "dark" else "#2277bb",
                ),
                hovertemplate="金額ドローダウン: ¥%{y:,.0f}<extra></extra>",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=[df_graph["date"].iloc[-1]],
                y=[values[-1]],
                text=[f"{values[-1]:.2%}"],
                mode="text",
                textposition="top right",
                textfont=dict(
                    size=12,
                    weight="bold",
                    color="#ffffff" if theme == "dark" else "#4b5563",
                ),
                legendgroup="drawdown_rate",
                hoverinfo="skip",
                showlegend=False,
            ),
        )
        fig.add_hline(y=0, line_width=1, line_dash="dot", line_color="#888888")
        self._update_layout(fig, theme)
        latest_date = df_graph["date"].max()
        visible_amounts = df_graph.loc[
            df_graph["date"] >= latest_date - pd.DateOffset(months=6),
            "drawdown_amount",
        ]
        amount_min = min(float(visible_amounts.min()), 0.0)
        amount_max = max(float(visible_amounts.max()), 0.0)
        amount_margin = max(
            (amount_max - amount_min) * 0.2,
            max(abs(amount_min), abs(amount_max), 1.0) * 0.01,
        )
        fig.update_layout(
            title="資産ドローダウンの推移",
            hovermode="x unified",
            hoverdistance=1,
            dragmode="pan",
            yaxis2=dict(
                overlaying="y",
                side="right",
                range=[
                    amount_min - amount_margin,
                    amount_max + amount_margin,
                ],
                autorange=False,
                tickprefix="¥",
                tickformat=",",
                fixedrange=True,
            ),
            xaxis=dict(
                range=[
                    latest_date - pd.DateOffset(years=3),
                    latest_date + pd.DateOffset(years=1),
                ],
                fixedrange=False,
            ),
            margin=dict(l=10, r=65, t=50, b=0),
        )
        fig.update_layout(
            yaxis2=self._format_yaxis_ticks(fig, axis_name="yaxis2")
        )
        fig.update_layout(
            yaxis=dict(
                fixedrange=True,
                tickprefix="",
                tickformat=".1%",
            ),
        )
        graph_html = self._figure_to_html(
            fig,
            include_plotlyjs,
            config={"scrollZoom": True},
            autoscale_yaxis=True,
            clear_hover_on_leave=True,
        )
        log.info("end 'generate_asset_drawdown_history_chart' method")
        return graph_html
