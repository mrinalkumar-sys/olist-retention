# E-Commerce Sales & Customer Retention Analysis (Olist)

**Business question:** Why aren't customers coming back, and what should the company do about it?

## Dataset
- **Source:** [Olist Brazilian E-Commerce Public Dataset (Kaggle)](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) (~100k orders, 2016–2018)
- Place the extracted CSV files into `data/`:
  - `olist_orders_dataset.csv`
  - `olist_order_items_dataset.csv`
  - `olist_customers_dataset.csv`
  - `olist_order_reviews_dataset.csv`
  - `olist_products_dataset.csv`
  - `product_category_name_translation.csv`

## How to Run
```bash
pip install pandas matplotlib
python analysis.py
```

The script loads the CSVs into an in-memory SQLite database, executes the SQL queries in `queries.sql`, runs customer segmentation and cohort retention analysis in pandas, and writes CSV outputs and PNG charts to `output/`.

## Method & Business Rules
1. **Delivered orders with items only; revenue excludes freight:** Only `order_status = 'delivered'` orders that have at least one matching row in `olist_order_items_dataset` are counted. Revenue sums `price` only (`freight_value` is tracked separately).
2. **Unique customer identification:** Customers are grouped by `customer_unique_id` (from `olist_customers_dataset`), not `customer_id`, because Olist generates a new `customer_id` for every order.
3. **Pre-aggregation before joining:** Item prices/counts and review scores are aggregated per `order_id` in CTEs before joining onto `orders`, preventing Cartesian fan-out when orders contain multiple items or multiple reviews.
4. **Customer segmentation:**
   - **Recency (180 days):** Measured relative to the latest purchase date in the dataset (`Active (<=180d)` vs. `Lapsed (>180d)`).
   - **Repeat behavior:** `Repeat (2+ orders)` vs. `One-time (1 order)`.
   - **Spend tier:** `Top 25% Spend` (at or above the 75th percentile of customer `total_spend`) vs. `Bottom 75% Spend`.
5. **Monthly cohort retention:** Customers are assigned to a `cohort_month` based on their first delivered purchase month, and tracked across subsequent months (`cohort_index = 0, 1, 2, ...`).
6. **Late delivery definition:** An order is marked late (`is_late = 1`) when `date(order_delivered_customer_date) > date(order_estimated_delivery_date)` (date-level comparison so orders delivered on the estimated day are not flagged late due to midnight timestamps).
7. **First-delivery timeliness vs. retention:** Compares first-order review score and customer repeat rate between customers whose **first** delivered order was `On Time` vs. `Late` (**correlation, not causation**).

## Limitations
- **Correlation, not causation:** Late first deliveries may correlate with lower repeat rates, but confounding factors (e.g., customer state, shipping distance, product category, or seasonal spikes) also influence both delivery speed and repeat purchasing.
- **Marketplace structure:** Olist connects buyers to third-party sellers; customers may not perceive Olist as a single store brand, which naturally lowers repeat rates compared to single-brand D2C retailers.
- **Right-censoring:** Customers who first purchased near the end of the dataset window have fewer months available to place a repeat order.
- **Static historical snapshot:** Recency is anchored to the maximum purchase date in the dataset rather than today's date.

## 3-Page Power BI Dashboard (`olist_dashboard.pbix`)
Built in Power BI Desktop from the exported `output/` tables:

1. **Page 1 — Sales Overview (`monthly_sales.csv`, `category_sales.csv`, `orders_clean.csv`, `customer_segments.csv`)**
   - KPI cards: Delivered Orders, Unique Customers, Total Revenue (excl. freight), AOV
   - Line/bar combo: Monthly Revenue & Delivered Orders
   - Horizontal bar: Top 10 Product Categories by Revenue
   ![Sales Overview](images/sales.png)

2. **Page 2 — Customers & Retention (`customer_segments.csv`, `segment_summary.csv`, `cohort_retention_long.csv`)**
   - KPI cards: Repeat Rate %, Lapsed Share %, Top 25% Spend Cutoff
   - Segment slicer + grouped bars: Customer Share % vs. Revenue Share %
   - Heatmap matrix: Monthly Cohort Retention Rate (`M+1` onward, cohorts `>=100` customers)
   ![Customers & Retention](images/customers.png)

3. **Page 3 — Delivery Performance (`orders_clean.csv`, `delivery_vs_retention.csv`)**
   - KPI cards: Overall Late Rate %, On-Time Avg Review, Late Avg Review
   - Side-by-side comparison: First-Order Avg Review Score & Repeat Rate (`On Time` vs. `Late`, correlation only)
   - Horizontal bar: Late Delivery Rate % by State (`>=500` orders)
   ![Delivery Performance](images/delivery.png)

## Key Findings & Recommendations
*(Based on `96,478` delivered orders with items, `93,358` unique customers, and `R$13,221,498.11` total item revenue excluding freight.)*

1. **Finding 1 — Retention collapses immediately after the first purchase:** **97.00%** (`90,557`) of customers ordered only once, leaving an overall repeat rate of just **3.00%** (`2,801` repeat customers) and **M+1 cohort retention** between **0.21% and 0.72%** across 2017–2018 cohorts (`>=100` customers). Meanwhile, **58.92%** (`55,006`) of customers are already lapsed (`>180 days`).
   - **Action:** Launch an automated post-delivery lifecycle campaign (e.g., 14-day replenishment/cross-sell trigger and 60-to-90-day win-back voucher) focused on high-volume entry categories like `health_beauty` (**R$1,233,131.72**, **9.33%** of revenue) and `bed_bath_table` (**R$1,023,434.76**, **7.74%** of revenue) to convert one-time marketplace shoppers into repeat brand buyers.

2. **Finding 2 — Late first deliveries severely damage satisfaction and correlate with lower repeat rates:** Among the `93,350` customers with valid first-order delivery dates, the **6.81%** (`6,355`) whose first order arrived **Late** gave an average review score of **2.27** vs. **4.29** for **On Time** first orders (**62.50%** vs. **9.27%** leaving `<=2` stars), and repeated at **2.52%** vs. **3.04%** (**~17% lower** in relative terms; correlation, not causation). Late deliveries are also concentrated in specific states — e.g., **12.11%** in `RJ` (`1,495` of `12,350` orders) and **17.43%** in `MA` (`125` of `717` orders) vs. **4.49%** in `SP` (`1,820` of `40,494` orders).
   - **Action:** Tighten SLA buffers and carrier routing in high-delay states (`RJ`, `BA`, `CE`, `MA`) and trigger proactive delay alerts plus a recovery coupon before the estimated delivery date passes to protect first-impression trust.

3. **Finding 3 — Revenue relies heavily on a small high-spend tier and repeat buyers spend nearly 2x more:** The **Top 25% Spend** segment (`23,340` customers spending `>= R$154.74`) accounts for **62.53%** (**R$8,267,417.24**) of total revenue with an average spend of **R$354.22** (vs. **R$70.75** for the Bottom 75%), and repeat customers average **R$260.05** in lifetime spend vs. **R$137.96** for one-time buyers.
   - **Action:** Prioritize retention perks (free shipping thresholds, loyalty tier early access, or curated bundle offers) for first-time buyers in the **Top 25% Spend** tier (`>= R$154.74`) rather than discounting uniformly across all customers.

## CV Bullet Points
- Analyzed **96,478 delivered orders** (**R$13.22M** item revenue) and **93,358 unique customers** from the Olist Brazilian e-commerce dataset using **SQLite (SQL)** and **Python (pandas, matplotlib)**, pre-aggregating item prices and review scores per order to prevent join fan-out and reconciling all totals across four independent views.
- Built **monthly cohort retention** and **RFM-style customer segmentation** (`180-day` recency, repeat status, top-25% spend), uncovering a **3.00% overall repeat rate** (`<=0.72%` M+1 cohort retention) and **62.53%** revenue concentration in the top 25% spend tier (`>= R$154.74`).
- Evaluated first-order delivery timeliness against customer satisfaction and retention, finding that late first deliveries (**6.81%** of customers) coincided with a **2.02-point drop** in average review score (**2.27 vs. 4.29**), a **62.50%** low-review rate (`<=2` stars), and a **2.52% vs. 3.04%** repeat rate, with delays concentrated in states like `RJ` (**12.11%**) vs. `SP` (**4.49%**).
