import pytest
from modules.sql_guard import UnsafeSQLError, validate_sql


def test_plain_select_gets_limit():
    assert validate_sql("SELECT * FROM sales;").endswith("LIMIT 5000")


def test_existing_limit_kept():
    assert validate_sql("SELECT * FROM sales LIMIT 10") == "SELECT * FROM sales LIMIT 10"


def test_cte_allowed():
    validate_sql("WITH t AS (SELECT 1 AS a) SELECT * FROM t")


@pytest.mark.parametrize("sql", [
    "DROP TABLE sales",
    "SELECT 1; DROP TABLE sales",
    "DELETE FROM sales",
    "WITH x AS (SELECT 1) INSERT INTO sales SELECT * FROM x",
    "SELECT * FROM read_csv('/etc/passwd')",
    "SELECT * FROM '/etc/passwd'",
    "SELECT * FROM glob('*')",
    "COPY sales TO 'x.csv'",
    "ATTACH 'other.db'",
    "SELECT 1 -- hi\n; DROP TABLE sales",
])
def test_blocked(sql):
    with pytest.raises(UnsafeSQLError):
        validate_sql(sql)


def test_keywords_inside_literals_and_identifiers_are_fine():
    validate_sql("""SELECT "update", last_update FROM t WHERE note = 'drop table x; --'""")


def test_comment_with_apostrophe_cannot_hide_a_statement():
    with pytest.raises(UnsafeSQLError):
        validate_sql("SELECT 1 -- don't\n; DROP TABLE x; SELECT 'a'")