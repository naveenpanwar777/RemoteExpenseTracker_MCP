import os
from datetime import datetime
from decimal import Decimal
from contextlib import contextmanager
from fastmcp import FastMCP
import mssql_python
from dotenv import load_dotenv

load_dotenv()

mcp = FastMCP(
    name = "Remote Expense Tracker",
    version = "1.0.0",
    instructions="This is a simple remoteexpense tracker application that allows users to track their expenses and manage their budget."
    )

CATEGORIES_PATH = os.path.join(os.path.dirname(__file__), "categories.json")

SERVER = os.getenv("MSSQL_SERVER")
DATABASE = os.getenv("MSSQL_DATABASE")  
USER = os.getenv("MSSQL_USER")
PASSWORD = os.getenv("MSSQL_PASSWORD")

@contextmanager
def get_connection():
    """ Open and close a connection to the MSSQL database. """
    if USER and PASSWORD:
        conn_str = (f"Server={SERVER};Database={DATABASE};UID={USER};PWD={PASSWORD};Encrypt=yes;TrustServerCertificate=yes;")
    else:
        conn_str = (f"Server={SERVER};Database={DATABASE};Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;")

    conn = mssql_python.connect(conn_str)
    try:
        yield conn
    finally:
        conn.close()

def _serialize_row(columns: list[str], row: tuple) -> dict:
    """Convert SQL Server Decimal and datetime objects to JSON-safe types."""
    result = {}
    for col, val in zip(columns, row):
        if isinstance(val, Decimal):
            result[col] = float(val)
        elif isinstance(val, datetime):
            result[col] = val.isoformat()
        else:
            result[col] = val
    return result


@mcp.tool
def add_expense(
    amount: float,
    category: str,
    expense_date: str | None = None,
    sub_category: str | None = None,
    notes: str | None = None,
) -> dict:
    """
    Insert a new active expense into dbo.tblExpenseMaster.
    - expense_date: 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM:SS' (defaults to current date/time if omitted)
    - amount: Expense amount (e.g., 250.50)
    - category: Main category (max 50 chars, e.g., 'Food', 'Travel', 'Utilities')
    - sub_category: Optional sub-category (max 50 chars)
    - notes: Optional description
    """
    parsed_date = (
        datetime.fromisoformat(expense_date) if expense_date else datetime.now()
    )

    sql = """
        INSERT INTO [dbo].[tblExpenseMaster]
            ([ExpenseDate], [Amount], [Category], [SubCategory], [Notes])
        OUTPUT INSERTED.[ID], INSERTED.[ExpenseDate], INSERTED.[Amount],
               INSERTED.[Category], INSERTED.[SubCategory], INSERTED.[Notes],
               INSERTED.[IsActive], INSERTED.[CreatedDate]
        VALUES (?, ?, ?, ?, ?);
    """
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            sql,
            (
                parsed_date,
                Decimal(str(amount)),
                category[:50],
                sub_category[:50] if sub_category else None,
                notes,
            ),
        )
        columns = [col[0] for col in cursor.description]
        inserted_row = cursor.fetchone()
        conn.commit()
        return _serialize_row(columns, inserted_row)


@mcp.tool
def get_expenses(
    category: str | None = None,
    sub_category: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    include_inactive: bool = False,
    limit: int = 50,
) -> list[dict]:
    """
    Fetch expenses from dbo.tblExpenseMaster with optional filters.
    - start_date / end_date: Filter by ExpenseDate ('YYYY-MM-DD')
    - include_inactive: Set True to include soft-deleted rows (IsActive = 0)
    """
    conditions = []
    params = []

    if not include_inactive:
        conditions.append("[IsActive] = 1")
    if category:
        conditions.append("[Category] = ?")
        params.append(category)
    if sub_category:
        conditions.append("[SubCategory] = ?")
        params.append(sub_category)
    if start_date:
        conditions.append("[ExpenseDate] >= ?")
        params.append(datetime.fromisoformat(start_date))
    if end_date:
        conditions.append("[ExpenseDate] <= ?")
        params.append(datetime.fromisoformat(end_date))

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    safe_limit = max(1, min(limit, 500))

    sql = f"""
        SELECT TOP ({safe_limit})
            [ID], [ExpenseDate], [Amount], [Category],
            [SubCategory], [Notes], [IsActive], [CreatedDate]
        FROM [dbo].[tblExpenseMaster]
        {where_clause}
        ORDER BY [ExpenseDate] DESC, [ID] DESC;
    """

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, tuple(params))
        columns = [col[0] for col in cursor.description]
        return [_serialize_row(columns, row) for row in cursor.fetchall()]


@mcp.tool
def update_expense(
    expense_id: int,
    amount: float | None = None,
    category: str | None = None,
    sub_category: str | None = None,
    expense_date: str | None = None,
    notes: str | None = None,
) -> dict:
    """Update one or more fields of an existing expense by its ID."""
    updates = []
    params = []

    if amount is not None:
        updates.append("[Amount] = ?")
        params.append(Decimal(str(amount)))
    if category is not None:
        updates.append("[Category] = ?")
        params.append(category[:50])
    if sub_category is not None:
        updates.append("[SubCategory] = ?")
        params.append(sub_category[:50])
    if expense_date is not None:
        updates.append("[ExpenseDate] = ?")
        params.append(datetime.fromisoformat(expense_date))
    if notes is not None:
        updates.append("[Notes] = ?")
        params.append(notes)

    if not updates:
        raise ValueError("Provide at least one field to update.")

    params.append(expense_id)
    sql = f"""
        UPDATE [dbo].[tblExpenseMaster]
        SET {', '.join(updates)}
        OUTPUT INSERTED.[ID], INSERTED.[ExpenseDate], INSERTED.[Amount],
               INSERTED.[Category], INSERTED.[SubCategory], INSERTED.[Notes],
               INSERTED.[IsActive], INSERTED.[CreatedDate]
        WHERE [ID] = ?;
    """

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, tuple(params))
        columns = [col[0] for col in cursor.description]
        row = cursor.fetchone()
        conn.commit()
        if not row:
            raise ValueError(f"No expense found with ID {expense_id}.")
        return _serialize_row(columns, row)


@mcp.tool
def delete_expense(expense_id: int) -> dict:
    """Soft-delete an expense by setting IsActive = 0."""
    sql = """
        UPDATE [dbo].[tblExpenseMaster]
        SET [IsActive] = 0
        WHERE [ID] = ?;
    """
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, (expense_id,))
        affected = cursor.rowcount
        conn.commit()
        if affected == 0:
            raise ValueError(f"No expense found with ID {expense_id}.")
        return {"status": "deleted", "ID": expense_id, "IsActive": 0}


@mcp.tool
def get_expense_summary(
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[dict]:
    """Summarize total active spending grouped by Category and SubCategory."""
    conditions = ["[IsActive] = 1"]
    params = []

    if start_date:
        conditions.append("[ExpenseDate] >= ?")
        params.append(datetime.fromisoformat(start_date))
    if end_date:
        conditions.append("[ExpenseDate] <= ?")
        params.append(datetime.fromisoformat(end_date))

    sql = f"""
        SELECT
            ISNULL([Category], 'Uncategorized') AS [Category],
            ISNULL([SubCategory], 'General') AS [SubCategory],
            COUNT([ID]) AS [TransactionCount],
            SUM([Amount]) AS [TotalAmount]
        FROM [dbo].[tblExpenseMaster]
        WHERE {' AND '.join(conditions)}
        GROUP BY [Category], [SubCategory]
        ORDER BY [TotalAmount] DESC;
    """

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, tuple(params))
        columns = [col[0] for col in cursor.description]
        return [_serialize_row(columns, row) for row in cursor.fetchall()]

@mcp.resource("expense://categories", mime_type="application/json")
def categories():
    # Read fresh each time so you can edit the file without restarting
    with open(CATEGORIES_PATH, "r", encoding="utf-8") as f:
        return f.read()
    
if __name__ == "__main__":
    mcp.run(transport="http", host="0.0.0.0", port=8000)
    # mcp.run()