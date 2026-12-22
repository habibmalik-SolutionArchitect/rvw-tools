"""RVW readings API mock for P02-T06 and Lab 2 (build plan D2).

Standard library only. Serves a fixed, seeded set of 1,234 meter readings that follow
claude/rvw_data_model.md, with two pagination styles and switchable faults.

  GET  /health                         no credentials
  GET  /v1/readings?limit=&cursor=     cursor pagination, oldest first; Link: rel="next"
  GET  /v1/readings-by-offset?limit=&offset=   offset pagination, newest first
  POST /v1/accounts/{account}/readings submit a reading; honours Idempotency-Key
  POST /_faults                        lab control: set or reset a fault (JSON body)
  GET  /_stats                         lab control: connections and requests seen
  port 8081                            a listener whose queue is full: connections are never accepted

Credentials: X-API-Key: <key> or Authorization: Bearer <key>, compared with RVW_MOCK_KEY.
Every response carries X-Request-ID (the caller's, if it sent a sensible one).
"""
import base64, json, math, os, random, re, socket, sys, threading, time, uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

VERSION = 'rvw-mock 1.0'
KEY = os.environ.get('RVW_MOCK_KEY', '')
N = 1234
LOCK = threading.RLock()


def uuid7(ms, rng):
    """A UUID version 7 with a given millisecond time and seeded random bits."""
    v = (ms & ((1 << 48) - 1)) << 80
    v |= 0x7 << 76
    v |= rng.getrandbits(12) << 64
    v |= 0b10 << 62
    v |= rng.getrandbits(62)
    return str(uuid.UUID(int=v))


def z(dt):
    return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def make_data():
    """1,234 readings on 1 December 2026, accounts 40012000 to 40013233, 300 litres a day
    (rvw_data_model.md: reading 41 = 100,000 + a + 9,000 x 41). 40012345 pairs with RV23104567."""
    rng = random.Random(2026121601)
    base = datetime(2026, 12, 1, 8, 5, tzinfo=timezone.utc)
    rows = []
    for i in range(N):
        a = 12000 + i
        read_at = base + timedelta(seconds=2 * (i - 345))
        submitted = read_at + timedelta(seconds=90)
        src = rng.choices(['smart', 'customer', 'engineer', 'estimated'], [70, 20, 8, 2])[0]
        acct = f'{40000000 + a}'
        rows.append({
            'reading_id': uuid7(int(submitted.timestamp() * 1000), rng),
            'account_number': acct,
            'meter_serial': 'RV23104567' if acct == '40012345' else f'RV23{a:06d}',
            'register_litres': 100000 + a + 9000 * 41,
            'read_at': z(read_at),
            'source': src,
            'submitted_at': z(submitted),
        })
    rows.sort(key=lambda r: r['reading_id'])
    return rows


STATE = {}


def reset():
    STATE.update(rows=make_data(), fault={}, conns=0, reqs=0, idem={}, bucket=None, inserted=0,
                 rng=random.Random(7))


reset()


def log(conn, method, path, status, ms, rid, note=''):
    now = datetime.now(timezone.utc).strftime('%H:%M:%S.%f')[:-3]
    print(f'{now} conn={conn} {method} {path} {status} {ms}ms rid={rid}{(" " + note) if note else ""}', flush=True)


def problem(status, title, detail, extra=None):
    body = {'type': f'https://api.rvw.example/problems/{re.sub(r"[^a-z]+", "-", title.lower()).strip("-")}',
            'title': title, 'status': status, 'detail': detail}
    body.update(extra or {})
    return status, body


def enc_cursor(rid):
    return base64.urlsafe_b64encode(json.dumps({'after': rid}).encode()).decode().rstrip('=')


def dec_cursor(c):
    try:
        return json.loads(base64.urlsafe_b64decode(c + '=' * (-len(c) % 4)))['after']
    except Exception:
        return None


def new_reading(rng):
    """A reading submitted while the lab runs, for the insert fault."""
    with LOCK:
        STATE['inserted'] += 1
        k = STATE['inserted']
    a = 13233 + k
    now = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc) + timedelta(seconds=k)
    return {'reading_id': uuid7(int(now.timestamp() * 1000), rng), 'account_number': f'{40000000 + a}',
            'meter_serial': f'RV23{a:06d}', 'register_litres': 100000 + a + 9000 * 41, 'read_at': z(now),
            'source': 'smart', 'submitted_at': z(now + timedelta(seconds=90))}


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    disable_nagle_algorithm = True     # headers and body go in separate writes; without this, a
                                       # reused connection waits ~40 ms for a delayed ACK each time
    def version_string(self):
        return VERSION

    def setup(self):
        super().setup()
        with LOCK:
            STATE['conns'] += 1
            self.conn_no = STATE['conns']

    def log_message(self, *a):
        pass

    # ---- plumbing -------------------------------------------------------------
    def send_json(self, status, body, headers=None, trickle=None, truncate=False):
        data = json.dumps(body, indent=None, separators=(',', ':')).encode()
        self.send_response(status)
        ctype = 'application/problem+json' if status >= 400 else 'application/json'
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('X-Request-ID', self.rid)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        if truncate:
            self.send_header('Connection', 'close')
        self.end_headers()
        if trickle:
            chunk, gap = trickle
            for i in range(0, len(data), chunk):
                self.wfile.write(data[i:i + chunk])
                self.wfile.flush()
                time.sleep(gap)
        elif truncate:
            self.wfile.write(data[:len(data) // 2])
            self.wfile.flush()
            self.close_connection = True
        else:
            self.wfile.write(data)
        return status

    def body_json(self):
        n = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(n) if n else b''
        try:
            return json.loads(raw or b'{}')
        except ValueError:
            return None

    def authorised(self):
        given = self.headers.get('X-API-Key')
        auth = self.headers.get('Authorization', '')
        if not given and auth.startswith('Bearer '):
            given = auth[7:]
        if not given:
            return problem(401, 'Missing credentials', 'Send X-API-Key or Authorization: Bearer.')
        if not KEY or given != KEY:
            return problem(401, 'Invalid credentials', 'The key was not recognised.')
        return None

    def take_fault(self):
        """Return the fault to apply to this /v1 request, counting it down."""
        f = STATE['fault']
        if not f:
            return None
        with LOCK:
            if f.get('n') is not None:
                if f['n'] <= 0:
                    return None
                f['n'] -= 1
        return f

    def rate_limited(self):
        b = STATE['bucket']
        if not b:
            return None
        with LOCK:
            now = time.monotonic()
            b['tokens'] = min(b['capacity'], b['tokens'] + (now - b['t']) * b['refill'])
            b['t'] = now
            if b['tokens'] >= 1:
                b['tokens'] -= 1
                return None
            wait = math.ceil((1 - b['tokens']) / b['refill'])
        return wait

    # ---- requests -------------------------------------------------------------
    def handle_any(self, method):
        t0 = time.monotonic()
        url = urlsplit(self.path)
        q = {k: v[-1] for k, v in parse_qs(url.query).items()}
        rid = self.headers.get('X-Request-ID', '')
        self.rid = rid if re.fullmatch(r'[A-Za-z0-9._-]{8,64}', rid) else str(uuid.uuid4())
        note = ''
        with LOCK:
            STATE['reqs'] += 1
        try:
            status, note = self.route(method, url.path, q)
        except BrokenPipeError:
            status, note = 0, 'client gone'
        ms = round((time.monotonic() - t0) * 1000)
        if not url.path.startswith('/_'):
            log(self.conn_no, method, self.path, status, ms, self.rid, note)

    def do_GET(self):
        self.handle_any('GET')

    def do_POST(self):
        self.handle_any('POST')

    def route(self, method, path, q):
        if path == '/health' and method == 'GET':
            return self.send_json(200, {'status': 'ok', 'version': VERSION, 'readings': len(STATE['rows'])}), ''
        if path == '/_stats':
            return self.send_json(200, {'connections': STATE['conns'], 'requests': STATE['reqs']}), ''
        if path == '/_faults' and method == 'POST':
            f = self.body_json() or {}
            if f.get('mode') == 'reset':
                reset()
            elif f.get('mode') == 'ratelimit':
                STATE['bucket'] = {'capacity': f['capacity'], 'refill': f['refill'], 'tokens': f['capacity'],
                                   't': time.monotonic()}
            else:
                STATE['fault'] = f
            return self.send_json(200, {'fault': f}), ''
        if not path.startswith('/v1/'):
            return self.send_json(*problem(404, 'Not found', f'No resource at {path}.')), ''
        bad = self.authorised()
        if bad:
            return self.send_json(*bad), ''
        wait = self.rate_limited()
        if wait:
            return self.send_json(*problem(429, 'Too many requests', f'Rate limit exceeded; retry after {wait} s.'),
                                  headers={'Retry-After': str(wait)}), 'rate limited'
        f = self.take_fault() or {}
        mode = f.get('mode') if f.get('mode') != 'none' else None
        if mode == 'slow':
            time.sleep(f['seconds'])
        if mode == 'hang':
            time.sleep(3600)
            return 0, 'hung'
        if mode == 'fail' and not f.get('after_commit'):
            hdr = {'Retry-After': str(f['retry_after'])} if f.get('retry_after') else {}
            titles = {429: 'Too many requests', 500: 'Internal error', 502: 'Bad gateway', 503: 'Service unavailable'}
            return self.send_json(*problem(f['status'], titles.get(f['status'], 'Error'),
                                           'Injected fault (lab).'), headers=hdr), 'fault'
        if path == '/v1/readings' and method == 'GET':
            return self.list_cursor(q, f), mode or ''
        if path == '/v1/readings-by-offset' and method == 'GET':
            return self.list_offset(q, f), mode or ''
        m = re.fullmatch(r'/v1/accounts/(\d{8})/readings', path)
        if m and method == 'POST':
            return self.submit(m.group(1), f), mode or ''
        return self.send_json(*problem(404, 'Not found', f'No resource at {path}.')), ''

    def limit(self, q):
        try:
            n = int(q.get('limit', '50'))
        except ValueError:
            n = 0
        return n if 1 <= n <= 100 else None

    def list_cursor(self, q, f):
        n = self.limit(q)
        rows = STATE['rows']
        after = None
        if 'cursor' in q:
            after = dec_cursor(q['cursor'])
            if after is None:
                return self.send_json(*problem(422, 'Invalid request', 'One or more parameters are invalid.',
                                               {'errors': [{'field': 'cursor', 'message': 'not a valid cursor'}]}))
        if n is None:
            return self.send_json(*problem(422, 'Invalid request', 'One or more parameters are invalid.',
                                           {'errors': [{'field': 'limit', 'message': 'must be 1 to 100'}]}))
        start = 0
        if after:
            start = next((i for i, r in enumerate(rows) if r['reading_id'] > after), len(rows))
        page = rows[start:start + n]
        last = start + n >= len(rows)
        nxt = None if last else enc_cursor(page[-1]['reading_id'])
        hdr = {}
        if nxt:
            hdr['Link'] = f'</v1/readings?limit={n}&cursor={nxt}>; rel="next"'
        trickle = (f['chunk'], f['gap']) if f.get('mode') == 'trickle' else None
        truncate = f.get('mode') == 'truncate' and last
        status = self.send_json(200, {'items': page, 'next_cursor': nxt}, headers=hdr, trickle=trickle,
                                truncate=truncate)
        self.maybe_insert(f)
        return status

    def list_offset(self, q, f):
        n = self.limit(q)
        try:
            off = int(q.get('offset', '0'))
        except ValueError:
            off = -1
        if n is None or off < 0:
            return self.send_json(*problem(422, 'Invalid request', 'One or more parameters are invalid.',
                                           {'errors': [{'field': 'limit' if n is None else 'offset',
                                                        'message': 'out of range'}]}))
        newest = sorted(STATE['rows'], key=lambda r: r['reading_id'], reverse=True)
        page = newest[off:off + n]
        status = self.send_json(200, {'items': page, 'offset': off, 'limit': n, 'total': len(newest)})
        self.maybe_insert(f)
        return status

    def maybe_insert(self, f):
        """The insert fault: new readings arrive after each page is served, as in a live system."""
        if f.get('mode') == 'insert':
            with LOCK:
                for _ in range(f['per_page']):
                    STATE['rows'].append(new_reading(STATE['rng']))
                STATE['rows'].sort(key=lambda r: r['reading_id'])

    def submit(self, account, f):
        body = self.body_json()
        key = self.headers.get('Idempotency-Key')
        if key and key in STATE['idem']:
            return self.send_json(200, STATE['idem'][key], headers={'Idempotent-Replayed': 'true'})
        if not isinstance(body, dict) or not isinstance(body.get('register_litres'), int):
            return self.send_json(*problem(422, 'Invalid request', 'One or more fields are invalid.',
                                           {'errors': [{'field': 'register_litres', 'message': 'must be an integer'}]}))
        now = datetime.now(timezone.utc)
        r = {'reading_id': str(uuid.uuid7()) if hasattr(uuid, 'uuid7') else str(uuid.uuid4()),
             'account_number': account, 'meter_serial': body.get('meter_serial'),
             'register_litres': body['register_litres'], 'read_at': body.get('read_at'),
             'source': body.get('source', 'customer'), 'submitted_at': z(now)}
        STATE['rows'].append(r)
        if key:
            STATE['idem'][key] = r
        if f.get('mode') == 'fail' and f.get('after_commit'):
            return self.send_json(*problem(f['status'], 'Service unavailable', 'Injected fault after commit (lab).'))
        return self.send_json(201, r, headers={'Location': f'/v1/readings/{r["reading_id"]}'})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def busy_listener(port=8081):
    """A server too busy to accept: a listen queue of one, filled at once, so the kernel
    ignores every further connection attempt and the caller's connect timeout decides."""
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(('0.0.0.0', port))
    s.listen(0)
    fillers = []
    for _ in range(3):
        c = socket.socket()
        c.setblocking(False)
        try:
            c.connect(('127.0.0.1', port))
        except BlockingIOError:
            pass
        fillers.append(c)
    return s, fillers


if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    busy = busy_listener()
    print(f'{VERSION} on port {port}: {len(STATE["rows"])} readings; port 8081 never accepts', flush=True)
    Server(('0.0.0.0', port), Handler).serve_forever()
