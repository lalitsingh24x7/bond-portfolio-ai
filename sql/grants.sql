-- Unity Catalog grants for the Databricks App service principal.
-- Run after sql/create_tables.sql, as a workspace admin or the catalog owner.
--
-- Replace <APP_SP_CLIENT_ID> with the app's service principal client ID:
--   databricks apps get <APP_NAME> --output json | jq -r .service_principal_client_id
--
-- The app queries through the SQL warehouse, so it needs USE on the catalog
-- and schema plus SELECT on the tables. Without these the Portfolio, Yield
-- and Risk tabs render "Query failed" with no further detail.

GRANT USE CATALOG ON CATALOG demo_catalog
  TO `<APP_SP_CLIENT_ID>`;

GRANT USE SCHEMA ON SCHEMA demo_catalog.gold_dev
  TO `<APP_SP_CLIENT_ID>`;

GRANT SELECT ON SCHEMA demo_catalog.gold_dev
  TO `<APP_SP_CLIENT_ID>`;


-- Verify - each statement should list <APP_SP_CLIENT_ID>:
-- SHOW GRANTS ON CATALOG demo_catalog;
-- SHOW GRANTS ON SCHEMA demo_catalog.gold_dev;
