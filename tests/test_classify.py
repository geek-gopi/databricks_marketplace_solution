from cost_guard.sqlutil import classify_sql_error


def test_sql_errors_are_not_treated_as_empty_results():
    assert classify_sql_error(Exception("[TABLE_OR_VIEW_NOT_FOUND] table missing")) == "not_found"
    assert classify_sql_error(Exception("[INSUFFICIENT_PERMISSIONS] denied")) == "permission_denied"
    assert (
        classify_sql_error(Exception("[UNRESOLVED_COLUMN] A column cannot be resolved"))
        == "field_missing"
    )
    assert classify_sql_error(Exception("socket timeout")) == "error"
