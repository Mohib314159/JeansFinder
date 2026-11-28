"""Price cleaning: run with `python -m pytest tests` or `python tests/test_price.py`."""
import os, sys, sqlite3, tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import db
from db import parse_price, format_price

CASES = [
    (12.5,                                        (12.5, None)),
    ('12.50',                                     (12.5, None)),
    ('£65.00',                                    (65.0, 'GBP')),
    ('12,50 €',                                   (12.5, 'EUR')),
    ('€1.234,50',                                 (1234.5, 'EUR')),
    ('£1,234.50',                                 (1234.5, 'GBP')),
    ({'amount': '18.0', 'currency_code': 'GBP'},  (18.0, 'GBP')),
    ("{'amount': '18.0', 'currency_code': 'GBP'}", (18.0, 'GBP')),
    ('',                                          (None, None)),
    (None,                                        (None, None)),
    ('free',                                      (None, None)),
]

def test_parse_price():
    for raw, expected in CASES:
        assert parse_price(raw) == expected, (raw, parse_price(raw), expected)

def test_format_price():
    assert format_price(18.0, 'GBP') == '£18.00'
    assert format_price(12.5, 'EUR') == '€12.50'
    assert format_price(None, 'GBP') == ''

def test_backfill_and_sort():
    """Old rows stored price as text; after migration they sort by real value, blanks last."""
    path = os.path.join(tempfile.mkdtemp(), 'test.db')
    db.DB_PATH = path
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute('CREATE TABLE listings (id INTEGER PRIMARY KEY, vinted_id TEXT UNIQUE, price TEXT)')
    old = ['£65.00', '', "{'amount': '18.0', 'currency_code': 'GBP'}", '£1,234.50', '£9.99']
    conn.executemany('INSERT INTO listings (vinted_id, price) VALUES (?, ?)',
                     [(str(i), p) for i, p in enumerate(old)])
    conn.commit()

    # Old behaviour: strip symbols and CAST, so a blank and a dict both become 0 and "£1,234.50" becomes 1.
    old_sort = [r['price'] for r in conn.execute(
        "SELECT price FROM listings ORDER BY CAST(TRIM(REPLACE(REPLACE(price,'£',''),'€','')) AS REAL), id")]
    assert old_sort[:3] == ['', "{'amount': '18.0', 'currency_code': 'GBP'}", '£1,234.50']

    db._migrate(conn)
    new_sort = [r['price_amount'] for r in conn.execute(
        'SELECT price_amount FROM listings ORDER BY price_amount IS NULL, price_amount ASC')]
    assert new_sort == [9.99, 18.0, 65.0, 1234.5, None]

if __name__ == '__main__':
    test_parse_price(); test_format_price(); test_backfill_and_sort()
    print('all price tests passed')
