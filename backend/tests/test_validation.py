"""Validator behaviour on the real workbook and on deliberately broken copies of it."""
from datetime import date

from app.domain.enums import Severity
from app.ingestion.reader import read_workbook
from app.ingestion.validate import validate_workbook
from tests.conftest import WORKBOOK, header_index

TODAY = date(2026, 12, 9)


def _validate(path=WORKBOOK):
    return validate_workbook(read_workbook(path), real_today=TODAY)


def _issue(res, code):
    return [i for i in res.issues if i.code == code]


def test_real_workbook_has_no_errors_and_derives_snapshot_date():
    res = _validate()
    assert not res.has_errors, [i.message for i in res.errors]
    assert res.snapshot_date == date(2026, 11, 20)
    assert res.inventory_snapshot_date == date(2026, 11, 20)
    assert res.row_counts["Purchase_History_unique_pairs"] == 1000


def test_real_workbook_documented_findings_are_detected():
    res = _validate()
    expected = {
        "README_COUNT_MISMATCH": {"DQ01", "DQ02"},
        "README_COLUMN_NAME_MISMATCH": {"DQ03"},
        "README_CONTACT_NOT_PHONE": {"DQ04"},
        "README_UNIT_RULE_CONFLICT": {"DQ05"},
        "INVENTORY_SNAPSHOT_AGE": {"DQ06"},
        "HISTORY_IS_SNAPSHOT": {"DQ07"},
        "AVG_MONTHLY_WINDOW_UNDOCUMENTED": {"DQ08"},
        "RETAILER_NAME_NOT_UNIQUE": {"DQ09"},
        "CROSS_SELL_LABEL_INCONSISTENT": {"DQ11"},
        "PREFERRED_BRAND_NOT_PURCHASED": {"DQ12"},
        "CALLING_WINDOW_TIMEZONE_UNSPECIFIED": {"DQ14"},
        "DATES_STORED_AS_TEXT": {"DQ15"},
        "NO_DISTRIBUTOR_MASTER": {"DQ17"},
        "NO_COMMERCIAL_TERMS": {"DQ18"},
        "NO_CASE_PACK_DEFINITION": {"DQ19"},
    }
    for code, refs in expected.items():
        found = _issue(res, code)
        assert found, f"{code} not detected"
        assert {i.doc_ref for i in found} == refs
    counts = {(i.details["stated"], i.details["actual"]) for i in _issue(res, "README_COUNT_MISMATCH")}
    assert counts == {(100, 200), (20, 19)}
    names = {i.details["actual_column"] for i in _issue(res, "README_COLUMN_NAME_MISMATCH")}
    assert names == {"Available_Stock_Units", "Distributor_Billing_Price_INR"}
    assert _issue(res, "README_UNIT_RULE_CONFLICT")[0].details["other_skus"] == ["P007"]
    labels = {i.details["label"]: (i.details["inconsistent"], i.details["total"])
              for i in _issue(res, "CROSS_SELL_LABEL_INCONSISTENT")}
    assert labels["Saffola Oats cross-sell"] == (13, 13)
    assert labels["Saffola Gold replenishment"] == (4, 22)
    assert labels["Livon / Set Wet personal care cross-sell"] == (17, 19)
    assert len(_issue(res, "PREFERRED_BRAND_NOT_PURCHASED")[0].details["retailers"]) == 32
    # consistent data must NOT raise these
    assert not _issue(res, "LANGUAGE_MISMATCH") and not _issue(res, "STOCK_STATUS_MISMATCH")


def test_inventory_age_warning_depends_on_real_date():
    fresh = validate_workbook(read_workbook(WORKBOOK), real_today=date(2026, 11, 21))
    assert not _issue(fresh, "INVENTORY_SNAPSHOT_AGE")


# --------------------------------------------------------------- broken copies

def _append_history_copy(wb, row_number=2, **changes):
    ws = wb["Purchase_History"]
    idx = header_index(ws)
    values = [c.value for c in ws[row_number]]
    for col, val in changes.items():
        values[idx[col] - 1] = val
    ws.append(values)


def test_exact_duplicate_row_is_flagged_and_dropped(mutated_workbook):
    res = _validate(mutated_workbook(lambda wb: _append_history_copy(wb)))
    assert not res.has_errors
    assert _issue(res, "DUPLICATE_ROW_IDENTICAL")[0].severity == Severity.WARN
    assert res.row_counts["Purchase_History_unique_pairs"] == 1000  # not double counted


def test_same_pair_identical_values_new_transaction_id_is_deduped(mutated_workbook):
    res = _validate(mutated_workbook(lambda wb: _append_history_copy(wb, Transaction_ID="T99999")))
    assert not res.has_errors
    assert _issue(res, "KEY_NATURAL_DUPLICATE_IDENTICAL")
    assert res.row_counts["Purchase_History_unique_pairs"] == 1000


def test_same_pair_conflicting_values_is_an_error(mutated_workbook):
    res = _validate(mutated_workbook(
        lambda wb: _append_history_copy(wb, Transaction_ID="T99999", Last_Order_Quantity_Units=40)))
    assert "KEY_NATURAL_DUPLICATE_CONFLICT" in res.codes(Severity.ERROR)


def test_duplicate_transaction_id_with_different_pair_is_an_error(mutated_workbook):
    res = _validate(mutated_workbook(lambda wb: _append_history_copy(wb, SKU_ID="P001", Retailer_ID="R100")))
    assert "KEY_DUPLICATE" in res.codes(Severity.ERROR)


def test_unknown_foreign_key_is_an_error(mutated_workbook):
    res = _validate(mutated_workbook(lambda wb: _append_history_copy(wb, Transaction_ID="T99998", Retailer_ID="R999")))
    assert "FK_MISSING" in res.codes(Severity.ERROR)


def _set(wb, sheet, row, col, value):
    ws = wb[sheet]
    ws.cell(row=row, column=header_index(ws)[col], value=value)


def test_non_iso_date_is_an_error(mutated_workbook):
    res = _validate(mutated_workbook(lambda wb: _set(wb, "Purchase_History", 5, "Order_Date", "13/11/2026")))
    err = [i for i in res.errors if i.code == "VALUE_INVALID"]
    assert err and err[0].row_ref == "row 5" and err[0].column == "Order_Date"


def test_unknown_dnc_value_is_an_error_never_a_guess(mutated_workbook):
    res = _validate(mutated_workbook(lambda wb: _set(wb, "Retailer_Preferences", 3, "Do_Not_Call_Flag", "Maybe")))
    assert any(i.code == "VALUE_INVALID" and i.column == "Do_Not_Call_Flag" for i in res.errors)


def test_missing_column_stops_validation(mutated_workbook):
    def drop(wb):
        ws = wb["Distributor_Inventory"]
        ws.delete_cols(header_index(ws)["Available_Stock_Units"])
    res = _validate(mutated_workbook(drop))
    assert "SCHEMA_MISSING_COLUMN" in res.codes(Severity.ERROR)


def test_stock_status_mismatch_is_flagged_and_units_win(mutated_workbook):
    res = _validate(mutated_workbook(lambda wb: _set(wb, "Distributor_Inventory", 2, "Stock_Status", "Out of stock")))
    issue = _issue(res, "STOCK_STATUS_MISMATCH")[0]
    assert issue.doc_ref == "DQ16" and issue.severity == Severity.WARN
    row = next(r for r in res.parsed.inventory if r["_row"] == 2)
    assert row["status_derived"] == "Available"  # 134 units


def test_language_mismatch_between_sheets_is_flagged(mutated_workbook):
    res = _validate(mutated_workbook(lambda wb: _set(wb, "Retailer_Preferences", 2, "Preferred_Language", "Tamil")))
    assert _issue(res, "LANGUAGE_MISMATCH")[0].doc_ref == "DQ10"


def test_retailer_without_preferences_is_an_error(mutated_workbook):
    res = _validate(mutated_workbook(lambda wb: wb["Retailer_Preferences"].delete_rows(2)))
    assert "PREFERENCES_MISSING" in res.codes(Severity.ERROR)
