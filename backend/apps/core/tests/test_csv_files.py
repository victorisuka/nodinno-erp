"""Lecture des montants écrits par un tableur."""

from decimal import Decimal

import pytest

from apps.core.services import csv_files


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("1 234,50", "1234.50"),
        ("1\u202f234,50", "1234.50"),
        ("1.230,00", "1230"),
        ("1.234.567,8", "1234567.8"),
        ("1,234.50", "1234.50"),
        ("1234.5", "1234.5"),
        ("-12,5", "-12.5"),
    ],
)
def test_amounts_from_spreadsheets(raw, value):
    assert csv_files.decimal(raw) == Decimal(value)


@pytest.mark.parametrize("raw", ["", "abc", "1,234,567", "NaN", "1.2.3"])
def test_an_unclear_amount_is_refused(raw):
    with pytest.raises(ValueError):
        csv_files.decimal(raw)
