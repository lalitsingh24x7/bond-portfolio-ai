import base64
import pandas as pd
from config import get_settings

def tbl(name: str) -> str:
    """
    Return a fully-qualified Unity Catalog table reference.

    Catalog and schema come from settings (DATABRICKS_CATALOG /
    DATABRICKS_SCHEMA), so dev and prod read their own marts without a code
    change. Callers resolve this at import time, which is fine for an app
    process but means a settings change needs a restart.
    """
    cfg = get_settings()
    return f"{cfg.databricks_catalog}.{cfg.databricks_schema}.{name}"


def read_secret(scope: str, key: str) -> str | None:
    """Read a Databricks secret using the app's auto-injected credentials."""
    try:
        from databricks.sdk import WorkspaceClient
        resp = WorkspaceClient().secrets.get_secret(scope=scope, key=key)
        return base64.b64decode(resp.value).decode("utf-8")
    except Exception:
        return None


def _get_http_path() -> str | None:
    """Resolve warehouse HTTP path: settings first, then auto-discover."""
    path = get_settings().databricks_http_path
    if path:
        return path
    try:
        from databricks.sdk import WorkspaceClient
        for wh in WorkspaceClient().warehouses.list():
            if wh.odbc_params and wh.odbc_params.path:
                return wh.odbc_params.path
    except Exception:
        pass
    return None


def run_query(sql: str) -> tuple[pd.DataFrame | None, str | None]:
    """
    Execute SQL against the Unity Catalog warehouse.

    Returns (DataFrame, None) on success or (None, error_message) on failure.
    """
    from databricks import sql as dbsql

    cfg = get_settings()
    token = read_secret("app-secrets", "dbx-pat") or cfg.databricks_token
    http_path = _get_http_path()

    if not http_path:
        return None, "No SQL warehouse configured. Set DATABRICKS_HTTP_PATH."

    try:
        with dbsql.connect(
            server_hostname=cfg.databricks_hostname,
            http_path=http_path,
            access_token=token,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                cols = [d[0] for d in cur.description]
                return pd.DataFrame(cur.fetchall(), columns=cols), None
    except Exception as e:
        return None, f"Query failed: {e}"
