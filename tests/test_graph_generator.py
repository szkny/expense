import unittest
from collections.abc import Callable
from typing import Any
from unittest.mock import Mock, patch

import pandas as pd
import plotly.graph_objects as go

from expense.core.graph_generator import GraphGenerator


def capture_chart_figure(
    generator: GraphGenerator,
    create_chart: Callable[..., str],
    data: pd.DataFrame,
) -> tuple[go.Figure, str, Mock]:
    figures: list[go.Figure] = []

    def render_figure(figure: go.Figure, *_args: Any, **_kwargs: Any) -> str:
        figures.append(figure)
        return "<div>chart</div>"

    with patch.object(
        generator, "_figure_to_html", side_effect=render_figure
    ) as render:
        chart_html = create_chart(data, include_plotlyjs=False)

    return figures[0], chart_html, render


class GraphGeneratorLayoutThemeTest(unittest.TestCase):
    def test_light_layout_matches_card_background(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        fig = go.Figure()

        generator._update_layout(fig, "light")

        self.assertEqual(fig.layout.paper_bgcolor, "#f1f5fb")
        self.assertEqual(fig.layout.plot_bgcolor, "#f1f5fb")

    def test_dark_layout_keeps_dark_background(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        fig = go.Figure()

        generator._update_layout(fig, "dark")

        self.assertEqual(fig.layout.paper_bgcolor, "#1f2937")
        self.assertEqual(fig.layout.plot_bgcolor, "#1f2937")


class GraphGeneratorMonthlyDataFrameTest(unittest.TestCase):
    def test_empty_input_returns_monthly_columns(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)

        monthly_df = generator.generate_monthly_df(pd.DataFrame())

        self.assertTrue(monthly_df.empty)
        self.assertEqual(
            list(monthly_df.columns),
            ["month", "expense_type", "expense_amount", "expense_memo"],
        )
        self.assertEqual(generator.generate_monthly_bar_chart(monthly_df), "")


class GraphGeneratorNoSpendScatterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.generator = GraphGenerator.__new__(GraphGenerator)
        self.generator.fixed_types = ["家賃"]
        self.generator.variable_types = ["食費"]
        self.generator.all_income_types = ["収入"]

    def test_scatter_views_are_ordered_by_absolute_correlation(self) -> None:
        current_month = pd.Timestamp.today().to_period("M")
        target_months = [current_month - offset for offset in range(5, 0, -1)]
        records: list[dict[str, object]] = []
        monthly_expenses = [20_000, 35_000, 55_000, 80_000, 120_000]
        variable_days = [1, 2, 3, 2, 4]
        previous_income = [250_000, 150_000, 300_000, 100_000, 400_000]

        for index, month in enumerate(target_months):
            records.append(
                {
                    "date": month.start_time + pd.Timedelta(days=1),
                    "expense_type": "家賃",
                    "expense_amount": monthly_expenses[index] // 2,
                }
            )
            variable_amount = monthly_expenses[index] // 2
            for day in range(variable_days[index]):
                records.append(
                    {
                        "date": month.start_time + pd.Timedelta(days=day + 2),
                        "expense_type": "食費",
                        "expense_amount": variable_amount
                        // variable_days[index],
                    }
                )
            records.append(
                {
                    "date": month.start_time - pd.Timedelta(days=1),
                    "expense_type": "収入",
                    "expense_amount": previous_income[index],
                }
            )

        df_records = pd.DataFrame(records)
        views = self.generator.get_no_spend_scatter_views_by_correlation(
            df_records
        )
        expected_correlations: dict[str, float] = {}
        for view in views:
            figures: list[go.Figure] = []

            def render_figure(
                figure: go.Figure, *_args: Any, **_kwargs: Any
            ) -> str:
                figures.append(figure)
                return "<div>chart</div>"

            with patch.object(
                self.generator, "_figure_to_html", side_effect=render_figure
            ):
                self.generator.generate_no_spend_scatter_chart(
                    df_records, view=view, include_plotlyjs=False
                )

            annotation = figures[0].layout.annotations[-1].text
            expected_correlations[view] = abs(
                float(annotation.rsplit("=", 1)[1].strip())
            )

        values = [expected_correlations[view] for view in views]
        self.assertEqual(values, sorted(values, reverse=True))

    def test_plots_completed_month_spending_against_no_spend_days(
        self,
    ) -> None:
        previous_month = pd.Timestamp.today().to_period("M") - 1
        older_month = previous_month - 1
        df = pd.DataFrame(
            {
                "date": [
                    older_month.start_time + pd.Timedelta(days=1),
                    older_month.start_time + pd.Timedelta(days=1),
                    older_month.start_time + pd.Timedelta(days=5),
                    older_month.start_time + pd.Timedelta(days=8),
                    previous_month.start_time + pd.Timedelta(days=2),
                    previous_month.start_time + pd.Timedelta(days=10),
                    pd.Timestamp.today(),
                ],
                "expense_type": [
                    "食費",
                    "家賃",
                    "食費",
                    "食費",
                    "食費",
                    "収入",
                    "食費",
                ],
                "expense_amount": [
                    10_000,
                    90_000,
                    20_000,
                    5_000,
                    30_000,
                    500_000,
                    7_000,
                ],
            }
        )
        figures: list[go.Figure] = []

        def render_figure(
            figure: go.Figure, *_args: Any, **_kwargs: Any
        ) -> str:
            figures.append(figure)
            return "<div>chart</div>"

        with patch.object(
            self.generator, "_figure_to_html", side_effect=render_figure
        ):
            graph_html = self.generator.generate_no_spend_scatter_chart(
                df, include_plotlyjs=False
            )

        fit_trace = figures[0].data[0]
        trace = figures[0].data[-1]
        self.assertEqual(
            list(trace.x),
            [older_month.days_in_month - 3, previous_month.days_in_month - 1],
        )
        self.assertEqual(list(figures[0].data[-1].y), [125_000, 30_000])
        self.assertEqual(
            list(trace.customdata),
            [
                f"{older_month.year}年{older_month.month}月",
                f"{previous_month.year}年{previous_month.month}月",
            ],
        )
        self.assertEqual(
            figures[0].layout.xaxis.title.text, "ノーマネーデー（日数）"
        )
        self.assertIsNone(figures[0].layout.title.text)
        self.assertFalse(figures[0].layout.showlegend)
        self.assertEqual(fit_trace.name, "線形フィット")
        self.assertIn("相関係数 r =", figures[0].layout.annotations[-1].text)
        self.assertEqual(figures[0].layout.yaxis.title.text, "月間支出額")
        self.assertEqual(figures[0].layout.yaxis.rangemode, "tozero")
        self.assertEqual(figures[0].layout.yaxis.tickvals[0], 0)
        self.assertEqual(figures[0].layout.yaxis.ticktext[0], "¥0")
        self.assertIn("¥2万", figures[0].layout.yaxis.ticktext)
        self.assertEqual(graph_html, "<div>chart</div>")

    def test_returns_empty_html_when_only_current_month_is_available(
        self,
    ) -> None:
        df = pd.DataFrame(
            {
                "date": [pd.Timestamp.today()],
                "expense_type": ["食費"],
                "expense_amount": [100],
            }
        )

        self.assertEqual(self.generator.generate_no_spend_scatter_chart(df), "")

    def test_plots_previous_month_income_against_monthly_expenses(
        self,
    ) -> None:
        current_month = pd.Timestamp.today().to_period("M")
        target_months = [current_month - 2, current_month - 1]
        df = pd.DataFrame(
            {
                "date": [
                    target_months[0].start_time + pd.Timedelta(days=2),
                    target_months[0].start_time - pd.Timedelta(days=1),
                    target_months[0].start_time + pd.Timedelta(days=5),
                    target_months[1].start_time + pd.Timedelta(days=3),
                    target_months[1].start_time - pd.Timedelta(days=1),
                    pd.Timestamp.today(),
                ],
                "expense_type": [
                    "食費",
                    "収入",
                    "家賃",
                    "食費",
                    "収入",
                    "収入",
                ],
                "expense_amount": [
                    20_000,
                    500_000,
                    100_000,
                    30_000,
                    400_000,
                    900_000,
                ],
            }
        )
        figures: list[go.Figure] = []

        def render_figure(
            figure: go.Figure, *_args: Any, **_kwargs: Any
        ) -> str:
            figures.append(figure)
            return "<div>chart</div>"

        with patch.object(
            self.generator, "_figure_to_html", side_effect=render_figure
        ):
            graph_html = self.generator.generate_no_spend_scatter_chart(
                df, view="previous_month_income", include_plotlyjs=False
            )

        trace = figures[0].data[-1]
        self.assertEqual(list(trace.x), [500_000, 400_000])
        self.assertEqual(list(trace.y), [120_000, 30_000])
        self.assertEqual(
            list(trace.customdata),
            [
                f"{target_month.year}年{target_month.month}月"
                for target_month in target_months
            ],
        )
        self.assertIsNone(figures[0].layout.title.text)
        self.assertEqual(figures[0].layout.xaxis.title.text, "前月収入")
        self.assertEqual(figures[0].data[0].name, "線形フィット")
        self.assertIn("相関係数 r =", figures[0].layout.annotations[-1].text)
        self.assertIn("¥10万", figures[0].layout.xaxis.ticktext)
        self.assertEqual(figures[0].layout.xaxis.rangemode, "tozero")
        self.assertEqual(figures[0].layout.yaxis.rangemode, "tozero")
        self.assertEqual(graph_html, "<div>chart</div>")

    def test_plots_variable_spending_days_and_average_daily_amount(
        self,
    ) -> None:
        current_month = pd.Timestamp.today().to_period("M")
        target_months = [
            current_month - 3,
            current_month - 2,
            current_month - 1,
        ]
        df = pd.DataFrame(
            {
                "date": [
                    target_months[0].start_time + pd.Timedelta(days=1),
                    target_months[1].start_time + pd.Timedelta(days=1),
                    target_months[1].start_time + pd.Timedelta(days=1),
                    target_months[1].start_time + pd.Timedelta(days=4),
                    target_months[2].start_time + pd.Timedelta(days=2),
                ],
                "expense_type": ["家賃", "食費", "家賃", "食費", "食費"],
                "expense_amount": [50_000, 20_000, 90_000, 10_000, 30_000],
            }
        )
        cases = [
            (
                "variable_spend_days",
                [0, 2, 1],
                [50_000, 120_000, 30_000],
                "変動費の支出日数",
                target_months,
            ),
            (
                "average_variable_spend_per_day",
                [15_000, 30_000],
                [120_000, 30_000],
                "変動費の支出日平均",
                target_months[1:],
            ),
        ]

        for view, x_values, y_values, x_title, months in cases:
            with self.subTest(view=view):
                figures: list[go.Figure] = []

                def render_figure(
                    figure: go.Figure, *_args: Any, **_kwargs: Any
                ) -> str:
                    figures.append(figure)
                    return "<div>chart</div>"

                with patch.object(
                    self.generator, "_figure_to_html", side_effect=render_figure
                ):
                    graph_html = self.generator.generate_no_spend_scatter_chart(
                        df, view=view, include_plotlyjs=False
                    )

                figure = figures[0]
                trace = figure.data[-1]
                self.assertEqual(list(trace.x), x_values)
                self.assertEqual(list(trace.y), y_values)
                self.assertEqual(
                    list(trace.customdata),
                    [f"{month.year}年{month.month}月" for month in months],
                )
                self.assertIsNone(figure.layout.title.text)
                self.assertEqual(figure.layout.xaxis.title.text, x_title)
                self.assertEqual(figure.data[0].name, "線形フィット")
                self.assertIn(
                    "相関係数 r =", figure.layout.annotations[-1].text
                )
                self.assertEqual(figure.layout.xaxis.rangemode, "tozero")
                self.assertEqual(figure.layout.yaxis.rangemode, "tozero")
                self.assertEqual(graph_html, "<div>chart</div>")


class GraphGeneratorMonthlyExpenseVarianceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.generator = GraphGenerator.__new__(GraphGenerator)
        self.generator.fixed_types = ["家賃"]
        self.generator.variable_types = ["食費"]

    def test_compares_selected_month_with_previous_twelve_month_average(
        self,
    ) -> None:
        current_month = pd.Timestamp.today().to_period("M")
        target_month = current_month - 1
        records: list[dict[str, object]] = []
        for offset in range(12, 0, -1):
            month = target_month - offset
            records.append(
                {
                    "date": month.start_time + pd.Timedelta(days=1),
                    "expense_type": "家賃",
                    "expense_amount": 5000,
                }
            )
            if offset > 6:
                records.append(
                    {
                        "date": month.start_time + pd.Timedelta(days=2),
                        "expense_type": "食費",
                        "expense_amount": 2000,
                    }
                )
        records.extend(
            [
                {
                    "date": target_month.start_time + pd.Timedelta(days=1),
                    "expense_type": "家賃",
                    "expense_amount": 4000,
                },
                {
                    "date": target_month.start_time + pd.Timedelta(days=2),
                    "expense_type": "食費",
                    "expense_amount": 2500,
                },
            ]
        )
        figures: list[go.Figure] = []

        def render_figure(
            figure: go.Figure, *_args: Any, **_kwargs: Any
        ) -> str:
            figures.append(figure)
            return "<div>chart</div>"

        with patch.object(
            self.generator, "_figure_to_html", side_effect=render_figure
        ):
            graph_html, available_months = (
                self.generator.generate_monthly_expense_variance_chart(
                    pd.DataFrame(records),
                    target_month=target_month.strftime("%Y-%m"),
                    include_plotlyjs=False,
                )
            )

        figure = figures[0]
        trace = figure.data[0]
        self.assertEqual(list(trace.y), ["食費", "家賃"])
        self.assertEqual(list(trace.x), [1500, -1000])
        self.assertEqual(
            [list(values) for values in trace.customdata],
            [
                [1000, 2500, 2500, "¥1,500"],
                [5000, 4000, 4000, "-¥1,000"],
            ],
        )
        self.assertIn(target_month.strftime("%Y-%m"), available_months)
        self.assertIn(current_month.strftime("%Y-%m"), available_months)
        self.assertIn("直前12か月平均", figure.layout.title.text)
        self.assertEqual(figure.layout.xaxis.title.text, "")
        self.assertEqual(figure.layout.yaxis.title.text, "")
        self.assertTrue(figure.layout.xaxis.zeroline)
        self.assertIn("-¥1,000", figure.layout.xaxis.ticktext)
        self.assertIn("+¥1,000", figure.layout.xaxis.ticktext)
        self.assertEqual(figure.layout.yaxis.type, "category")
        self.assertEqual(figure.layout.yaxis.tickprefix, "")
        self.assertEqual(figure.layout.yaxis.tickformat, "")
        self.assertEqual(trace.orientation, "h")
        self.assertTrue(figure.layout.xaxis.fixedrange)
        self.assertEqual(figure.layout.height, 460)
        self.assertEqual(figure.layout.margin.t, 90)
        self.assertEqual(figure.layout.title.y, 0.95)
        self.assertIn("%{customdata[3]}", trace.hovertemplate)
        self.assertIn("%{customdata[2]:,.0f}", trace.hovertemplate)
        self.assertEqual(graph_html, "<div>chart</div>")

    def test_allows_comparison_with_one_prior_month(self) -> None:
        current_month = pd.Timestamp.today().to_period("M")
        target_month = current_month - 1
        records = [
            {
                "date": (target_month - offset).start_time,
                "expense_type": "食費",
                "expense_amount": amount,
            }
            for offset, amount in ((1, 1000), (0, 2000))
        ]
        figures: list[go.Figure] = []

        def render_figure(
            figure: go.Figure, *_args: Any, **_kwargs: Any
        ) -> str:
            figures.append(figure)
            return "<div>chart</div>"

        with patch.object(
            self.generator, "_figure_to_html", side_effect=render_figure
        ):
            graph_html, available_months = (
                self.generator.generate_monthly_expense_variance_chart(
                    pd.DataFrame(records),
                    target_month=target_month.strftime("%Y-%m"),
                    include_plotlyjs=False,
                )
            )

        self.assertEqual(list(figures[0].data[0].x), [1000])
        self.assertEqual(
            [list(values) for values in figures[0].data[0].customdata],
            [[1000, 2000, 2000, "¥1,000"]],
        )
        self.assertEqual(
            available_months,
            [current_month.strftime("%Y-%m"), target_month.strftime("%Y-%m")],
        )
        self.assertEqual(graph_html, "<div>chart</div>")

    def test_projects_current_month_spending_to_month_end(self) -> None:
        today = pd.Timestamp.today().normalize()
        current_month = today.to_period("M")
        records = [
            {
                "date": (current_month - offset).start_time,
                "expense_type": "食費",
                "expense_amount": amount,
            }
            for offset, amount in ((2, 1000), (1, 3000))
        ]
        records.append(
            {
                "date": today,
                "expense_type": "食費",
                "expense_amount": today.day * 100,
            }
        )
        figures: list[go.Figure] = []

        def render_figure(
            figure: go.Figure, *_args: Any, **_kwargs: Any
        ) -> str:
            figures.append(figure)
            return "<div>chart</div>"

        with patch.object(
            self.generator, "_figure_to_html", side_effect=render_figure
        ):
            graph_html, available_months = (
                self.generator.generate_monthly_expense_variance_chart(
                    pd.DataFrame(records), include_plotlyjs=False
                )
            )

        figure = figures[0]
        trace = figure.data[0]
        projected = current_month.days_in_month * 100
        self.assertEqual(available_months[0], current_month.strftime("%Y-%m"))
        self.assertIn(
            f"{current_month.year}年{current_month.month}月",
            figure.layout.title.text,
        )
        self.assertNotIn("月末見込み", figure.layout.title.text)
        self.assertEqual(list(trace.x), [projected - 2000])
        self.assertEqual(
            [list(values) for values in trace.customdata],
            [[2000, today.day * 100, projected, f"¥{projected - 2000:,}"]],
        )
        self.assertIn("今月累計", trace.hovertemplate)
        self.assertIn("月末見込み", trace.hovertemplate)
        self.assertEqual(graph_html, "<div>chart</div>")

    def test_formats_large_axis_ticks_with_signed_man_units(self) -> None:
        current_month = pd.Timestamp.today().to_period("M")
        target_month = current_month - 1
        baseline_month = target_month - 1
        records = pd.DataFrame(
            {
                "date": [
                    baseline_month.start_time,
                    target_month.start_time,
                ],
                "expense_type": ["食費", "食費"],
                "expense_amount": [10_000, 210_000],
            }
        )
        figures: list[go.Figure] = []

        def render_figure(
            figure: go.Figure, *_args: Any, **_kwargs: Any
        ) -> str:
            figures.append(figure)
            return "<div>chart</div>"

        with patch.object(
            self.generator, "_figure_to_html", side_effect=render_figure
        ):
            self.generator.generate_monthly_expense_variance_chart(
                records,
                target_month=target_month.strftime("%Y-%m"),
                include_plotlyjs=False,
            )

        self.assertIn("-¥10万", figures[0].layout.xaxis.ticktext)
        self.assertIn("+¥10万", figures[0].layout.xaxis.ticktext)


class GraphGeneratorYAxisTicksTest(unittest.TestCase):
    def test_values_below_one_hundred_million_use_man_unit(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        figure = go.Figure()
        figure.update_layout(yaxis=dict(range=[0, 100_000_000]))

        settings = generator._format_yaxis_ticks(figure)

        self.assertIn("¥8,000万", settings["ticktext"])
        self.assertIn("¥1億", settings["ticktext"])
        self.assertNotIn("¥0.8億", settings["ticktext"])


class GraphGeneratorMonthlyReturnsTest(unittest.TestCase):
    def test_month_start_contributions_are_excluded(self) -> None:
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(
                    ["2024-01-31", "2024-02-29", "2024-03-31"]
                ),
                "invest_amount": [100, 110, 120],
                "valuation": [100, 121, 144.1],
            }
        )

        returns = GraphGenerator._calculate_monthly_returns(df)

        self.assertAlmostEqual(returns.iloc[0], 0.1)
        self.assertAlmostEqual(returns.iloc[1], 0.1)


class GraphGeneratorAssetProfitHistoryTest(unittest.TestCase):
    def test_generates_profit_history_with_positive_and_negative_values(
        self,
    ) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-01-31", "2026-02-28"]),
                "profit": [-100, 250],
                "invest_amount": [2_000, 2_000],
            }
        )

        figure, graph_html, render = capture_chart_figure(
            generator, generator.generate_asset_profit_history_chart, df
        )

        trace = figure.data[0]
        self.assertEqual(list(trace.y), [-100, 250])
        self.assertIn("含み益 +¥250", trace.hovertext[1])
        self.assertIn("損益率 +12.50%", trace.hovertext[1])
        self.assertIn("損益率 -5.00%", trace.hovertext[0])
        self.assertEqual(figure.layout.annotations[0].text, "+¥250")
        self.assertEqual(figure.layout.annotations[0].yshift, 8)
        self.assertEqual(list(figure.layout.yaxis.range), [-150, 300])
        self.assertTrue(figure.layout.yaxis.fixedrange)
        self.assertFalse(figure.layout.xaxis.fixedrange)
        self.assertEqual(figure.layout.dragmode, "pan")
        self.assertEqual(graph_html, "<div>chart</div>")
        self.assertTrue(render.call_args.kwargs["autoscale_yaxis"])
        self.assertTrue(render.call_args.kwargs["config"]["scrollZoom"])
        self.assertTrue(render.call_args.kwargs["clear_hover_on_leave"])

    def test_html_renderer_wraps_a_plotly_figure(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        figure = go.Figure(go.Scatter(x=[1], y=[2]))

        graph_html = generator._figure_to_html(figure, include_plotlyjs=False)

        self.assertIn("plotly-graph-div", graph_html)
        self.assertIn("user-select: none", graph_html)

    def test_returns_empty_html_for_empty_data(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)

        self.assertEqual(
            generator.generate_asset_profit_history_chart(pd.DataFrame()), ""
        )


class GraphGeneratorAssetMonthlyHistoryTest(unittest.TestCase):
    def test_enables_horizontal_zoom(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-01-31"]),
                "valuation": [2_500],
                "invest_amount": [2_000],
                "profit": [500],
                "roi": [25.0],
            }
        )

        figure, _, render = capture_chart_figure(
            generator, generator.generate_asset_monthly_history_chart, df
        )

        self.assertFalse(figure.layout.xaxis.fixedrange)
        self.assertTrue(figure.layout.yaxis.fixedrange)
        self.assertEqual(figure.layout.dragmode, "pan")
        self.assertTrue(render.call_args.kwargs["config"]["scrollZoom"])
        self.assertTrue(render.call_args.kwargs["clear_hover_on_leave"])


class GraphGeneratorAssetRecentlyHistoryTest(unittest.TestCase):
    def test_loads_all_records_with_one_month_initial_range(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        today = pd.Timestamp.today().normalize()
        start_date = today - pd.DateOffset(months=1)
        df = pd.DataFrame(
            {
                "date": [
                    today - pd.Timedelta(days=60),
                    start_date - pd.Timedelta(days=1),
                    start_date,
                    today - pd.Timedelta(days=1),
                    today,
                    today,
                    today + pd.Timedelta(days=1),
                ],
                "valuation": [50, 100, 200, 300, 350, 400, 500],
            }
        )

        figure, graph_html, render = capture_chart_figure(
            generator, generator.generate_asset_recently_history_chart, df
        )

        trace = figure.data[0]
        self.assertEqual(list(trace.y), [50, 100, 200, 300, 400])
        self.assertEqual(trace.mode, "lines+markers")
        self.assertEqual(trace.fill, "tozeroy")
        self.assertEqual(list(trace.marker.size), [4, 4, 4, 4, 9])
        self.assertEqual(
            trace.hovertemplate,
            "評価額 ¥%{y:,.0f}<br>%{customdata[0]}<extra></extra>",
        )
        self.assertEqual(
            pd.Timestamp(figure.layout.xaxis.range[0]),
            start_date,
        )
        self.assertEqual(pd.Timestamp(figure.layout.xaxis.range[1]), today)
        self.assertEqual(figure.layout.xaxis.type, "date")
        self.assertIsNone(figure.layout.xaxis.tickformat)
        self.assertEqual(figure.layout.height, 390)
        self.assertIsNone(figure.layout.title.text)
        self.assertEqual(list(figure.layout.yaxis.range), [160, 440])
        self.assertFalse(figure.layout.yaxis.autorange)
        self.assertFalse(figure.layout.xaxis.fixedrange)
        self.assertEqual(figure.layout.dragmode, "pan")
        self.assertTrue(render.call_args.kwargs["autoscale_yaxis"])
        self.assertTrue(render.call_args.kwargs["clear_hover_on_leave"])
        self.assertEqual(graph_html, "<div>chart</div>")

    def test_shows_weekly_and_monthly_amount_and_percentage_changes(
        self,
    ) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        today = pd.Timestamp.today().normalize()
        month_ago = today - pd.DateOffset(months=1)
        week_ago = today - pd.Timedelta(days=7)
        df = pd.DataFrame(
            {
                "date": [
                    month_ago - pd.Timedelta(days=1),
                    month_ago,
                    week_ago - pd.Timedelta(days=1),
                    today,
                ],
                "valuation": [10_000, 12_000, 14_000, 18_000],
            }
        )

        figure, _, _ = capture_chart_figure(
            generator, generator.generate_asset_recently_history_chart, df
        )

        self.assertEqual(
            list(figure.data[0].customdata[-1]),
            ["前週比: +¥4,000 (+28.6%)<br>前月比: +¥6,000 (+50.0%)"],
        )

    def test_constant_values_get_a_nonzero_y_axis_range(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        today = pd.Timestamp.today().normalize()
        df = pd.DataFrame({"date": [today], "valuation": [100]})

        figure, _, _ = capture_chart_figure(
            generator, generator.generate_asset_recently_history_chart, df
        )

        self.assertEqual(list(figure.layout.yaxis.range), [99, 101])
        self.assertEqual(
            list(figure.data[0].customdata[-1]),
            ["前週比: -<br>前月比: -"],
        )

    def test_returns_empty_html_when_no_recent_records(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        df = pd.DataFrame(
            {
                "date": [
                    pd.Timestamp.today().normalize()
                    - pd.DateOffset(months=1)
                    - pd.Timedelta(days=1)
                ],
                "valuation": [100],
            }
        )

        self.assertEqual(
            generator.generate_asset_recently_history_chart(df), ""
        )


class GraphGeneratorAssetDrawdownTest(unittest.TestCase):
    def test_drawdown_uses_the_highest_profit_point_as_the_peak(self) -> None:
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(
                    ["2026-01-01", "2026-01-02", "2026-01-03"]
                ),
                "invest_amount": [100, 100, 120],
                "valuation": [110, 130, 125],
                "profit": [10, 30, 5],
            }
        )

        drawdown = GraphGenerator._calculate_asset_drawdown(df)

        self.assertEqual(drawdown.iloc[0], 0)
        self.assertEqual(drawdown.iloc[1], 0)
        self.assertAlmostEqual(drawdown.iloc[2], -25 / 130)

    def test_generates_drawdown_history_chart(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-01-01", "2026-01-02"]),
                "invest_amount": [100, 100],
                "valuation": [110, 100],
                "profit": [10, 0],
            }
        )

        figure, graph_html, render = capture_chart_figure(
            generator, generator.generate_asset_drawdown_history_chart, df
        )

        trace = figure.data[0]
        self.assertEqual(trace.y[0], 0.0)
        self.assertAlmostEqual(trace.y[1], -1 / 11)
        self.assertIsNone(trace.customdata)
        self.assertEqual(
            trace.hovertemplate, "<b>ドローダウン %{y:.2%}</b><extra></extra>"
        )
        self.assertTrue(trace.showlegend)
        self.assertEqual(trace.legendgroup, "drawdown_rate")
        self.assertEqual(trace.mode, "lines")
        labels_trace = figure.data[1]
        self.assertEqual(labels_trace.legendgroup, trace.legendgroup)
        amount_trace = figure.data[2]
        self.assertEqual(amount_trace.name, "金額ドローダウン")
        self.assertEqual(amount_trace.yaxis, "y2")
        self.assertEqual(amount_trace.visible, "legendonly")
        self.assertEqual(list(amount_trace.y), [0.0, -10.0])
        self.assertEqual(figure.layout.yaxis.tickformat, ".1%")
        self.assertEqual(figure.layout.yaxis.tickprefix, "")
        self.assertEqual(figure.layout.yaxis2.side, "right")
        self.assertEqual(figure.layout.yaxis2.tickprefix, "¥")
        self.assertFalse(figure.layout.yaxis2.title.text)
        latest_label_trace = figure.data[3]
        self.assertEqual(latest_label_trace.text, ("-9.09%",))
        self.assertEqual(latest_label_trace.legendgroup, trace.legendgroup)
        self.assertFalse(latest_label_trace.showlegend)
        self.assertEqual(figure.data[1].mode, "text")
        self.assertEqual(list(figure.data[1].text), [])
        self.assertEqual(figure.data[1].textposition, "bottom center")
        self.assertEqual(figure.layout.dragmode, "pan")
        self.assertTrue(render.call_args.kwargs["config"]["scrollZoom"])
        self.assertTrue(render.call_args.kwargs["clear_hover_on_leave"])
        self.assertEqual(graph_html, "<div>chart</div>")

    def test_formats_negative_amount_axis_ticks_in_man_units(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-10-01", "2026-10-02"]),
                "invest_amount": [1_000_000, 1_000_000],
                "valuation": [2_000_000, 500_000],
                "profit": [1_000_000, -500_000],
            }
        )

        figure, _, _ = capture_chart_figure(
            generator, generator.generate_asset_drawdown_history_chart, df
        )

        self.assertIn("-¥150万", figure.layout.yaxis2.ticktext)

    def test_labels_deepest_drawdown_in_each_significant_decline(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        df = pd.DataFrame(
            {
                "date": pd.date_range("2026-01-01", periods=8),
                "invest_amount": [100] * 8,
                "valuation": [200, 180, 198, 170, 200, 220, 198, 220],
                "profit": [100, 80, 98, 70, 100, 120, 98, 120],
            }
        )

        figure, _, _ = capture_chart_figure(
            generator, generator.generate_asset_drawdown_history_chart, df
        )

        labels = figure.data[1]
        self.assertEqual(list(labels.text), ["-15.00%", "-10.00%"])
        self.assertEqual(
            pd.to_datetime(list(labels.x)).tolist(),
            [pd.Timestamp("2026-01-04"), pd.Timestamp("2026-01-07")],
        )

    def test_initial_x_axis_range_spans_three_years_before_and_one_after(
        self,
    ) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(["2023-01-01", "2026-01-01"]),
                "invest_amount": [100, 100],
                "valuation": [110, 100],
                "profit": [10, 0],
            }
        )

        figure, _, _ = capture_chart_figure(
            generator, generator.generate_asset_drawdown_history_chart, df
        )

        self.assertEqual(
            pd.Timestamp(figure.layout.xaxis.range[0]),
            pd.Timestamp("2023-01-01"),
        )
        self.assertEqual(
            pd.Timestamp(figure.layout.xaxis.range[1]),
            pd.Timestamp("2027-01-01"),
        )

    def test_ignores_future_rows_from_sheet_formulas(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        future_date = pd.Timestamp.today().normalize() + pd.Timedelta(days=1)
        df = pd.DataFrame(
            {
                "date": [pd.Timestamp("2026-01-01"), future_date],
                "invest_amount": [100, 200],
                "valuation": [110, 150],
                "profit": [10, -50],
            }
        )

        figure, _, _ = capture_chart_figure(
            generator, generator.generate_asset_drawdown_history_chart, df
        )

        plotted_dates = pd.to_datetime(list(figure.data[0].x))
        self.assertNotIn(future_date, plotted_dates)


class GraphGeneratorForecastTest(unittest.TestCase):
    def test_recent_daily_records_have_more_weight(self) -> None:
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(["2024-01-01", "2026-01-01"]),
                "income": [100, 200],
                "expense": [0, 0],
            }
        )

        income_rate, expense_rate = (
            GraphGenerator._calculate_weighted_daily_rates(
                df, pd.Timestamp("2026-01-01")
            )
        )

        unweighted_rate = 300 / len(pd.date_range("2024-01-01", "2026-01-01"))
        self.assertGreater(income_rate, unweighted_rate)
        self.assertEqual(expense_rate, 0)

    def test_monthly_forecast_ignores_partial_current_month(self) -> None:
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(
                    ["2026-01-25", "2026-02-25", "2026-03-01"]
                ),
                "income": [300_000, 310_000, 999_999],
                "expense": [100_000, 110_000, 1],
            }
        )

        income_total, expense_total = (
            GraphGenerator._calculate_weighted_monthly_totals(
                df, pd.Timestamp("2026-03-15")
            )
        )

        self.assertAlmostEqual(income_total, 305_594, delta=1)
        self.assertAlmostEqual(expense_total, 105_594, delta=1)


class GraphGeneratorDailyChartTest(unittest.TestCase):
    def test_months_include_months_with_only_fixed_expenses(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        generator.variable_types = ["食費"]
        current_month = pd.Timestamp.today().strftime("%Y-%m")
        df = pd.DataFrame(
            {
                "date": pd.to_datetime([f"{current_month}-01"]),
                "expense_type": ["家賃"],
                "expense_amount": [100_000],
            }
        )

        graph_html, available_months = generator.generate_daily_chart(
            df, target_month=current_month, include_plotlyjs=False
        )

        self.assertEqual(graph_html, "")
        self.assertEqual(available_months, [current_month])

    def test_defaults_to_current_month_when_latest_records_are_older(
        self,
    ) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        generator.variable_types = ["食費"]
        generator.expense_types = ["食費"]
        generator.graph_color = {}
        today = pd.Timestamp.today().normalize()
        current_month = today.strftime("%Y-%m")
        previous_month = today.to_period("M") - 1
        df = pd.DataFrame(
            {
                "date": [previous_month.start_time + pd.Timedelta(days=5)],
                "expense_type": ["食費"],
                "expense_amount": [1_000],
                "expense_memo": [""],
            }
        )

        graph_html, available_months = generator.generate_daily_chart(
            df, include_plotlyjs=False
        )

        self.assertEqual(graph_html, "")
        self.assertEqual(available_months[0], current_month)
        self.assertIn(previous_month.strftime("%Y-%m"), available_months)


class GraphGeneratorPieChartTest(unittest.TestCase):
    def setUp(self) -> None:
        self.generator = GraphGenerator.__new__(GraphGenerator)
        self.generator.fixed_types = []
        self.generator.variable_types = ["食費", "家賃"]
        self.generator.expense_types = ["食費", "家賃"]
        self.generator.graph_color = {}

    def test_title_formats_period_month_without_strftime_directive(
        self,
    ) -> None:
        df = pd.DataFrame(
            {
                "month": ["2026-10"],
                "expense_type": ["食費"],
                "expense_amount": [1_200],
                "expense_memo": ["昼食"],
            }
        )
        df_records = pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-10-05"]),
                "expense_type": ["食費"],
                "expense_amount": [1_200],
            }
        )

        figure, _, _ = capture_chart_figure(
            self.generator,
            lambda data, include_plotlyjs=False: self.generator.generate_pie_chart(
                data,
                df_records,
                target_month="2026-10",
                include_plotlyjs=include_plotlyjs,
            )[
                0
            ],
            df,
        )

        self.assertEqual(figure.layout.title.text, "支出内訳（2026年10月）")

    def test_monthly_average_excludes_current_month_and_uses_calendar_span(
        self,
    ) -> None:
        current_period = pd.Timestamp.today().to_period("M")
        first_period = current_period - 3
        previous_period = current_period - 1
        dates = [
            first_period.start_time + pd.Timedelta(days=4),
            previous_period.start_time + pd.Timedelta(days=4),
            previous_period.start_time + pd.Timedelta(days=5),
            current_period.start_time + pd.Timedelta(days=1),
        ]
        df_records = pd.DataFrame(
            {
                "date": dates,
                "expense_type": ["食費", "食費", "家賃", "食費"],
                "expense_amount": [300, 600, 300, 9_999],
            }
        )
        df = pd.DataFrame(
            {
                "month": [current_period.strftime("%Y-%m")],
                "expense_type": ["食費"],
                "expense_amount": [9_999],
                "expense_memo": ["今月"],
            }
        )

        figure, _, _ = capture_chart_figure(
            self.generator,
            lambda data, include_plotlyjs=False: self.generator.generate_pie_chart(
                data,
                df_records,
                target_month="average",
                include_plotlyjs=include_plotlyjs,
            )[
                0
            ],
            df,
        )

        self.assertEqual(
            dict(zip(figure.data[0].labels, figure.data[0].values)),
            {"食費": 300, "家賃": 100},
        )
        self.assertEqual(
            figure.layout.title.text,
            (
                f"支出内訳（{first_period.year}年"
                f"{first_period.month}月〜{previous_period.year}年"
                f"{previous_period.month}月）"
            ),
        )
        self.assertIn("(3か月)", figure.layout.annotations[0].text)

    def test_monthly_average_option_is_hidden_with_only_one_completed_month(
        self,
    ) -> None:
        current_period = pd.Timestamp.today().to_period("M")
        previous_period = current_period - 1
        df_records = pd.DataFrame(
            {
                "date": [
                    previous_period.start_time + pd.Timedelta(days=4),
                    current_period.start_time + pd.Timedelta(days=1),
                ],
                "expense_type": ["食費", "食費"],
                "expense_amount": [300, 400],
            }
        )
        df = pd.DataFrame(
            {
                "month": [previous_period.strftime("%Y-%m")],
                "expense_type": ["食費"],
                "expense_amount": [300],
                "expense_memo": [""],
            }
        )

        _, available_months = self.generator.generate_pie_chart(
            df, df_records, include_plotlyjs=False
        )

        self.assertNotIn("average", available_months)

    def test_monthly_average_is_limited_to_the_latest_twelve_months(
        self,
    ) -> None:
        current_period = pd.Timestamp.today().to_period("M")
        first_included_period = current_period - 12
        previous_period = current_period - 1
        old_period = current_period - 15
        df_records = pd.DataFrame(
            {
                "date": [
                    old_period.start_time + pd.Timedelta(days=2),
                    first_included_period.start_time + pd.Timedelta(days=2),
                    previous_period.start_time + pd.Timedelta(days=2),
                    current_period.start_time + pd.Timedelta(days=2),
                ],
                "expense_type": ["食費"] * 4,
                "expense_amount": [900_000, 1_200, 1_200, 900_000],
            }
        )
        df = pd.DataFrame(
            {
                "month": [current_period.strftime("%Y-%m")],
                "expense_type": ["食費"],
                "expense_amount": [900_000],
                "expense_memo": ["今月"],
            }
        )

        figure, _, _ = capture_chart_figure(
            self.generator,
            lambda data, include_plotlyjs=False: self.generator.generate_pie_chart(
                data,
                df_records,
                target_month="average",
                include_plotlyjs=include_plotlyjs,
            )[
                0
            ],
            df,
        )

        self.assertEqual(list(figure.data[0].values), [200])
        self.assertEqual(
            figure.layout.title.text,
            (
                f"支出内訳（{first_included_period.year}年"
                f"{first_included_period.month}月〜{previous_period.year}年"
                f"{previous_period.month}月）"
            ),
        )
        self.assertIn("(12か月)", figure.layout.annotations[0].text)


class GraphGeneratorSavingsRateTest(unittest.TestCase):
    def test_savings_rate_is_cash_flow_as_percentage_of_income(self) -> None:
        self.assertEqual(GraphGenerator._format_savings_rate(30, 100), "30.0%")
        self.assertEqual(
            GraphGenerator._format_savings_rate(-30, 100), "-30.0%"
        )

    def test_savings_rate_is_dash_when_income_is_zero(self) -> None:
        self.assertEqual(GraphGenerator._format_savings_rate(30, 0), "-")


class GraphGeneratorAnnualFiscalReportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.generator = GraphGenerator.__new__(GraphGenerator)
        self.generator.all_income_types = ["給与"]
        self.generator.forecast_income_types = ["給与"]
        self.generator.fixed_types = ["家賃"]
        self.generator.variable_types = ["食費"]
        self.generator.graph_color = {}

    def test_hover_text_includes_monthly_actual_and_forecast_amounts(
        self,
    ) -> None:
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(
                    ["2024-04-01", "2024-04-02", "2024-11-01", "2024-11-02"]
                ),
                "expense_type": ["給与", "家賃", "給与", "家賃"],
                "expense_amount": [300_000, 100_000, 60_000, 40_000],
            }
        )

        with patch("expense.core.graph_generator.dt") as mock_datetime:
            mock_datetime.date.today.return_value = pd.Timestamp(
                "2024-11-15"
            ).date()
            figure, _, _ = capture_chart_figure(
                self.generator,
                lambda data, include_plotlyjs=False: self.generator.generate_annual_fiscal_report_chart(
                    data,
                    target_year="2024",
                    include_plotlyjs=include_plotlyjs,
                )[
                    0
                ],
                df,
            )

        actual_hover = figure.data[0].hovertemplate
        self.assertIn("実績: +¥360,000<br>(¥45,000/月)", actual_hover[0])
        self.assertIn("実績: -¥140,000<br>(-¥17,500/月)", actual_hover[1])
        self.assertIn("実績: +¥220,000", actual_hover[2])
        self.assertIn("<br>(¥27,500/月)", actual_hover[2])

        forecast_hover = figure.data[1].hovertemplate
        self.assertIn("年間予測:", forecast_hover[0])
        self.assertIn("残り予測:", forecast_hover[0])
        self.assertIn("<br>(¥", forecast_hover[0])
        self.assertIn("<br>(-¥", forecast_hover[1])
        self.assertIn("<br>(¥", forecast_hover[2])


class GraphGeneratorAnnualFiscalSankeyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.generator = GraphGenerator.__new__(GraphGenerator)
        self.generator.income_types = ["給与", "雑所得"]
        self.generator.all_income_types = ["給与", "雑所得", "賞与"]
        self.generator.fixed_types = ["家賃"]
        self.generator.variable_types = ["食費", "交通費"]
        self.generator.graph_color = {"家賃": "#8844aa", "食費": "#22aa66"}

    def test_builds_fiscal_year_flows_and_savings(self) -> None:
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(
                    [
                        "2024-03-31",
                        "2024-04-01",
                        "2024-04-02",
                        "2025-03-31",
                        "2025-04-01",
                    ]
                ),
                "expense_type": ["給与", "給与", "食費", "賞与", "家賃"],
                "expense_amount": [90_000, 300_000, 100_000, 50_000, 70_000],
            }
        )

        figure, graph_html, _ = capture_chart_figure(
            self.generator,
            lambda data, include_plotlyjs=False: self.generator.generate_annual_fiscal_sankey_chart(
                data, target_year="2024", include_plotlyjs=include_plotlyjs
            )[
                0
            ],
            df,
        )

        sankey = figure.data[0]
        self.assertEqual(figure.layout.title.text, "2024年度の収支内訳")
        self.assertEqual(
            list(sankey.node.label),
            [
                "収入<br>¥350,000 (100.0%)",
                "食費<br>¥100,000 (28.6%)",
                "ｷｬｯｼｭﾌﾛｰ<br>¥250,000 (71.4%)",
            ],
        )
        self.assertEqual(list(sankey.link.source), [0, 0])
        self.assertEqual(list(sankey.link.target), [1, 2])
        self.assertEqual(list(sankey.link.value), [100_000, 250_000])
        self.assertEqual(
            list(sankey.link.customdata), [100_000 / 12, 250_000 / 12]
        )
        self.assertIn(
            "%{target.label}<br>(¥%{customdata:,.0f}/月)",
            sankey.link.hovertemplate,
        )
        self.assertEqual(graph_html, "<div>chart</div>")

    def test_excludes_current_month_without_salary_record(
        self,
    ) -> None:
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(
                    [
                        "2024-04-01",
                        "2024-04-02",
                        "2024-11-01",
                        "2024-11-16",
                    ]
                ),
                "expense_type": ["給与", "食費", "雑所得", "食費"],
                "expense_amount": [120_000, 80_000, 120_000, 500_000],
            }
        )

        with patch("expense.core.graph_generator.dt") as mock_datetime:
            mock_datetime.date.today.return_value = pd.Timestamp(
                "2024-11-15"
            ).date()
            figure, _, _ = capture_chart_figure(
                self.generator,
                lambda data, include_plotlyjs=False: self.generator.generate_annual_fiscal_sankey_chart(
                    data,
                    target_year="2024",
                    include_plotlyjs=include_plotlyjs,
                )[
                    0
                ],
                df,
            )

        self.assertEqual(list(figure.data[0].link.value), [80_000, 160_000])
        self.assertEqual(
            list(figure.data[0].link.customdata),
            [80_000 / 7, 160_000 / 7],
        )

    def test_includes_current_month_with_salary_record(self) -> None:
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(
                    ["2024-04-01", "2024-04-02", "2024-11-01"]
                ),
                "expense_type": ["給与", "食費", "給与"],
                "expense_amount": [120_000, 80_000, 120_000],
            }
        )

        with patch("expense.core.graph_generator.dt") as mock_datetime:
            mock_datetime.date.today.return_value = pd.Timestamp(
                "2024-11-15"
            ).date()
            figure, _, _ = capture_chart_figure(
                self.generator,
                lambda data, include_plotlyjs=False: self.generator.generate_annual_fiscal_sankey_chart(
                    data,
                    target_year="2024",
                    include_plotlyjs=include_plotlyjs,
                )[
                    0
                ],
                df,
            )

        self.assertEqual(list(figure.data[0].link.customdata), [10_000, 20_000])

    def test_represents_deficit_as_income_external_to_recorded_income(
        self,
    ) -> None:
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(
                    ["2024-04-01", "2024-04-02", "2024-04-03"]
                ),
                "expense_type": ["給与", "食費", "交通費"],
                "expense_amount": [100, 180, 20],
            }
        )

        figure, _, _ = capture_chart_figure(
            self.generator,
            lambda data, include_plotlyjs=False: self.generator.generate_annual_fiscal_sankey_chart(
                data, target_year="2024", include_plotlyjs=include_plotlyjs
            )[
                0
            ],
            df,
        )

        sankey = figure.data[0]
        self.assertEqual(
            list(sankey.node.label),
            [
                "収入<br>¥100 (100.0%)",
                "収入外・不足分<br>¥100 (100.0%)",
                "食費<br>¥180 (180.0%)",
                "交通費<br>¥20 (20.0%)",
            ],
        )
        self.assertEqual(list(sankey.link.source), [0, 1, 0, 1])
        self.assertEqual(list(sankey.link.target), [2, 2, 3, 3])
        self.assertEqual(list(sankey.link.value), [90, 90, 10, 10])
        self.assertEqual(
            list(sankey.link.customdata), [15, 15, 20 / 12, 20 / 12]
        )
        self.assertEqual(sum(sankey.link.value), 200)

    def test_expense_only_year_has_no_zero_income_source(self) -> None:
        df = pd.DataFrame(
            {
                "date": [pd.Timestamp("2024-04-01")],
                "expense_type": ["食費"],
                "expense_amount": [50_000],
            }
        )

        figure, _, _ = capture_chart_figure(
            self.generator,
            lambda data, include_plotlyjs=False: self.generator.generate_annual_fiscal_sankey_chart(
                data, target_year="2024", include_plotlyjs=include_plotlyjs
            )[
                0
            ],
            df,
        )

        sankey = figure.data[0]
        self.assertEqual(
            list(sankey.node.label),
            [
                "収入外・不足分<br>¥50,000 (100.0%)",
                "食費<br>¥50,000 (100.0%)",
            ],
        )
        self.assertEqual(list(sankey.link.source), [0])
        self.assertEqual(list(sankey.link.target), [1])
        self.assertEqual(list(sankey.link.value), [50_000])

    def test_returns_empty_html_for_empty_or_unrecognized_data(self) -> None:
        self.assertEqual(
            self.generator.generate_annual_fiscal_sankey_chart(pd.DataFrame()),
            ("", []),
        )
        self.assertEqual(
            self.generator.generate_annual_fiscal_sankey_chart(
                pd.DataFrame(
                    {
                        "date": ["2024-04-01"],
                        "expense_type": ["対象外"],
                        "expense_amount": [100],
                    }
                )
            ),
            ("", []),
        )


class GraphGeneratorIncomeHoverTest(unittest.TestCase):
    def test_income_hover_summary_contains_type_amount_and_memo(self) -> None:
        df_income = pd.DataFrame(
            {
                "month": pd.to_datetime(["2026-01-01", "2026-01-01"]),
                "expense_type": ["給与", "副業"],
                "expense_amount": [300_000, 50_000],
                "expense_memo": ["<br>本業", "<br>記事"],
            }
        )

        summary = GraphGenerator._create_income_hover_summary(df_income)
        mapped_summary: pd.Series[Any] = pd.Series(
            pd.to_datetime(["2026-01-01"])
        ).map(summary)

        self.assertEqual(
            summary.iloc[0],
            "<br>-----<br>■ 給与: ¥300,000<br>本業"
            "<br>■ 副業: ¥50,000<br>記事",
        )
        self.assertFalse(mapped_summary.isna().any())


class GraphGeneratorFiscalAssetHistoryChartTest(unittest.TestCase):
    def test_uses_unified_hover_for_each_date(self) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        generator.fixed_types = []
        generator.variable_types = ["食費"]
        generator.all_income_types = ["給与"]
        generator.forecast_income_types = ["給与"]
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(["2024-04-01", "2024-04-02"]),
                "expense_type": ["給与", "食費"],
                "expense_amount": [200_000, 1_000],
            }
        )

        figure, _, _ = capture_chart_figure(
            generator,
            lambda data, include_plotlyjs=False: (
                generator.generate_fiscal_asset_history_chart(
                    data, target_year="2024", include_plotlyjs=include_plotlyjs
                )[0]
            ),
            df,
        )

        self.assertEqual(figure.layout.hovermode, "x unified")
        self.assertEqual(figure.layout.hoverdistance, 1)


class GraphGeneratorFiscalForecastTest(unittest.TestCase):
    def test_forecast_starts_after_irregular_income_in_actual_balance(
        self,
    ) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        daily = pd.DataFrame(
            {
                "income": [1_000_000],
                "expense": [300_000],
                "income_cumulative": [1_000_000],
                "expense_cumulative": [300_000],
                "balance": [700_000],
                "cash_flow": [700_000],
            },
            index=pd.to_datetime(["2026-08-31"]),
        )
        df_history = pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-08-01", "2026-08-31"]),
                "income": [300_000, 700_000],
                "forecast_income": [300_000, 0],
                "expense": [0, 300_000],
            }
        )

        figure = go.Figure()
        forecast = generator._add_fiscal_forecast_traces(
            figure,
            daily,
            df_history,
            pd.Timestamp("2026-08-31"),
            pd.Timestamp("2026-09-02"),
            ["#111111", "#222222", "#333333"],
        )

        self.assertEqual(forecast[0][0], 1_000_000 + 300_000)
        self.assertEqual(
            list(figure.data[0].x),
            [
                pd.Timestamp("2026-08-31"),
                pd.Timestamp("2026-09-01"),
                pd.Timestamp("2026-09-02"),
            ],
        )
        self.assertEqual(
            list(figure.data[0].y), [1_000_000, 1_300_000, 1_300_000]
        )

    def test_income_forecast_does_not_decrease_after_large_actual_income(
        self,
    ) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        daily = pd.DataFrame(
            {
                "income": [1_000_000],
                "expense": [0],
                "income_cumulative": [1_000_000],
                "expense_cumulative": [0],
                "balance": [1_000_000],
                "cash_flow": [1_000_000],
            },
            index=pd.to_datetime(["2026-08-15"]),
        )
        df_history = pd.DataFrame(
            {
                "date": pd.to_datetime(
                    ["2026-07-15", "2026-08-01", "2026-08-15"]
                ),
                "income": [100, 300_000, 700_000],
                "forecast_income": [100, 300_000, 700_000],
                "expense": [0, 0, 0],
            }
        )

        figure = go.Figure()
        forecast = generator._add_fiscal_forecast_traces(
            figure,
            daily,
            df_history,
            pd.Timestamp("2026-08-15"),
            pd.Timestamp("2026-08-17"),
            ["#111111", "#222222", "#333333"],
        )

        self.assertEqual(list(forecast[0]), [1_000_000, 1_000_000])

    def test_expense_forecast_does_not_decrease_after_large_actual_expense(
        self,
    ) -> None:
        generator = GraphGenerator.__new__(GraphGenerator)
        daily = pd.DataFrame(
            {
                "income": [0],
                "expense": [1_000_000],
                "income_cumulative": [0],
                "expense_cumulative": [1_000_000],
                "balance": [-1_000_000],
                "cash_flow": [-1_000_000],
            },
            index=pd.to_datetime(["2026-08-15"]),
        )
        df_history = pd.DataFrame(
            {
                "date": pd.to_datetime(
                    ["2026-07-15", "2026-08-01", "2026-08-15"]
                ),
                "income": [0, 0, 0],
                "forecast_income": [0, 0, 0],
                "expense": [100, 300_000, 700_000],
            }
        )

        forecast = generator._add_fiscal_forecast_traces(
            go.Figure(),
            daily,
            df_history,
            pd.Timestamp("2026-08-15"),
            pd.Timestamp("2026-08-17"),
            ["#111111", "#222222", "#333333"],
        )

        self.assertEqual(list(forecast[1]), [1_000_000, 1_000_000])
