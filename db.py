import sqlite3, os, json

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'jeansfinder.db')
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA synchronous=NORMAL')
    conn.execute('PRAGMA cache_size=2000')
    return conn

CURRENCY_SYMBOLS = {'£': 'GBP', '€': 'EUR', '$': 'USD'}
SYMBOL_FOR = {v: k for k, v in CURRENCY_SYMBOLS.items()}

def parse_price(value):
    """Turn any price Vinted gives us into (amount, currency).

    Vinted has sent prices as a number, a numeric string, and an object like
    {"amount": "12.0", "currency_code": "GBP"}; older rows in the database also
    hold text such as "£12.50", "12,50 €" or a stringified dict. Returns
    (None, None) when there is no usable price, so a missing price is stored
    as NULL rather than as 0, which would make it sort as the cheapest.
    """
    if value is None or value == '':
        return None, None
    if isinstance(value, bool):
        return None, None
    if isinstance(value, (int, float)):
        return float(value), None
    if isinstance(value, dict):
        amount, _ = parse_price(value.get('amount'))
        cur = value.get('currency_code') or value.get('currency')
        return amount, (str(cur).upper() if cur else None)

    text = str(value).strip()
    if text.startswith('{'):
        try:
            import ast
            return parse_price(ast.literal_eval(text))
        except (ValueError, SyntaxError):
            pass

    currency = None
    for sym, code in CURRENCY_SYMBOLS.items():
        if sym in text:
            currency = code
    for code in ('GBP', 'EUR', 'USD'):
        if code in text.upper():
            currency = code

    digits = ''.join(ch for ch in text if ch.isdigit() or ch in '.,')
    if not any(ch.isdigit() for ch in digits):
        return None, currency
    # "1,234.50" -> 1234.50 ; "12,50" -> 12.50 ; "1.234,50" -> 1234.50
    if ',' in digits and '.' in digits:
        if digits.rfind(',') > digits.rfind('.'):
            digits = digits.replace('.', '').replace(',', '.')
        else:
            digits = digits.replace(',', '')
    elif ',' in digits:
        whole, _, frac = digits.rpartition(',')
        digits = f'{whole.replace(",", "")}.{frac}' if len(frac) in (1, 2) else digits.replace(',', '')
    try:
        return float(digits), currency
    except ValueError:
        return None, currency

def format_price(amount, currency):
    if amount is None:
        return ''
    sym = SYMBOL_FOR.get(currency or 'GBP', (currency or '') + ' ')
    return f'{sym}{amount:.2f}'

def _col_exists(conn, table, col):
    rows = conn.execute(f'PRAGMA table_info({table})').fetchall()
    return any(r['name'] == col for r in rows)

def _migrate(conn):
    migrations = [
        ('listings',      'brand',               'TEXT DEFAULT ""'),
        ('listings',      'all_photos',           'TEXT DEFAULT "[]"'),
        ('listings',      'best_photo',           'TEXT DEFAULT ""'),
        ('listings',      'purchased',            'INTEGER DEFAULT 0'),
        ('listings',      'clip_score',           'REAL DEFAULT 0'),
        ('listings',      'colour_score',         'REAL DEFAULT 0'),
        ('listings',      'final_score',          'REAL DEFAULT 0'),
        ('listings',      'score_breakdown',      'TEXT DEFAULT ""'),
        ('listings',      'archived',             'INTEGER DEFAULT 0'),
        ('listings',      'rescore_needed',       'INTEGER DEFAULT 0'),
        ('search_queries','query_type',           'TEXT DEFAULT "text"'),
        ('search_queries','use_gender',           'INTEGER DEFAULT 1'),
        ('scrape_log',    'consecutive_zeros',    'INTEGER DEFAULT 0'),
        ('listings',      'price_amount',         'REAL'),
        ('listings',      'price_currency',       'TEXT'),
    ]
    for table, col, typedef in migrations:
        try:
            if not _col_exists(conn, table, col):
                conn.execute(f'ALTER TABLE {table} ADD COLUMN {col} {typedef}')
                print(f'  Migrated: {table}.{col}')
        except Exception:
            pass
    conn.commit()
    _backfill_prices(conn)

def _backfill_prices(conn):
    """Fill price_amount/price_currency for rows saved before those columns existed."""
    rows = conn.execute(
        "SELECT id, price FROM listings WHERE price_amount IS NULL AND COALESCE(price,'') != ''"
    ).fetchall()
    unparsed = 0
    for r in rows:
        amount, currency = parse_price(r['price'])
        if amount is None:
            unparsed += 1
            continue
        conn.execute('UPDATE listings SET price_amount=?, price_currency=? WHERE id=?',
                     (amount, currency or 'GBP', r['id']))
    conn.commit()
    if rows:
        print(f'  Prices backfilled: {len(rows) - unparsed} of {len(rows)} rows'
              + (f' ({unparsed} unreadable, left NULL)' if unparsed else ''))

def init_db():
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS listings (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            vinted_id      TEXT UNIQUE,
            title          TEXT, price TEXT, size TEXT, brand TEXT,
            url            TEXT, image_url TEXT, local_image TEXT,
            all_photos     TEXT DEFAULT '[]',
            clip_score     REAL DEFAULT 0, colour_score REAL DEFAULT 0,
            final_score    REAL DEFAULT 0, score_breakdown TEXT,
            best_photo     TEXT DEFAULT '',
            seen_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            is_new         INTEGER DEFAULT 1, feedback INTEGER DEFAULT 0,
            purchased      INTEGER DEFAULT 0, archived INTEGER DEFAULT 0,
            rescore_needed INTEGER DEFAULT 0
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS search_queries (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            query       TEXT UNIQUE, enabled INTEGER DEFAULT 1,
            hits_total  INTEGER DEFAULT 0, hits_passed INTEGER DEFAULT 0,
            query_type  TEXT DEFAULT 'text',
            use_gender  INTEGER DEFAULT 1,
            added_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS scrape_log (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            ran_at            TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            listings_found    INTEGER DEFAULT 0, listings_passed INTEGER DEFAULT 0,
            duration_s        REAL DEFAULT 0, status TEXT DEFAULT 'ok',
            consecutive_zeros INTEGER DEFAULT 0
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY, value TEXT
        )''')
        _migrate(conn)

        default_queries = [
            ('baggy jeans grey',           'text',  1),
            ('wide leg jeans dark grey',   'text',  1),
            ('y2k baggy jeans',            'text',  1),
            ('rocawear jeans',             'brand', 0),
            ('hip hop jeans baggy',        'text',  1),
            ('jeans wide leg charcoal',    'text',  1),
            ('vintage baggy jeans dark',   'text',  1),
            ('phat farm jeans',            'brand', 0),
            ('fubu jeans baggy',           'brand', 0),
            ('akademiks jeans',            'brand', 0),
            ('jeans baggy dark wash',      'text',  1),
            ('wide leg denim dark',        'text',  1),
            ('southpole jeans dark',       'brand', 0),
            ('ecko unltd jeans',           'brand', 0),
            ('sean john jeans',            'brand', 0),
            ('jnco jeans dark',            'brand', 0),
            ('karl kani jeans dark',       'brand', 0),
            ('girbaud jeans',              'brand', 0),
            ('baggy dark jeans mens 32',   'text',  1),
            ('baggy dark jeans mens 34',   'text',  1),
            ('loose fit jeans charcoal',   'text',  1),
            ('streetwear jeans dark grey', 'text',  1),
        ]
        for q, qt, ug in default_queries:
            c.execute(
                'INSERT OR IGNORE INTO search_queries (query,query_type,use_gender) VALUES (?,?,?)',
                (q, qt, ug)
            )
        for k, v in {
            'score_threshold':    '45',
            'size_filter':        json.dumps(['32','33','34','W32','W33','W34','S','M']),
            'clip_weight':        '0.6',
            'colour_weight':      '0.4',
            'interval_min':       '45',
            'interval_max':       '90',
            'notify_threshold':   '75',
            'archive_after_days': '14',
            'max_feed_size':      '60',
            'multi_photo_score':  'true',
            'use_real_chrome':    'true',
            'run_headless':       'false',
        }.items():
            c.execute('INSERT OR IGNORE INTO settings (key,value) VALUES (?,?)', (k, v))
        conn.commit()
    finally:
        conn.close()
    print("DB ready.")

def get_setting(key, default=None):
    conn = get_conn()
    try:
        r = conn.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        return r[0] if r else default
    finally:
        conn.close()

def set_setting(key, value):
    conn = get_conn()
    try:
        conn.execute('INSERT OR REPLACE INTO settings (key,value) VALUES (?,?)', (key, str(value)))
        conn.commit()
    finally:
        conn.close()

def get_enabled_queries():
    conn = get_conn()
    try:
        rows = conn.execute(
            'SELECT query,query_type,use_gender FROM search_queries WHERE enabled=1'
        ).fetchall()
        return [(r['query'], r['query_type'], bool(r['use_gender'])) for r in rows]
    finally:
        conn.close()

def get_consecutive_zeros():
    conn = get_conn()
    try:
        r = conn.execute(
            "SELECT consecutive_zeros FROM scrape_log WHERE status!='error' "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return r[0] if r else 0
    finally:
        conn.close()

if __name__ == '__main__':
    init_db()
