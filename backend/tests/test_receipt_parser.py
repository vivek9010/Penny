"""Local receipt response normalization checks; no image or provider request."""
from app.ai import normalize_receipt_details


def test_indian_receipt_formats():
    result = normalize_receipt_details(
        {
            "merchant": "McDonald's",
            "total_amount": "₹ 259.36",
            "date": "25-10-2026",
            "currency": "₹",
            "category": "food & dining",
            "extra_model_note": "ignored",
        },
        ["Food & dining", "Groceries"],
    )
    assert result["amount"] == "259.36", result
    assert result["date"] == "2026-10-25", result
    assert result["currency"] == "INR", result
    assert result["category"] == "Food & dining", result
    assert result["uncertain"] is False, result


def test_decimal_commas_and_aliases():
    result = normalize_receipt_details(
        {
            "vendor": "Synthetic Market",
            "grand_total": "€1.234,56",
            "transaction_date": "28/10/2026",
            "currency": "EUR",
            "category_name": "Groceries",
            "uncertain": "false",
        },
        ["Groceries"],
    )
    assert result["amount"] == "1234.56", result
    assert result["date"] == "2026-10-28", result
    assert result["currency"] == "EUR", result
    assert result["uncertain"] is False, result


def test_unreadable_values_remain_editable():
    result = normalize_receipt_details(
        {"merchant_name": "Example Shop", "total": "not readable", "date": "not a date", "category": "Unknown"},
        ["Food & dining"],
    )
    assert result["merchant"] == "Example Shop", result
    assert result["amount"] is None and result["date"] is None, result
    assert result["category"] == "Uncategorized" and result["uncertain"] is True, result


if __name__ == "__main__":
    test_indian_receipt_formats()
    test_decimal_commas_and_aliases()
    test_unreadable_values_remain_editable()
    print("PASS: 3 receipt response normalization cases; no provider request made.")
