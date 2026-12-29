-- Unity Catalog Delta tables for the Bond Portfolio Intelligence app.
-- Catalog and schema names must match CATALOG/SCHEMA in src/utils/sql_runner.py.

CREATE CATALOG IF NOT EXISTS demo_catalog;

CREATE SCHEMA IF NOT EXISTS demo_catalog.gold_dev
  COMMENT 'Gold-layer bond portfolio marts serving the Bond Portfolio Intelligence app';

USE CATALOG demo_catalog;
USE SCHEMA gold_dev;


-- ---------------------------------------------------------------------------
-- dim_bond
-- One row per instrument. Every app join matches on ibbgid alone and filters
-- is_current = TRUE, so this table must hold exactly one current row per bond.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS demo_catalog.gold_dev.dim_bond (
  ibbgid        STRING  NOT NULL COMMENT 'Bloomberg instrument ID; join key to both fact tables',
  cusip_cins    STRING           COMMENT 'CUSIP (US) or CINS (non-US) security identifier',
  issuer_name   STRING           COMMENT 'Legal issuing entity, e.g. Apple Inc',
  sector        STRING           COMMENT 'GICS-style sector, e.g. Technology, Healthcare, Consumer',
  region        STRING           COMMENT 'Issuer domicile region, e.g. North America, EMEA, APAC',
  maturity_date DATE             COMMENT 'Final maturity; drives the 0-2y / 2-5y / 5-10y / 10y+ buckets',
  is_current    BOOLEAN NOT NULL COMMENT 'SCD2 current-row flag; every app join filters is_current = TRUE',
  CONSTRAINT pk_dim_bond PRIMARY KEY (ibbgid) RELY
)
USING DELTA
COMMENT 'Bond master dimension - one row per instrument, current state only'
TBLPROPERTIES (
  'delta.autoOptimize.optimizeWrite' = 'true',
  'delta.autoOptimize.autoCompact'   = 'true'
);


-- ---------------------------------------------------------------------------
-- fact_bond_daily_prices
-- MAX(pricing_date) on this table is the latest-date anchor for every risk
-- function in src/agents/risk_agent.py.
-- Units matter: the app formats these values raw, with no conversion.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS demo_catalog.gold_dev.fact_bond_daily_prices (
  ibbgid       STRING NOT NULL COMMENT 'Bloomberg instrument ID; joins dim_bond.ibbgid',
  pricing_date DATE   NOT NULL COMMENT 'Valuation date; MAX() of this column anchors every risk query',
  ytm          DOUBLE          COMMENT 'Yield to maturity in PERCENT units, e.g. 4.25 means 4.25%',
  oas          DOUBLE          COMMENT 'Option-adjusted spread in BASIS POINTS, e.g. 45.0 means 45 bps',
  mod_duration DOUBLE          COMMENT 'Modified duration in years, e.g. 7.2',
  dv01         DOUBLE          COMMENT 'Pre-computed dollar value of 1bp; the app recomputes this, kept as a cross-check',
  clean_price  DOUBLE          COMMENT 'Price excluding accrued interest, per 100 face',
  dirty_price  DOUBLE          COMMENT 'Price including accrued interest, per 100 face',
  CONSTRAINT pk_fact_prices PRIMARY KEY (ibbgid, pricing_date) RELY,
  CONSTRAINT fk_prices_bond FOREIGN KEY (ibbgid) REFERENCES demo_catalog.gold_dev.dim_bond
)
USING DELTA
CLUSTER BY (pricing_date, ibbgid)
COMMENT 'Daily bond pricing and risk analytics - one row per bond per valuation date'
TBLPROPERTIES (
  'delta.autoOptimize.optimizeWrite' = 'true',
  'delta.autoOptimize.autoCompact'   = 'true'
);


-- ---------------------------------------------------------------------------
-- fact_portfolio_holdings
-- Same grain as fact_bond_daily_prices, joined to it on ibbgid AND
-- pricing_date, so both tables must carry the same set of dates.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS demo_catalog.gold_dev.fact_portfolio_holdings (
  ibbgid               STRING NOT NULL COMMENT 'Bloomberg instrument ID; joins dim_bond.ibbgid',
  pricing_date         DATE   NOT NULL COMMENT 'Snapshot date; must match fact_bond_daily_prices.pricing_date',
  holding_market_value DOUBLE          COMMENT 'Position market value in USD; drives every MV aggregation and the KPI row',
  benchmark_weight     DOUBLE          COMMENT 'Benchmark weight in PERCENT units, e.g. 5.0 means 5%',
  active_weight        DOUBLE          COMMENT 'Portfolio weight minus benchmark weight, in PERCENT units; may be negative',
  CONSTRAINT pk_fact_holdings PRIMARY KEY (ibbgid, pricing_date) RELY,
  CONSTRAINT fk_holdings_bond FOREIGN KEY (ibbgid) REFERENCES demo_catalog.gold_dev.dim_bond
)
USING DELTA
CLUSTER BY (pricing_date, ibbgid)
COMMENT 'Portfolio holdings snapshot - one row per held bond per date'
TBLPROPERTIES (
  'delta.autoOptimize.optimizeWrite' = 'true',
  'delta.autoOptimize.autoCompact'   = 'true'
);


-- ---------------------------------------------------------------------------
-- dim_portfolio (optional)
-- Not referenced by any code path. Create it only for Genie space coverage.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS demo_catalog.gold_dev.dim_portfolio (
  portfolio_id   STRING NOT NULL COMMENT 'Fund identifier',
  portfolio_name STRING          COMMENT 'Fund display name',
  mandate        STRING          COMMENT 'Investment mandate, e.g. Global Investment Grade Credit',
  benchmark_name STRING          COMMENT 'Benchmark index, e.g. Bloomberg Global Aggregate Corporate',
  base_currency  STRING          COMMENT 'ISO 4217 reporting currency, e.g. USD',
  CONSTRAINT pk_dim_portfolio PRIMARY KEY (portfolio_id) RELY
)
USING DELTA
COMMENT 'Portfolio metadata - not referenced by the application, present for Genie coverage';
