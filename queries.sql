-- Core SQLite queries for Olist E-Commerce Sales & Customer Retention Analysis.
-- Rules applied consistently across all queries:
--   1. Delivered orders with at least one order item only.
--   2. Revenue is item price only (excludes freight_value).
--   3. Customers are identified by customer_unique_id, not per-order customer_id.
--   4. Item prices and review scores are aggregated per order_id before joining
--      to prevent Cartesian fan-out.

-- name: orders
WITH item_totals AS (
    SELECT
        order_id,
        SUM(price) AS order_revenue,
        SUM(freight_value) AS order_freight,
        COUNT(*) AS item_count
    FROM olist_order_items_dataset
    GROUP BY order_id
),
review_totals AS (
    SELECT
        order_id,
        AVG(review_score) AS avg_review_score,
        COUNT(*) AS review_count
    FROM olist_order_reviews_dataset
    GROUP BY order_id
)
SELECT
    o.order_id,
    c.customer_unique_id,
    c.customer_city,
    c.customer_state,
    o.order_purchase_timestamp,
    strftime('%Y-%m', o.order_purchase_timestamp) AS order_month,
    o.order_delivered_customer_date,
    o.order_estimated_delivery_date,
    CASE
        WHEN o.order_delivered_customer_date IS NOT NULL
         AND o.order_estimated_delivery_date IS NOT NULL
        THEN CASE
            WHEN date(o.order_delivered_customer_date) > date(o.order_estimated_delivery_date)
            THEN 1
            ELSE 0
        END
        ELSE NULL
    END AS is_late,
    CASE
        WHEN o.order_delivered_customer_date IS NOT NULL
         AND o.order_estimated_delivery_date IS NOT NULL
        THEN CAST(
            julianday(date(o.order_delivered_customer_date))
            - julianday(date(o.order_estimated_delivery_date))
            AS INTEGER
        )
        ELSE NULL
    END AS delivery_delay_days,
    ROUND(it.order_revenue, 2) AS order_revenue,
    ROUND(it.order_freight, 2) AS order_freight,
    it.item_count,
    ROUND(rt.avg_review_score, 2) AS avg_review_score,
    COALESCE(rt.review_count, 0) AS review_count
FROM olist_orders_dataset AS o
INNER JOIN item_totals AS it
    ON o.order_id = it.order_id
INNER JOIN olist_customers_dataset AS c
    ON o.customer_id = c.customer_id
LEFT JOIN review_totals AS rt
    ON o.order_id = rt.order_id
WHERE o.order_status = 'delivered'
ORDER BY o.order_purchase_timestamp, o.order_id;

-- name: monthly_sales
WITH item_totals AS (
    SELECT
        order_id,
        SUM(price) AS order_revenue,
        SUM(freight_value) AS order_freight
    FROM olist_order_items_dataset
    GROUP BY order_id
)
SELECT
    strftime('%Y-%m', o.order_purchase_timestamp) AS order_month,
    COUNT(DISTINCT o.order_id) AS orders,
    COUNT(DISTINCT c.customer_unique_id) AS customers,
    ROUND(SUM(it.order_revenue), 2) AS revenue,
    ROUND(SUM(it.order_freight), 2) AS freight,
    ROUND(SUM(it.order_revenue) * 1.0 / COUNT(DISTINCT o.order_id), 2) AS avg_order_value
FROM olist_orders_dataset AS o
INNER JOIN item_totals AS it
    ON o.order_id = it.order_id
INNER JOIN olist_customers_dataset AS c
    ON o.customer_id = c.customer_id
WHERE o.order_status = 'delivered'
GROUP BY strftime('%Y-%m', o.order_purchase_timestamp)
ORDER BY order_month;

-- name: category_sales
WITH review_totals AS (
    SELECT
        order_id,
        AVG(review_score) AS avg_review_score
    FROM olist_order_reviews_dataset
    GROUP BY order_id
)
SELECT
    COALESCE(
        NULLIF(TRIM(t.product_category_name_english), ''),
        NULLIF(TRIM(p.product_category_name), ''),
        'uncategorized'
    ) AS category,
    COUNT(DISTINCT o.order_id) AS orders,
    COUNT(*) AS items_sold,
    ROUND(SUM(oi.price), 2) AS revenue,
    ROUND(AVG(oi.price), 2) AS avg_item_price,
    ROUND(AVG(rt.avg_review_score), 2) AS avg_review_score
FROM olist_orders_dataset AS o
INNER JOIN olist_order_items_dataset AS oi
    ON o.order_id = oi.order_id
LEFT JOIN olist_products_dataset AS p
    ON oi.product_id = p.product_id
LEFT JOIN product_category_name_translation AS t
    ON p.product_category_name = t.product_category_name
LEFT JOIN review_totals AS rt
    ON o.order_id = rt.order_id
WHERE o.order_status = 'delivered'
GROUP BY category
ORDER BY revenue DESC;
