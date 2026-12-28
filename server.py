#!/usr/bin/env python3
"""
Maison Maroon — SQL-backed website server (Python standard library only).
Serves the static shop AND a JSON API backed by a real SQLite SQL database.

Run:  python3 server.py           (port 8000)
Env:  PORT=8000  DATABASE_PATH=/path/app.db  SITE_DIR=/path/to/site
"""
import hashlib, hmac, json, mimetypes, os, re, secrets, sqlite3, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, unquote

BASE_DIR = Path(__file__).resolve().parent
SITE_DIR = Path(os.environ.get('SITE_DIR', BASE_DIR))
DB_PATH = Path(os.environ.get('DATABASE_PATH', BASE_DIR / 'data' / 'app.db'))
PORT = int(os.environ.get('PORT', '8000'))
LOCK = threading.Lock()

ADMIN_EMAIL = 'admin@gmail.com'
ADMIN_PASSWORD = 'Admin123'
ADMIN_NAME = 'Admin'
CATEGORIES = ('jewelry', 'clothing', 'shoes', 'food')
ORDER_STATUSES = ('Received', 'New', 'Confirmed', 'Preparing', 'Delivered', 'Cancelled')
EMAIL_RE = re.compile(r'^[^\s@]+@[^\s@]+\.[^\s@]{2,}$')
PHONE_RE = re.compile(r'^(\+92|92|0)?3\d{9}$|^\+?\d{10,15}$')

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  phone TEXT NOT NULL DEFAULT '',
  password_hash TEXT NOT NULL,
  salt TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'customer' CHECK(role IN ('customer','admin')),
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS products (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  cat TEXT NOT NULL CHECK(cat IN ('jewelry','clothing','shoes','food')),
  price INTEGER NOT NULL CHECK(price > 0),
  description TEXT NOT NULL DEFAULT '',
  image TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  order_code TEXT NOT NULL UNIQUE,
  user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  customer_name TEXT NOT NULL,
  customer_phone TEXT NOT NULL,
  customer_email TEXT NOT NULL DEFAULT '',
  city TEXT NOT NULL DEFAULT '',
  address TEXT NOT NULL DEFAULT '',
  payment TEXT NOT NULL DEFAULT '',
  delivery TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',
  items_json TEXT NOT NULL DEFAULT '[]',
  subtotal INTEGER NOT NULL DEFAULT 0,
  fee INTEGER NOT NULL DEFAULT 0,
  total INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'Received',
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS inquiries (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  type TEXT NOT NULL DEFAULT 'Custom Request',
  title TEXT NOT NULL DEFAULT '',
  customer_name TEXT NOT NULL,
  customer_phone TEXT NOT NULL,
  customer_email TEXT NOT NULL DEFAULT '',
  details TEXT NOT NULL DEFAULT '',
  estimate INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'New',
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS login_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL DEFAULT '',
  type TEXT NOT NULL DEFAULT 'Customer',
  result TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_products_cat ON products(cat);
CREATE INDEX IF NOT EXISTS idx_orders_created ON orders(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
"""

def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    conn.execute('PRAGMA journal_mode = WAL')
    return conn

def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 120000).hex()
    return salt, digest

def verify_password(password, salt, expected):
    _, digest = hash_password(password, salt)
    return hmac.compare_digest(digest, expected)

def fmt_price(n):
    return 'Rs. ' + f'{int(n):,}'

def seed_products(conn):
    count = conn.execute('SELECT COUNT(*) FROM products').fetchone()[0]
    if count:
        return
    seed_file = BASE_DIR / 'data' / 'seed_products.json'
    items = []
    if seed_file.exists():
        items = json.loads(seed_file.read_text(encoding='utf-8'))
    now = int(time.time())
    conn.executemany(
        'INSERT INTO products(title,cat,price,description,image,created_at,updated_at) VALUES(?,?,?,?,?,?,?)',
        [(p['title'], p['cat'], int(p['price_num']), p.get('desc',''), p.get('img',''), now, now) for p in items])
    conn.commit()

def seed_admin(conn):
    row = conn.execute("SELECT id FROM users WHERE email=? COLLATE NOCASE", (ADMIN_EMAIL,)).fetchone()
    if row:
        return
    salt, digest = hash_password(ADMIN_PASSWORD)
    conn.execute(
        "INSERT INTO users(name,email,phone,password_hash,salt,role,created_at) VALUES(?,?,?,?,?,'admin',?)",
        (ADMIN_NAME, 'Admin@gmail.com', '03415191770', digest, salt, int(time.time())))
    conn.commit()

def init_db():
    conn = connect()
    conn.executescript(SCHEMA)
    conn.commit()
    seed_admin(conn)
    seed_products(conn)
    conn.close()

def user_public(u):
    return {'id': u['id'], 'name': u['name'], 'email': u['email'], 'phone': u['phone'],
            'role': u['role'], 'created': time.strftime('%d/%m/%Y, %I:%M %p', time.localtime(u['created_at']))}

def product_public(p):
    return {'id': p['id'], 'cat': p['cat'], 'img': p['image'], 'title': p['title'],
            'desc': p['description'], 'price': fmt_price(p['price']), 'price_num': p['price']}

def order_public(o):
    try:
        items = json.loads(o['items_json'] or '[]')
    except Exception:
        items = []
    ts = o['created_at'] * 1000
    return {'id': o['id'], 'orderId': o['order_code'], 'ts': ts,
            'date': time.strftime('%d/%m/%Y, %I:%M %p', time.localtime(o['created_at'])),
            'customer': {'name': o['customer_name'], 'phone': o['customer_phone'], 'email': o['customer_email'],
                         'city': o['city'], 'address': o['address'], 'payment': o['payment'],
                         'delivery': o['delivery'], 'notes': o['notes']},
            'items': items, 'subtotal': o['subtotal'], 'fee': o['fee'], 'total': o['total'],
            'status': o['status'], 'userEmail': o['customer_email']}

def inquiry_public(q):
    ts = q['created_at'] * 1000
    return {'id': q['id'], 'ts': ts, 'date': time.strftime('%d/%m/%Y, %I:%M %p', time.localtime(q['created_at'])),
            'status': q['status'], 'type': q['type'], 'title': q['title'],
            'customer': {'name': q['customer_name'], 'phone': q['customer_phone'], 'email': q['customer_email']},
            'details': q['details'], 'total': q['estimate']}

class ApiError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message

def valid_email(v): return bool(EMAIL_RE.match(str(v or '').strip()))
def valid_phone(v): return bool(PHONE_RE.match(re.sub(r'[\s\-()]', '', str(v or ''))))

class Handler(BaseHTTPRequestHandler):
    server_version = 'MaisonMaroonSQL/1.0'

    # ---------- helpers ----------
    def log_message(self, fmt, *args):
        print('%s - %s' % (self.address_string(), fmt % args), flush=True)

    def send_json(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, Authorization')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, OPTIONS')
        self.end_headers()
        self.wfile.write(body)

    def read_body(self):
        length = int(self.headers.get('Content-Length') or 0)
        if length > 3_000_000:
            raise ApiError(413, 'Request too large (image too big?). Max 3MB.')
        raw = self.rfile.read(length) if length else b'{}'
        try:
            return json.loads(raw.decode() or '{}')
        except Exception:
            raise ApiError(400, 'Invalid JSON body.')

    def bearer_user(self, conn):
        auth = self.headers.get('Authorization') or ''
        token = auth[7:].strip() if auth.lower().startswith('bearer ') else ''
        if not token:
            return None, None
        row = conn.execute(
            'SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires_at>?',
            (token, int(time.time()))).fetchone()
        return (row, token) if row else (None, token)

    def require_user(self, conn):
        user, _ = self.bearer_user(conn)
        if not user:
            raise ApiError(401, 'Please login first.')
        return user

    def require_admin(self, conn):
        user = self.require_user(conn)
        if user['role'] != 'admin':
            raise ApiError(403, 'Admin access only.')
        return user

    def make_session(self, conn, user):
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        conn.execute('INSERT INTO sessions(token,user_id,created_at,expires_at) VALUES(?,?,?,?)',
                     (token, user['id'], now, now + 7 * 24 * 3600))
        conn.commit()
        return token

    def log_login(self, conn, email, typ, result):
        conn.execute('INSERT INTO login_log(email,type,result,created_at) VALUES(?,?,?,?)',
                     ((email or '-'), typ, result, int(time.time())))
        conn.commit()

    # ---------- routing ----------
    def do_OPTIONS(self):
        self.send_json(204, {})

    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith('/api/'):
            return self.handle_api('GET', path)
        return self.serve_static(path)

    def do_POST(self):
        path = urlparse(self.path).path
        if path.startswith('/api/'):
            return self.handle_api('POST', path)
        self.send_json(404, {'error': 'Not found'})

    def do_PUT(self):
        path = urlparse(self.path).path
        if path.startswith('/api/'):
            return self.handle_api('PUT', path)
        self.send_json(404, {'error': 'Not found'})

    def do_DELETE(self):
        path = urlparse(self.path).path
        if path.startswith('/api/'):
            return self.handle_api('DELETE', path)
        self.send_json(404, {'error': 'Not found'})

    def serve_static(self, raw_path):
        rel = unquote(raw_path).lstrip('/')
        if rel == '' :
            rel = 'index.html'
        target = (SITE_DIR / rel).resolve()
        # Block database / code / non-web files from the internet
        try:
            inside = target.is_relative_to(SITE_DIR.resolve())
        except Exception:
            inside = False
        parts = target.parts
        if (not inside or target.suffix.lower() in ('.db', '.py', '.sql', '.md')
                or 'data' in parts or target.name.endswith(('-wal', '-shm'))
                or not target.is_file()):
            body = b'Not found'
            self.send_response(404)
            self.send_header('Content-Type', 'text/plain')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        data = target.read_bytes()
        mime = mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store' if target.name == 'index.html' else 'public, max-age=3600')
        self.end_headers()
        self.wfile.write(data)

    def handle_api(self, method, path):
        path = path.rstrip('/') or '/'
        seg = [s for s in path.split('/') if s]
        conn = connect()
        try:
            with LOCK:
                return self.route_api(conn, method, seg)
        except ApiError as e:
            self.send_json(e.status, {'error': e.message})
        except Exception as e:
            print('API error:', repr(e), flush=True)
            self.send_json(500, {'error': 'Server error. Please try again.'})
        finally:
            conn.close()

    def route_api(self, conn, method, seg):
        # seg[0] == 'api'
        if len(seg) < 2:
            raise ApiError(404, 'Unknown API route.')
        res = seg[1]

        if res == 'health' and method == 'GET':
            n = conn.execute('SELECT COUNT(*) FROM products').fetchone()[0]
            return self.send_json(200, {'ok': True, 'database': 'SQLite (SQL)', 'products': n})

        # ----- products (public read) -----
        if res == 'products':
            if method == 'GET' and len(seg) == 2:
                rows = conn.execute('SELECT * FROM products ORDER BY cat, id').fetchall()
                return self.send_json(200, [product_public(r) for r in rows])
            if method == 'POST' and len(seg) == 2:
                self.require_admin(conn)
                b = self.read_body()
                prod = self.validate_product(b)
                now = int(time.time())
                cur = conn.execute(
                    'INSERT INTO products(title,cat,price,description,image,created_at,updated_at) VALUES(?,?,?,?,?,?,?)',
                    (prod['title'], prod['cat'], prod['price'], prod['desc'], prod['img'], now, now))
                conn.commit()
                row = conn.execute('SELECT * FROM products WHERE id=?', (cur.lastrowid,)).fetchone()
                return self.send_json(201, product_public(row))
            if len(seg) == 3 and seg[2].isdigit():
                pid = int(seg[2])
                if method == 'PUT':
                    self.require_admin(conn)
                    b = self.read_body()
                    prod = self.validate_product(b)
                    cur = conn.execute(
                        'UPDATE products SET title=?,cat=?,price=?,description=?,image=?,updated_at=? WHERE id=?',
                        (prod['title'], prod['cat'], prod['price'], prod['desc'], prod['img'], int(time.time()), pid))
                    conn.commit()
                    if cur.rowcount == 0:
                        raise ApiError(404, 'Product not found.')
                    row = conn.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
                    return self.send_json(200, product_public(row))
                if method == 'DELETE':
                    self.require_admin(conn)
                    cur = conn.execute('DELETE FROM products WHERE id=?', (pid,))
                    conn.commit()
                    if cur.rowcount == 0:
                        raise ApiError(404, 'Product not found.')
                    return self.send_json(200, {'ok': True})
            raise ApiError(404, 'Unknown products route.')

        # ----- auth -----
        if res == 'auth' and len(seg) == 3:
            action = seg[2]
            if action == 'register' and method == 'POST':
                b = self.read_body()
                name = str(b.get('name') or '').strip()
                email = str(b.get('email') or '').strip()
                phone = str(b.get('phone') or '').strip()
                password = str(b.get('password') or '')
                if len(name) < 3: raise ApiError(400, 'Please enter your full name (at least 3 characters).')
                if not valid_email(email): raise ApiError(400, 'Please enter a valid email address.')
                if email.lower() == ADMIN_EMAIL:
                    raise ApiError(400, 'This email belongs to the ADMIN. Admins do not register — they login via the Admin Login. Please use your own email.')
                if not valid_phone(phone): raise ApiError(400, 'Please enter a valid phone / WhatsApp number.')
                if len(password) < 6: raise ApiError(400, 'Password must be at least 6 characters.')
                if conn.execute('SELECT id FROM users WHERE email=? COLLATE NOCASE', (email,)).fetchone():
                    raise ApiError(409, 'An account with this email already exists. Please login instead.')
                salt, digest = hash_password(password)
                cur = conn.execute(
                    "INSERT INTO users(name,email,phone,password_hash,salt,role,created_at) VALUES(?,?,?,?,?,'customer',?)",
                    (name, email, phone, digest, salt, int(time.time())))
                conn.commit()
                user = conn.execute('SELECT * FROM users WHERE id=?', (cur.lastrowid,)).fetchone()
                token = self.make_session(conn, user)
                self.log_login(conn, email, 'Customer', 'Success (registered)')
                return self.send_json(201, {'token': token, 'user': user_public(user)})
            if action == 'login' and method == 'POST':
                b = self.read_body()
                email = str(b.get('email') or '').strip()
                password = str(b.get('password') or '')
                if email.lower() == ADMIN_EMAIL:
                    self.log_login(conn, email, 'Admin', 'Failed — used Customer Login')
                    raise ApiError(403, 'This is the ADMIN account. Please use the Admin Login tab — admins cannot login here.')
                user = conn.execute('SELECT * FROM users WHERE email=? COLLATE NOCASE', (email,)).fetchone()
                if not user or user['role'] != 'customer' or not verify_password(password, user['salt'], user['password_hash']):
                    self.log_login(conn, email or '-', 'Customer', 'Failed')
                    raise ApiError(401, 'Invalid email or password.')
                token = self.make_session(conn, user)
                self.log_login(conn, email, 'Customer', 'Success')
                return self.send_json(200, {'token': token, 'user': user_public(user)})
            if action == 'admin-login' and method == 'POST':
                b = self.read_body()
                email = str(b.get('email') or '').strip()
                password = str(b.get('password') or '')
                user = conn.execute('SELECT * FROM users WHERE email=? COLLATE NOCASE', (email,)).fetchone() if email else None
                if not user or user['role'] != 'admin' or not verify_password(password, user['salt'], user['password_hash']):
                    self.log_login(conn, email or '-', 'Admin', 'Failed — access denied')
                    raise ApiError(403, 'Admin access denied. Only the exact admin email + password can login here.')
                token = self.make_session(conn, user)
                self.log_login(conn, email, 'Admin', 'Success')
                return self.send_json(200, {'token': token, 'user': user_public(user)})
            raise ApiError(404, 'Unknown auth route.')

        if res == 'me' and method == 'GET':
            user = self.require_user(conn)
            return self.send_json(200, user_public(user))

        # ----- orders -----
        if res == 'orders' and method == 'POST' and len(seg) == 2:
            user = self.require_user(conn)  # must be logged in (customer or admin)
            b = self.read_body()
            cust = b.get('customer') or {}
            name = str(cust.get('name') or user['name']).strip()
            phone = str(cust.get('phone') or user['phone']).strip()
            email = str(cust.get('email') or user['email']).strip()
            if len(name) < 3: raise ApiError(400, 'Please enter your full name.')
            if not valid_phone(phone): raise ApiError(400, 'Please enter a valid phone / WhatsApp number.')
            if email and not valid_email(email): raise ApiError(400, 'Please enter a valid email address.')
            items = b.get('items') or []
            if not isinstance(items, list) or not items: raise ApiError(400, 'Your cart is empty.')
            clean_items, subtotal = [], 0
            for it in items[:50]:
                try:
                    price = int(it.get('price')); qty = int(it.get('qty', 1))
                except Exception:
                    raise ApiError(400, 'Invalid item in cart.')
                if price < 1 or qty < 1 or qty > 50: raise ApiError(400, 'Invalid item price/quantity.')
                title = str(it.get('title') or 'Product')[:200]
                subtotal += price * qty
                clean_items.append({'id': it.get('id'), 'title': title, 'cat': str(it.get('cat') or '')[:60],
                                    'price': price, 'qty': qty, 'img': str(it.get('img') or '')[:500],
                                    'meta': str(it.get('meta') or '')[:2000]})
            delivery = str(cust.get('delivery') or b.get('delivery') or 'Standard')[:80]
            fee = 0 if delivery.lower().startswith('standard') else 500
            total = subtotal + fee
            code = self.new_order_code(conn)
            cur = conn.execute(
                'INSERT INTO orders(order_code,user_id,customer_name,customer_phone,customer_email,city,address,payment,delivery,notes,items_json,subtotal,fee,total,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (code, user['id'], name, phone, email, str(cust.get('city') or '')[:80], str(cust.get('address') or '')[:500],
                 str(cust.get('payment') or '')[:80], delivery, str(cust.get('notes') or '')[:2000],
                 json.dumps(clean_items), subtotal, fee, total, 'Received', int(time.time())))
            conn.commit()
            row = conn.execute('SELECT * FROM orders WHERE id=?', (cur.lastrowid,)).fetchone()
            return self.send_json(201, order_public(row))

        # ----- inquiries (custom jewelry requests) -----
        if res == 'inquiries' and method == 'POST' and len(seg) == 2:
            user, _ = self.bearer_user(conn)  # optional login
            b = self.read_body()
            cust = b.get('customer') or {}
            name = str(cust.get('name') or (user['name'] if user else '')).strip()
            phone = str(cust.get('phone') or (user['phone'] if user else '')).strip()
            email = str(cust.get('email') or (user['email'] if user else '')).strip()
            if len(name) < 3: raise ApiError(400, 'Please enter your name.')
            if not valid_phone(phone): raise ApiError(400, 'Please enter a valid phone number.')
            details = str(b.get('details') or '')[:5000]
            if len(details) < 5: raise ApiError(400, 'Please describe your custom request.')
            try: estimate = int(b.get('total') or 0)
            except Exception: estimate = 0
            cur = conn.execute(
                'INSERT INTO inquiries(user_id,type,title,customer_name,customer_phone,customer_email,details,estimate,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                (user['id'] if user else None, str(b.get('type') or 'Custom Request')[:80], str(b.get('title') or '')[:200],
                 name, phone, email, details, max(estimate, 0), 'New', int(time.time())))
            conn.commit()
            row = conn.execute('SELECT * FROM inquiries WHERE id=?', (cur.lastrowid,)).fetchone()
            return self.send_json(201, inquiry_public(row))

        # ----- admin -----
        if res == 'admin':
            self.require_admin(conn)
            if len(seg) == 3 and seg[2] == 'inbox' and method == 'GET':
                orders = conn.execute('SELECT * FROM orders ORDER BY created_at DESC').fetchall()
                inqs = conn.execute('SELECT * FROM inquiries ORDER BY created_at DESC').fetchall()
                return self.send_json(200, {'orders': [order_public(o) for o in orders],
                                            'inquiries': [inquiry_public(q) for q in inqs]})
            if len(seg) == 3 and seg[2] == 'users' and method == 'GET':
                rows = conn.execute("SELECT * FROM users WHERE role='customer' ORDER BY created_at DESC").fetchall()
                return self.send_json(200, [user_public(u) for u in rows])
            if len(seg) == 3 and seg[2] == 'login-log' and method == 'GET':
                rows = conn.execute('SELECT * FROM login_log ORDER BY id DESC LIMIT 80').fetchall()
                return self.send_json(200, [{'email': r['email'], 'type': r['type'], 'result': r['result'],
                                              'date': time.strftime('%d/%m/%Y, %I:%M %p', time.localtime(r['created_at']))} for r in rows])
            if len(seg) == 3 and seg[2] == 'set-status' and method == 'POST':
                b = self.read_body()
                kind, status = b.get('kind'), str(b.get('status') or '')
                if status not in ORDER_STATUSES: raise ApiError(400, 'Invalid status.')
                if kind == 'order':
                    cur = conn.execute('UPDATE orders SET status=? WHERE order_code=? OR CAST(id AS TEXT)=?', (status, str(b.get('code')), str(b.get('id') or '')))
                elif kind == 'inquiry':
                    cur = conn.execute('UPDATE inquiries SET status=? WHERE CAST(id AS TEXT)=? OR CAST(created_at*1000 AS TEXT)=?', (status, str(b.get('id') or ''), str(b.get('id') or '')))
                else:
                    raise ApiError(400, 'Invalid kind.')
                conn.commit()
                if cur.rowcount == 0: raise ApiError(404, 'Record not found.')
                return self.send_json(200, {'ok': True})
            if len(seg) == 3 and seg[2] == 'delete' and method == 'POST':
                b = self.read_body()
                kind = b.get('kind')
                if kind == 'order':
                    cur = conn.execute('DELETE FROM orders WHERE order_code=? OR CAST(id AS TEXT)=?', (str(b.get('code')), str(b.get('id') or '')))
                elif kind == 'inquiry':
                    cur = conn.execute('DELETE FROM inquiries WHERE CAST(id AS TEXT)=? OR CAST(created_at*1000 AS TEXT)=?', (str(b.get('id') or ''), str(b.get('id') or '')))
                elif kind == 'user':
                    cur = conn.execute("DELETE FROM users WHERE email=? COLLATE NOCASE AND role='customer'", (str(b.get('email') or ''),))
                else:
                    raise ApiError(400, 'Invalid kind.')
                conn.commit()
                if cur.rowcount == 0: raise ApiError(404, 'Record not found.')
                return self.send_json(200, {'ok': True})
            raise ApiError(404, 'Unknown admin route.')

        raise ApiError(404, 'Unknown API route.')

    def validate_product(self, b):
        title = str(b.get('title') or '').strip()
        cat = str(b.get('cat') or '').strip()
        desc = str(b.get('desc') or '').strip()
        img = str(b.get('img') or '').strip()
        try: price = int(float(b.get('price')))
        except Exception: raise ApiError(400, 'Please enter a valid price in Rs.')
        if len(title) < 3: raise ApiError(400, 'Product title must be at least 3 characters.')
        if cat not in CATEGORIES: raise ApiError(400, 'Invalid category.')
        if price < 1: raise ApiError(400, 'Price must be greater than 0.')
        if '"' in img or "'" in img: raise ApiError(400, 'Invalid image URL.')
        if not img:
            img = f'images/{cat}-1.jpg'
        return {'title': title[:200], 'cat': cat, 'price': price, 'desc': desc[:1000], 'img': img[:2000]}

    def new_order_code(self, conn):
        for _ in range(20):
            code = 'MM-' + time.strftime('%Y%m%d') + '-' + str(secrets.randbelow(9000) + 1000)
            if not conn.execute('SELECT id FROM orders WHERE order_code=?', (code,)).fetchone():
                return code
        return 'MM-' + str(int(time.time()))

def main():
    init_db()
    server = ThreadingHTTPServer(('0.0.0.0', PORT), Handler)
    print(f'Maison Maroon SQL server on http://0.0.0.0:{PORT}  DB={DB_PATH}', flush=True)
    server.serve_forever()

if __name__ == '__main__':
    main()
