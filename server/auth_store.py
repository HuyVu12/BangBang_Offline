"""Existing local web login semantics, persisted transactionally in SQLite."""
import hashlib
import os
import secrets
import threading
import time
from storage import connection
from account_lifecycle import account_lock, blocked, valid_user


def hash_pw(password, salt):
    return hashlib.sha256((salt+password).encode('utf-8')).hexdigest()


# Optional invite code for creating accounts on a shared server. Set it only in
# the server's environment (never in the repository); unset keeps the original
# single-machine behaviour where a first login creates the account.
REGISTRATION_CODE_ENV = 'BB_REGISTRATION_CODE'
CODE_ATTEMPTS_PER_MINUTE = 5


class Store:
    def __init__(self, path=None):
        self.path = path
        self._code_failures = []
        self._code_lock = threading.Lock()

    def _registration_allowed(self, code):
        required = os.environ.get(REGISTRATION_CODE_ENV, '')
        if not required:
            return True, None
        now = time.time()
        with self._code_lock:
            self._code_failures = [t for t in self._code_failures if now - t < 60]
            if len(self._code_failures) >= CODE_ATTEMPTS_PER_MINUTE:
                return False, 'Nhập sai mã đăng ký quá nhiều lần. Thử lại sau 1 phút.'
            if not code:
                return False, 'Tài khoản chưa tồn tại. Nhập mã đăng ký để tạo tài khoản mới.'
            if not secrets.compare_digest(code.encode('utf-8'), required.encode('utf-8')):
                self._code_failures.append(now)
                return False, 'Mã đăng ký không đúng.'
        return True, None

    def _mint(self, db, username):
        if not valid_user(db, username):
            return None, None
        token,cookie = secrets.token_hex(16),secrets.token_hex(16)
        db.execute('INSERT INTO sessions VALUES (?,?,?,?)',(token,username,cookie,time.time()+300))
        return token,cookie

    def login(self, username, password, registration_code=''):
        username = username.strip()
        # Explicit local test account requested by the owner. It still has a
        # stored salted password and follows the same session/identity checks.
        # Other accounts retain the existing registration/login length policy.
        local_test = username == '1' and len(password) >= 1
        if not local_test and (not 3<=len(username)<=32 or len(password)<6):
            return {'success':False,'message':'Tài khoản 3–32 ký tự, mật khẩu ≥ 6.'}
        with account_lock(username, self.path), connection(self.path,write=True) as db:
            if blocked(db, username):
                return {'success':False,'message':'Tài khoản đã bị xóa. Liên hệ quản trị local.'}
            user = db.execute('SELECT salt,pw FROM users WHERE username=?',(username,)).fetchone()
            if user is None:
                allowed, message = self._registration_allowed(registration_code)
                if not allowed:
                    return {'success': False, 'needsRegistrationCode': True, 'message': message}
                salt = secrets.token_hex(8)
                db.execute('INSERT INTO users VALUES (?,?,?,?)',
                           (username,salt,hash_pw(password,salt),int(time.time())))
            elif user['pw']!=hash_pw(password,user['salt']):
                return {'success':False,'message':'Sai tài khoản hoặc mật khẩu.'}
            token,cookie = self._mint(db,username)
        return dict(success=True,username=username,loginToken=token,cookie=cookie)

    def _session(self, field, value, lifetime, expected_username=None):
        if not value:
            return None
        # Resolve the username first, then re-read under the same account lock
        # as resets/deletion.  Never revive a session revoked between the reads.
        with connection(self.path) as db:
            candidate = db.execute(f'SELECT username FROM sessions WHERE {field}=? LIMIT 1', (value,)).fetchone()
        if candidate is None or expected_username is not None and candidate['username'] != expected_username:
            return None
        with account_lock(candidate['username'], self.path), connection(self.path,write=True) as db:
            row = db.execute(f'SELECT * FROM sessions WHERE {field}=? AND exp>=? LIMIT 1',
                             (value,time.time())).fetchone()
            if row is None or not valid_user(db, row['username']):
                return None
            exp = time.time()+lifetime
            db.execute('UPDATE sessions SET exp=? WHERE token=?',(exp,row['token']))
            return dict(username=row['username'],cookie=row['cookie'],exp=exp)

    def session_from_token(self, token, expected_username=None):
        return self._session('token',token,300,expected_username)

    def session_from_cookie(self, cookie):
        return self._session('cookie',cookie,3600)

    def mint_flash_token(self, username):
        with account_lock(username, self.path), connection(self.path,write=True) as db:
            return self._mint(db,username)[0]

    def refresh_from_cookie(self, cookie):
        """Revalidate the source cookie and mint AUTH atomically with resets.

        A prior session_from_cookie result is not an authorization to mint:
        an administrator may have reset the password since that lookup.
        """
        if not cookie:
            return None
        with connection(self.path) as db:
            candidate = db.execute('SELECT username FROM sessions WHERE cookie=? LIMIT 1', (cookie,)).fetchone()
        if candidate is None:
            return None
        with account_lock(candidate['username'], self.path), connection(self.path,write=True) as db:
            row = db.execute('SELECT username,token FROM sessions WHERE cookie=? AND exp>=? LIMIT 1',
                             (cookie,time.time())).fetchone()
            if row is None or not valid_user(db,row['username']):
                return None
            db.execute('UPDATE sessions SET exp=? WHERE token=?', (time.time()+3600,row['token']))
            token = self._mint(db,row['username'])[0]
            return dict(success=True,username=row['username'],loginToken=token) if token else None

    def logout_cookie(self, cookie):
        if cookie:
            with connection(self.path,write=True) as db:
                db.execute('DELETE FROM sessions WHERE cookie=?',(cookie,))
