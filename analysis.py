"""
Olist Brazilian E-Commerce Sales & Customer Retention Analysis.

Loads Kaggle Olist CSV files from data/ into an in-memory SQLite database,
executes the SQL queries in queries.sql, builds customer segments, monthly
cohort retention tables, and first-delivery vs. retention comparisons, and
writes CSV outputs and matplotlib charts to output/.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sqlite3
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd


REQUIRED_TABLES = {
    "olist_orders_dataset": "olist_orders_dataset.csv",
    "olist_order_items_dataset": "olist_order_items_dataset.csv",
    "olist_customers_dataset": "olist_customers_dataset.csv",
    "olist_order_reviews_dataset": "olist_order_reviews_dataset.csv",
    "olist_products_dataset": "olist_products_dataset.csv",
    "product_category_name_translation": "product_category_name_translation.csv",
}


def load_named_queries(sql_path: Path) -> dict[str, str]:
    """Parse '-- name: <query_name>' blocks from a .sql file."""
    queries: dict[str, str] = {}
    current_name: str | None = None
    buffer: list[str] = []

    for line in sql_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("-- name:"):
            if current_name is not None:
                queries[current_name] = "\n".join(buffer).strip()
            current_name = stripped.split(":", 1)[1].strip()
            buffer = []
        elif current_name is not None:
            buffer.append(line)

    if current_name is not None:
        queries[current_name] = "\n".join(buffer).strip()

    return queries


def check_data_files(data_dir: Path) -> list[str]:
    """Return list of missing required CSV filenames in data_dir."""
    return [
        filename
        for filename in REQUIRED_TABLES.values()
        if not (data_dir / filename).is_file()
    ]


def load_csvs_to_sqlite(data_dir: Path) -> sqlite3.Connection:
    """Load required Olist CSVs into an in-memory SQLite database with indexes."""
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA temp_store = MEMORY;")
    for table_name, filename in REQUIRED_TABLES.items():
        df = pd.read_csv(data_dir / filename, low_memory=False)
        df.to_sql(table_name, conn, if_exists="replace", index=False)

    indexes = [
        "CREATE INDEX idx_orders_order_id ON olist_orders_dataset(order_id);",
        "CREATE INDEX idx_orders_customer_id ON olist_orders_dataset(customer_id);",
        "CREATE INDEX idx_items_order_id ON olist_order_items_dataset(order_id);",
        "CREATE INDEX idx_reviews_order_id ON olist_order_reviews_dataset(order_id);",
        "CREATE INDEX idx_customers_customer_id ON olist_customers_dataset(customer_id);",
        "CREATE INDEX idx_products_product_id ON olist_products_dataset(product_id);",
    ]
    for stmt in indexes:
        conn.execute(stmt)
    conn.commit()
    return conn


def build_customer_segments(orders_df: pd.DataFrame) -> tuple[pd.DataFrame, float]:
    """Aggregate clean orders to customer_unique_id and assign business segments."""
    ordered = orders_df.sort_values(["order_purchase_timestamp", "order_id"]).copy()
    ordered["purchase_dt"] = pd.to_datetime(ordered["order_purchase_timestamp"])
    snapshot_dt = ordered["purchase_dt"].max()

    first_orders = ordered.groupby("customer_unique_id", as_index=False).first()[
        [
            "customer_unique_id",
            "order_id",
            "is_late",
            "delivery_delay_days",
            "avg_review_score",
        ]
    ].rename(
        columns={
            "order_id": "first_order_id",
            "is_late": "first_order_late",
            "delivery_delay_days": "first_order_delay_days",
            "avg_review_score": "first_order_review_score",
        }
    )

    latest_state = (
        ordered.groupby("customer_unique_id", as_index=False)
        .last()[["customer_unique_id", "customer_state"]]
    )

    customers = ordered.groupby("customer_unique_id", as_index=False).agg(
        first_purchase_date=("purchase_dt", "min"),
        last_purchase_date=("purchase_dt", "max"),
        order_count=("order_id", "nunique"),
        total_spend=("order_revenue", "sum"),
        total_freight=("order_freight", "sum"),
        total_items=("item_count", "sum"),
        avg_review_score=("avg_review_score", "mean"),
    )

    customers = customers.merge(latest_state, on="customer_unique_id", how="left")
    customers = customers.merge(first_orders, on="customer_unique_id", how="left")

    customers["total_spend"] = customers["total_spend"].round(2)
    customers["total_freight"] = customers["total_freight"].round(2)
    customers["avg_order_value"] = (
        customers["total_spend"] / customers["order_count"]
    ).round(2)
    customers["avg_review_score"] = customers["avg_review_score"].round(2)

    customers["recency_days"] = (snapshot_dt - customers["last_purchase_date"]).dt.days
    customers["recency_segment"] = customers["recency_days"].apply(
        lambda d: "Active (<=180d)" if d <= 180 else "Lapsed (>180d)"
    )
    customers["repeat_segment"] = customers["order_count"].apply(
        lambda n: "Repeat (2+ orders)" if n >= 2 else "One-time (1 order)"
    )

    spend_p75 = float(customers["total_spend"].quantile(0.75))
    customers["spend_segment"] = customers["total_spend"].apply(
        lambda s: "Top 25% Spend" if s >= spend_p75 else "Bottom 75% Spend"
    )

    customers["first_purchase_date"] = customers["first_purchase_date"].dt.strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    customers["last_purchase_date"] = customers["last_purchase_date"].dt.strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    return customers, round(spend_p75, 2)


def build_segment_summary(customers_df: pd.DataFrame) -> pd.DataFrame:
    """Summarize customer count, customer share, order count, and revenue by segment."""
    total_customers = len(customers_df)
    total_revenue = customers_df["total_spend"].sum()
    rows: list[pd.DataFrame] = []

    for col in ("repeat_segment", "recency_segment", "spend_segment"):
        grouped = (
            customers_df.groupby(col, as_index=False)
            .agg(
                customers=("customer_unique_id", "count"),
                orders=("order_count", "sum"),
                revenue=("total_spend", "sum"),
                avg_spend=("total_spend", "mean"),
            )
            .rename(columns={col: "segment_value"})
        )
        grouped.insert(0, "segment_type", col)
        grouped["customer_share_pct"] = (
            grouped["customers"] / total_customers * 100
        ).round(2)
        grouped["revenue_share_pct"] = (
            (grouped["revenue"] / total_revenue * 100).round(2)
            if total_revenue > 0
            else 0.0
        )
        grouped["revenue"] = grouped["revenue"].round(2)
        grouped["avg_spend"] = grouped["avg_spend"].round(2)
        rows.append(grouped)

    return pd.concat(rows, ignore_index=True)


def build_cohort_retention(orders_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Compute monthly first-purchase cohort retention in long and matrix formats."""
    df = orders_df[["customer_unique_id", "order_month"]].drop_duplicates().copy()
    df["order_period"] = pd.PeriodIndex(df["order_month"], freq="M")

    first_cohort = (
        df.groupby("customer_unique_id", as_index=False)["order_period"]
        .min()
        .rename(columns={"order_period": "cohort_period"})
    )
    df = df.merge(first_cohort, on="customer_unique_id", how="left")
    df["cohort_month"] = df["cohort_period"].astype(str)
    df["cohort_index"] = (df["order_period"] - df["cohort_period"]).apply(
        lambda p: p.n
    )

    long_df = (
        df.groupby(["cohort_month", "cohort_index"], as_index=False)[
            "customer_unique_id"
        ]
        .nunique()
        .rename(columns={"customer_unique_id": "active_customers"})
    )

    cohort_sizes = (
        long_df[long_df["cohort_index"] == 0][["cohort_month", "active_customers"]]
        .rename(columns={"active_customers": "cohort_size"})
    )
    long_df = long_df.merge(cohort_sizes, on="cohort_month", how="left")
    long_df["retention_rate_pct"] = (
        long_df["active_customers"] / long_df["cohort_size"] * 100
    ).round(2)
    long_df = long_df.sort_values(["cohort_month", "cohort_index"]).reset_index(
        drop=True
    )

    matrix = long_df.pivot(
        index="cohort_month", columns="cohort_index", values="retention_rate_pct"
    )
    matrix.columns = [f"month_{int(c)}" for c in matrix.columns]
    matrix = cohort_sizes.set_index("cohort_month").join(matrix).reset_index()
    return long_df, matrix


def build_delivery_vs_retention(customers_df: pd.DataFrame) -> pd.DataFrame:
    """Compare review score and repeat rate for On Time vs Late first delivery."""
    valid = customers_df[customers_df["first_order_late"].notna()].copy()
    valid["first_delivery_status"] = valid["first_order_late"].apply(
        lambda v: "Late" if int(v) == 1 else "On Time"
    )
    valid["is_repeat"] = (valid["order_count"] >= 2).astype(int)
    valid["is_low_review"] = valid["first_order_review_score"].apply(
        lambda s: 1 if pd.notna(s) and s <= 2.0 else (0 if pd.notna(s) else pd.NA)
    )

    total_valid = len(valid)
    grouped = (
        valid.groupby("first_delivery_status", as_index=False)
        .agg(
            customers=("customer_unique_id", "count"),
            repeat_customers=("is_repeat", "sum"),
            repeat_rate_pct=("is_repeat", lambda s: round(s.mean() * 100, 2)),
            reviewed_first_orders=("first_order_review_score", "count"),
            avg_first_order_review_score=("first_order_review_score", "mean"),
            low_review_rate_pct=(
                "is_low_review",
                lambda s: round(s.dropna().mean() * 100, 2)
                if s.dropna().shape[0] > 0
                else None,
            ),
        )
        .sort_values("first_delivery_status", ascending=False)
        .reset_index(drop=True)
    )
    grouped["share_of_customers_pct"] = (
        (grouped["customers"] / total_valid * 100).round(2)
        if total_valid > 0
        else 0.0
    )
    grouped["avg_first_order_review_score"] = grouped[
        "avg_first_order_review_score"
    ].round(2)
    return grouped


def build_summary_metrics(
    orders_df: pd.DataFrame,
    monthly_df: pd.DataFrame,
    category_df: pd.DataFrame,
    customers_df: pd.DataFrame,
    spend_p75: float,
) -> pd.DataFrame:
    """Create a high-level KPI summary and cross-check reconciliation table."""
    total_orders = len(orders_df)
    total_customers = len(customers_df)
    repeat_customers = int((customers_df["order_count"] >= 2).sum())
    orders_rev = round(float(orders_df["order_revenue"].sum()), 2)
    monthly_rev = round(float(monthly_df["revenue"].sum()), 2)
    category_rev = round(float(category_df["revenue"].sum()), 2)
    customer_rev = round(float(customers_df["total_spend"].sum()), 2)

    valid_delivery = orders_df[orders_df["is_late"].notna()]
    late_orders = int((valid_delivery["is_late"] == 1).sum())
    late_rate = (
        round(late_orders / len(valid_delivery) * 100, 2)
        if len(valid_delivery) > 0
        else 0.0
    )

    metrics = [
        ("delivered_orders_with_items", total_orders),
        ("unique_customers", total_customers),
        ("repeat_customers", repeat_customers),
        (
            "overall_repeat_rate_pct",
            round(repeat_customers / total_customers * 100, 2)
            if total_customers > 0
            else 0.0,
        ),
        ("total_revenue_excl_freight", orders_rev),
        ("monthly_query_revenue_check", monthly_rev),
        ("category_query_revenue_check", category_rev),
        ("customer_spend_revenue_check", customer_rev),
        (
            "avg_order_value",
            round(orders_rev / total_orders, 2) if total_orders > 0 else 0.0,
        ),
        ("top_25_pct_spend_cutoff", spend_p75),
        ("orders_with_delivery_dates", len(valid_delivery)),
        ("late_orders", late_orders),
        ("overall_late_rate_pct", late_rate),
        ("orders_with_reviews", int(orders_df["avg_review_score"].notna().sum())),
        (
            "avg_order_review_score",
            round(float(orders_df["avg_review_score"].mean()), 2)
            if orders_df["avg_review_score"].notna().any()
            else None,
        ),
    ]
    return pd.DataFrame(metrics, columns=["metric", "value"])


def plot_monthly_sales(monthly_df: pd.DataFrame, out_path: Path) -> None:
    """Plot monthly revenue (bars) and order count (line)."""
    fig, ax1 = plt.subplots(figsize=(11, 5))
    x = range(len(monthly_df))
    ax1.bar(x, monthly_df["revenue"], color="#2b6cb0", alpha=0.85, label="Revenue (BRL)")
    ax1.set_ylabel("Revenue (BRL, excl. freight)", color="#2b6cb0")
    ax1.set_xticks(list(x))
    ax1.set_xticklabels(monthly_df["order_month"], rotation=45, ha="right", fontsize=8)

    ax2 = ax1.twinx()
    ax2.plot(
        list(x),
        monthly_df["orders"],
        color="#dd6b20",
        marker="o",
        linewidth=2,
        label="Delivered Orders",
    )
    ax2.set_ylabel("Delivered Orders", color="#dd6b20")

    plt.title("Monthly Revenue and Delivered Orders")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def plot_top_categories(category_df: pd.DataFrame, out_path: Path) -> None:
    """Plot top 10 product categories by revenue."""
    top10 = category_df.head(10).iloc[::-1]
    fig, ax = plt.subplots(figsize=(10, 5.5))
    ax.barh(top10["category"], top10["revenue"], color="#2f855a")
    ax.set_xlabel("Revenue (BRL, excl. freight)")
    ax.set_title("Top 10 Product Categories by Revenue")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def plot_cohort_heatmap(matrix_df: pd.DataFrame, out_path: Path) -> None:
    """Plot retention rate heatmap across monthly cohorts (excluding month_0)."""
    month_cols = [c for c in matrix_df.columns if c.startswith("month_") and c != "month_0"]
    if not month_cols:
        return

    # Filter tiny ramp-up cohorts (<100 customers, e.g. 2016-12 with 1 customer)
    # so a single repeat buyer doesn't stretch the color scale to 100%.
    plot_df = matrix_df[matrix_df["cohort_size"] >= 100]
    if plot_df.empty:
        plot_df = matrix_df

    data = plot_df.set_index("cohort_month")[month_cols]
    fig, ax = plt.subplots(figsize=(12, max(5, len(data) * 0.35)))
    im = ax.imshow(data.fillna(0).values, aspect="auto", cmap="Blues")

    ax.set_xticks(range(len(month_cols)))
    ax.set_xticklabels([c.replace("month_", "M+") for c in month_cols], fontsize=8)
    ax.set_yticks(range(len(data.index)))
    ax.set_yticklabels(data.index, fontsize=8)
    ax.set_title("Monthly Cohort Retention Rate (%) — Cohorts with >=100 Customers")

    for i in range(len(data.index)):
        for j in range(len(month_cols)):
            val = data.iloc[i, j]
            if pd.notna(val):
                ax.text(j, i, f"{val:.1f}%", ha="center", va="center", fontsize=7, color="#1a202c")

    fig.colorbar(im, ax=ax, label="Retention %")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def plot_delivery_vs_retention(delivery_df: pd.DataFrame, out_path: Path) -> None:
    """Plot average review score and repeat rate for On Time vs Late first delivery."""
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.5))
    statuses = delivery_df["first_delivery_status"].tolist()
    colors = ["#2f855a" if s == "On Time" else "#c53030" for s in statuses]

    axes[0].bar(statuses, delivery_df["avg_first_order_review_score"], color=colors)
    axes[0].set_ylim(0, 5.5)
    axes[0].set_ylabel("Avg Review Score (1-5)")
    axes[0].set_title("First-Order Review Score")
    for idx, val in enumerate(delivery_df["avg_first_order_review_score"]):
        if pd.notna(val):
            axes[0].text(idx, val + 0.1, f"{val:.2f}", ha="center", fontweight="bold")

    axes[1].bar(statuses, delivery_df["repeat_rate_pct"], color=colors)
    max_rate = max(delivery_df["repeat_rate_pct"].max(), 1.0)
    axes[1].set_ylim(0, max_rate * 1.35)
    axes[1].set_ylabel("Repeat Customer Rate (%)")
    axes[1].set_title("Customer Repeat Rate")
    for idx, val in enumerate(delivery_df["repeat_rate_pct"]):
        axes[1].text(idx, val + max_rate * 0.03, f"{val:.2f}%", ha="center", fontweight="bold")

    fig.suptitle("First Delivery Timeliness vs. Review Score & Repeat Rate (Correlation Only)")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def run_pipeline(data_dir: Path, output_dir: Path, sql_path: Path) -> None:
    """Execute the full SQL + pandas analysis pipeline."""
    missing = check_data_files(data_dir)
    if missing:
        print("Missing required Olist CSV files in:", data_dir)
        for name in missing:
            print(f"  - {name}")
        print(
            "\nDownload the dataset from "
            "https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce "
            "and extract all CSVs into the data/ folder."
        )
        sys.exit(1)

    output_dir.mkdir(parents=True, exist_ok=True)
    queries = load_named_queries(sql_path)

    conn = load_csvs_to_sqlite(data_dir)
    try:
        orders_df = pd.read_sql_query(queries["orders"], conn)
        monthly_df = pd.read_sql_query(queries["monthly_sales"], conn)
        category_df = pd.read_sql_query(queries["category_sales"], conn)
    finally:
        conn.close()

    total_cat_rev = category_df["revenue"].sum()
    category_df["revenue_share_pct"] = (
        (category_df["revenue"] / total_cat_rev * 100).round(2)
        if total_cat_rev > 0
        else 0.0
    )

    customers_df, spend_p75 = build_customer_segments(orders_df)
    segment_summary_df = build_segment_summary(customers_df)
    cohort_long_df, cohort_matrix_df = build_cohort_retention(orders_df)
    delivery_df = build_delivery_vs_retention(customers_df)
    summary_df = build_summary_metrics(
        orders_df, monthly_df, category_df, customers_df, spend_p75
    )

    orders_df.to_csv(output_dir / "orders_clean.csv", index=False)
    monthly_df.to_csv(output_dir / "monthly_sales.csv", index=False)
    category_df.to_csv(output_dir / "category_sales.csv", index=False)
    customers_df.to_csv(output_dir / "customer_segments.csv", index=False)
    segment_summary_df.to_csv(output_dir / "segment_summary.csv", index=False)
    cohort_long_df.to_csv(output_dir / "cohort_retention_long.csv", index=False)
    cohort_matrix_df.to_csv(output_dir / "cohort_retention_matrix.csv", index=False)
    delivery_df.to_csv(output_dir / "delivery_vs_retention.csv", index=False)
    summary_df.to_csv(output_dir / "summary_metrics.csv", index=False)

    plot_monthly_sales(monthly_df, output_dir / "monthly_sales.png")
    plot_top_categories(category_df, output_dir / "top_categories.png")
    plot_cohort_heatmap(cohort_matrix_df, output_dir / "cohort_retention_heatmap.png")
    plot_delivery_vs_retention(delivery_df, output_dir / "delivery_vs_retention.png")

    print("Analysis complete. Outputs saved to:", output_dir)
    print("\n--- Summary Metrics ---")
    print(summary_df.to_string(index=False))
    print("\n--- Delivery vs Retention (First Order) ---")
    print(delivery_df.to_string(index=False))


def main() -> None:
    base_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(
        description="Run Olist E-Commerce Sales & Retention Analysis."
    )
    parser.add_argument("--data-dir", type=Path, default=base_dir / "data")
    parser.add_argument("--output-dir", type=Path, default=base_dir / "output")
    parser.add_argument("--sql-file", type=Path, default=base_dir / "queries.sql")
    args = parser.parse_args()

    run_pipeline(args.data_dir, args.output_dir, args.sql_file)


if __name__ == "__main__":
    main()
