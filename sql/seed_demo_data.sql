-- Demo seed data for the Bond Portfolio Intelligence app.
-- Run after sql/create_tables.sql.
--
-- Produces 22 bonds x 5 weekly snapshots = 110 rows in each fact table.
-- Satisfies the three load invariants by construction:
--   1. Both fact tables are generated from the same week offsets, so their
--      MAX(pricing_date) always match.
--   2. One row per ibbgid in dim_bond, all is_current = TRUE.
--   3. Holdings and prices are built from the same bond list, so every held
--      bond has a price row on every date.
--
-- Dates are relative to CURRENT_DATE at insert time, so maturity buckets
-- (0-2y / 2-5y / 5-10y / 10y+) land correctly whenever you run this.
--
-- Units follow what the app expects: ytm and weights in percent, oas in bps,
-- mod_duration in years, market value in USD. dv01 is per $1mm notional.
--
-- This script is idempotent and DELETES existing rows first.

DELETE FROM demo_catalog.gold_dev.fact_portfolio_holdings;
DELETE FROM demo_catalog.gold_dev.fact_bond_daily_prices;
DELETE FROM demo_catalog.gold_dev.dim_bond;
DELETE FROM demo_catalog.gold_dev.dim_portfolio;


-- ---------------------------------------------------------------------------
-- dim_bond - 22 issuers across 8 sectors and 4 regions
-- ---------------------------------------------------------------------------

INSERT INTO demo_catalog.gold_dev.dim_bond
  (ibbgid, cusip_cins, issuer_name, sector, region, maturity_date, is_current)
SELECT
  b.ibbgid,
  b.cusip_cins,
  b.issuer_name,
  b.sector,
  b.region,
  ADD_MONTHS(CURRENT_DATE, b.mat_months) AS maturity_date,
  TRUE                                   AS is_current
FROM (VALUES
  ('BBG000B9XRY4', '037833AK6', 'Apple Inc',                  'Technology',  'North America',  84),
  ('BBG000BPH459', '594918BQ1', 'Microsoft Corp',             'Technology',  'North America', 144),
  ('BBG000BVPV84', '023135BW5', 'Amazon.com Inc',             'Consumer',    'North America', 108),
  ('BBG000BBQCY0', '717081ED1', 'Pfizer Inc',                 'Healthcare',  'North America',  36),
  ('BBG000BLNNH6', '459200JY8', 'IBM Corp',                   'Technology',  'North America',  18),
  ('BBG000C2V3D6', '478160CH5', 'Johnson & Johnson',          'Healthcare',  'North America', 132),
  ('BBG000BFWKC0', '46625HRL6', 'JPMorgan Chase & Co',        'Financials',  'North America',  54),
  ('BBG000BCTLF6', '06051GHY8', 'Bank of America Corp',       'Financials',  'North America',   9),
  ('BBG000N9MNX3', '88160RAG6', 'Tesla Inc',                  'Consumer',    'North America',  48),
  ('BBG000C6K6G9', '92343VER0', 'Verizon Communications Inc', 'Telecom',     'North America', 240),
  ('BBG000BCWY46', '532457BZ2', 'Duke Energy Corp',           'Utilities',   'North America',  90),
  ('BBG000BBPFB8', '30231GBH4', 'Exxon Mobil Corp',           'Energy',      'North America',  44),
  ('BBG000DQ5W26', 'F2893TAE1', 'TotalEnergies SE',           'Energy',      'EMEA',           96),
  ('BBG000BDC4M4', '251566CF9', 'Deutsche Telekom AG',        'Telecom',     'EMEA',           42),
  ('BBG000BX4LR3', 'G5876HAD2', 'Shell plc',                  'Energy',      'EMEA',          156),
  ('BBG000NR4XD1', 'H1467J734', 'Nestle SA',                  'Consumer',    'EMEA',           30),
  ('BBG000C05BD1', '25243YBK7', 'Siemens AG',                 'Industrials', 'EMEA',           72),
  ('BBG000BWXBC2', '89236TJK2', 'Toyota Motor Corp',          'Industrials', 'APAC',           21),
  ('BBG000CGC1X8', '803054AA3', 'Samsung Electronics Co Ltd', 'Technology',  'APAC',           66),
  ('BBG000BG5ZZ9', '835699AC7', 'Sony Group Corp',            'Consumer',    'APAC',          102),
  ('BBG000BK5PH1', 'P78008AA5', 'Petroleo Brasileiro SA',     'Energy',      'LATAM',         180),
  ('BBG000BQ8XC3', '91086QBE4', 'America Movil SAB de CV',    'Telecom',     'LATAM',          15)
) AS b(ibbgid, cusip_cins, issuer_name, sector, region, mat_months);


-- ---------------------------------------------------------------------------
-- fact_bond_daily_prices - 5 weekly snapshots per bond
-- Week 0 is CURRENT_DATE and holds the base values below. Older weeks carry
-- slightly higher yields and spreads, so the history shows a mild rally.
-- ---------------------------------------------------------------------------

INSERT INTO demo_catalog.gold_dev.fact_bond_daily_prices
  (ibbgid, pricing_date, ytm, oas, mod_duration, dv01, clean_price, dirty_price)
SELECT
  b.ibbgid,
  DATE_SUB(CURRENT_DATE, o.wk * 7)                                         AS pricing_date,
  ROUND(b.ytm          + o.wk * 0.04, 4)                                   AS ytm,
  ROUND(b.oas          + o.wk * 3.0,  2)                                   AS oas,
  ROUND(b.mod_duration + o.wk * 0.02, 4)                                   AS mod_duration,
  ROUND((b.mod_duration + o.wk * 0.02) * (b.clean_price - o.wk * 0.25), 2) AS dv01,
  ROUND(b.clean_price  - o.wk * 0.25, 4)                                   AS clean_price,
  ROUND(b.clean_price  - o.wk * 0.25 + b.accrued, 4)                       AS dirty_price
FROM (VALUES
  ('BBG000B9XRY4', 4.72,  48.0,  6.10, 98.40, 0.85),
  ('BBG000BPH459', 5.08,  52.0,  9.20, 96.20, 1.10),
  ('BBG000BVPV84', 4.95,  68.0,  7.40, 97.10, 0.95),
  ('BBG000BBQCY0', 4.58,  62.0,  2.80, 99.20, 0.45),
  ('BBG000BLNNH6', 4.62,  74.0,  1.50, 99.75, 0.30),
  ('BBG000C2V3D6', 4.88,  44.0,  8.60, 97.80, 1.05),
  ('BBG000BFWKC0', 4.86,  96.0,  4.20, 98.10, 0.68),
  ('BBG000BCTLF6', 4.70,  88.0,  0.70, 99.90, 0.22),
  ('BBG000N9MNX3', 5.42, 148.0,  3.70, 95.60, 0.72),
  ('BBG000C6K6G9', 5.65, 132.0, 13.50, 92.40, 1.35),
  ('BBG000BCWY46', 4.90,  70.0,  6.40, 97.50, 0.90),
  ('BBG000BBPFB8', 4.74,  64.0,  3.40, 98.60, 0.62),
  ('BBG000DQ5W26', 5.12,  92.0,  6.80, 96.90, 0.88),
  ('BBG000BDC4M4', 4.92, 108.0,  3.30, 98.30, 0.55),
  ('BBG000BX4LR3', 5.34, 118.0,  9.80, 94.70, 1.18),
  ('BBG000NR4XD1', 4.44,  38.0,  2.40, 99.60, 0.38),
  ('BBG000C05BD1', 4.78,  72.0,  5.40, 98.00, 0.76),
  ('BBG000BWXBC2', 4.56,  56.0,  1.70, 99.70, 0.32),
  ('BBG000CGC1X8', 4.84,  78.0,  4.90, 98.20, 0.70),
  ('BBG000BG5ZZ9', 5.02,  86.0,  7.10, 96.60, 0.92),
  ('BBG000BK5PH1', 6.85, 248.0, 11.00, 88.50, 1.42),
  ('BBG000BQ8XC3', 5.18, 142.0,  1.20, 99.40, 0.28)
) AS b(ibbgid, ytm, oas, mod_duration, clean_price, accrued)
CROSS JOIN (VALUES (0), (1), (2), (3), (4)) AS o(wk);


-- ---------------------------------------------------------------------------
-- fact_portfolio_holdings - same 5 snapshots, ~$466M total market value
-- Benchmark weights sum to ~90%; the remainder is benchmark bonds not held.
-- ---------------------------------------------------------------------------

INSERT INTO demo_catalog.gold_dev.fact_portfolio_holdings
  (ibbgid, pricing_date, holding_market_value, benchmark_weight, active_weight)
SELECT
  b.ibbgid,
  DATE_SUB(CURRENT_DATE, o.wk * 7)      AS pricing_date,
  ROUND(b.mv * (1 - o.wk * 0.004), 2)   AS holding_market_value,
  ROUND(b.bm_weight  + o.wk * 0.010, 4) AS benchmark_weight,
  ROUND(b.act_weight - o.wk * 0.005, 4) AS active_weight
FROM (VALUES
  ('BBG000B9XRY4', 42500000.00, 8.20,  0.45),
  ('BBG000BPH459', 38200000.00, 7.40,  0.32),
  ('BBG000BVPV84', 31800000.00, 6.10,  0.28),
  ('BBG000BBQCY0', 24600000.00, 4.80, -0.15),
  ('BBG000BLNNH6', 18400000.00, 3.60, -0.22),
  ('BBG000C2V3D6', 29300000.00, 5.70,  0.18),
  ('BBG000BFWKC0', 27900000.00, 5.40,  0.35),
  ('BBG000BCTLF6', 15200000.00, 2.95, -0.30),
  ('BBG000N9MNX3', 12700000.00, 2.45,  0.52),
  ('BBG000C6K6G9', 22100000.00, 4.30, -0.40),
  ('BBG000BCWY46', 23700000.00, 4.60,  0.24),
  ('BBG000BBPFB8', 25800000.00, 5.00, -0.28),
  ('BBG000DQ5W26', 19800000.00, 3.85,  0.22),
  ('BBG000BDC4M4', 16500000.00, 3.20, -0.18),
  ('BBG000BX4LR3', 21400000.00, 4.15,  0.26),
  ('BBG000NR4XD1', 20900000.00, 4.05, -0.12),
  ('BBG000C05BD1', 17300000.00, 3.35,  0.14),
  ('BBG000BWXBC2', 14800000.00, 2.85, -0.25),
  ('BBG000CGC1X8', 13600000.00, 2.65,  0.20),
  ('BBG000BG5ZZ9', 11900000.00, 2.30,  0.16),
  ('BBG000BK5PH1',  9400000.00, 1.80,  0.38),
  ('BBG000BQ8XC3',  8600000.00, 1.65, -0.20)
) AS b(ibbgid, mv, bm_weight, act_weight)
CROSS JOIN (VALUES (0), (1), (2), (3), (4)) AS o(wk);


-- ---------------------------------------------------------------------------
-- dim_portfolio - only needed if the Genie space should answer fund questions
-- ---------------------------------------------------------------------------

INSERT INTO demo_catalog.gold_dev.dim_portfolio
  (portfolio_id, portfolio_name, mandate, benchmark_name, base_currency)
VALUES
  ('PF001', 'Global Credit Opportunities Fund',
   'Global Investment Grade Credit',
   'Bloomberg Global Aggregate Corporate', 'USD');
