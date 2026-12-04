"""Email recovery and optional provider sign-in for the website."""
import base64
from email.message import EmailMessage
import hashlib
import hmac
import json
import os
import re
import secrets
import smtplib
import ssl
from urllib.parse import unquote, urlencode
from urllib.request import Request, urlopen

from storage import ApiError, digest, limit, new_session, next_month, now, password_hash, write

PROVIDERS = {
    'google': ('https://accounts.google.com/o/oauth2/v2/auth', 'https://oauth2.googleapis.com/token', 'openid email profile'),
    'github': ('https://github.com/login/oauth/authorize', 'https://github.com/login/oauth/access_token', 'read:user user:email'),
}


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS oauth_state(
            hash TEXT PRIMARY KEY, browser TEXT NOT NULL, provider TEXT NOT NULL,
            verifier TEXT NOT NULL, destination TEXT NOT NULL, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS oauth_identity(
            provider TEXT NOT NULL, subject TEXT NOT NULL, uid INTEGER NOT NULL REFERENCES users(id),
            PRIMARY KEY(provider,subject));
        CREATE TABLE IF NOT EXISTS recovery(
            email TEXT PRIMARY KEY, hash TEXT NOT NULL, tries INTEGER NOT NULL, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS email_challenges(
            email TEXT NOT NULL,purpose TEXT NOT NULL,hash TEXT NOT NULL,tries INTEGER NOT NULL,expires INTEGER NOT NULL,
            PRIMARY KEY(email,purpose));
        CREATE TABLE IF NOT EXISTS verified_mail(
            uid INTEGER PRIMARY KEY REFERENCES users(id),email TEXT UNIQUE NOT NULL);
    """)


def credentials(provider):
    prefix = 'MOODISLE_' + provider.upper()
    return os.getenv(prefix + '_CLIENT_ID'), os.getenv(prefix + '_CLIENT_SECRET')


def options():
    enabled = bool(os.getenv('MOODISLE_SMTP_HOST') and os.getenv('MOODISLE_SMTP_FROM'))
    return {'providers': [p for p in PROVIDERS if all(credentials(p))], 'recovery': enabled,
            'signup_code': enabled, 'login_code': enabled}


def valid_email(value):
    if not isinstance(value, str) or len(value) > 254 or not re.fullmatch(r'[^@\s\x00-\x1f]+@[^@\s\x00-\x1f]+\.[^@\s\x00-\x1f]+', value):
        raise ApiError(400, '请填写有效邮箱 / Enter a valid email.')
    return value.lower()


def mail_code(email, code, purpose='recovery'):
    msg = EmailMessage()
    msg['From'], msg['To'] = os.environ['MOODISLE_SMTP_FROM'], email
    action = {'signup':'注册邮箱 / Verify registration', 'login':'邮箱登录 / Sign in',
              'recovery':'密码重置 / Reset password'}[purpose]
    msg['Subject'] = '梗屿 Moodisle · ' + action
    msg.set_content(f'{action}\n验证码 / Your code: {code}\n10 分钟内有效。This code expires in 10 minutes.')
    tls = ssl.create_default_context()
    host = os.environ['MOODISLE_SMTP_HOST']
    port = int(os.getenv('MOODISLE_SMTP_PORT', '465'))
    if port == 465:
        smtp = smtplib.SMTP_SSL(host, port, timeout=12, context=tls)
    else:
        smtp = smtplib.SMTP(host, port, timeout=12)
    with smtp:
        if port != 465:
            smtp.starttls(context=tls)
        if os.getenv('MOODISLE_SMTP_USER'):
            smtp.login(os.environ['MOODISLE_SMTP_USER'], os.environ['MOODISLE_SMTP_PASSWORD'])
        smtp.send_message(msg)


def code_hash(db, email, code, purpose='recovery'):
    secret = db.execute("SELECT value FROM installation WHERE name='pepper'").fetchone()[0]
    message = email+'|'+code if purpose=='recovery' else purpose+'|'+email+'|'+code
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


def request_email_challenge(db, purpose, data, peer):
    if not options()['login_code']:
        raise ApiError(503, '本站尚未启用验证邮件 / Email verification is unavailable.')
    email = valid_email(data.get('email'))
    limit(db,'email-code-ip-'+peer,15,600)
    limit(db,'email-code-day-'+peer,60,86400)
    limit(db,'email-code-mail-'+digest(email),3,600)
    limit(db,'email-code-address-day-'+digest(email),12,86400)
    if purpose=='signup':
        eligible = not db.execute('SELECT 1 FROM users WHERE email=?',(email,)).fetchone()
    else:
        eligible = db.execute('SELECT 1 FROM verified_mail WHERE email=?',(email,)).fetchone()
    if eligible:
        code = f'{secrets.randbelow(1000000):06d}'
        hashed = code_hash(db,email,code,purpose)
        with write(db):
            db.execute('DELETE FROM email_challenges WHERE expires<=?',(now(),))
            db.execute('INSERT OR REPLACE INTO email_challenges VALUES(?,?,?,0,?)',(email,purpose,hashed,now()+600))
        try:
            mail_code(email,code,purpose)
        except (OSError, smtplib.SMTPException, ValueError, KeyError):
            db.execute('DELETE FROM email_challenges WHERE email=? AND purpose=? AND hash=?',(email,purpose,hashed))
            raise ApiError(503, '邮件服务暂不可用 / Email delivery is unavailable.')
    return {'received':True}


def consume_challenge(db, purpose, email, code):
    """Called inside the transaction which applies the verified operation."""
    row = db.execute('SELECT * FROM email_challenges WHERE email=? AND purpose=?',(email,purpose)).fetchone()
    if not row or row['tries']>=5 or row['expires']<=now():
        return False
    if isinstance(code,str) and re.fullmatch(r'[0-9]{6}',code) and hmac.compare_digest(row['hash'],code_hash(db,email,code,purpose)):
        db.execute('DELETE FROM email_challenges WHERE email=? AND purpose=?',(email,purpose))
        return True
    db.execute('UPDATE email_challenges SET tries=tries+1 WHERE email=? AND purpose=?',(email,purpose))
    return False


def code_login(web, data):
    if not options()['login_code']:
        raise ApiError(503,'本站尚未启用邮箱验证码登录 / Email sign-in is unavailable.')
    email = valid_email(data.get('email'))
    db = web.db
    limit(db,'email-login-'+web.client_ip,25,600)
    with write(db):
        verified = db.execute('SELECT uid FROM verified_mail WHERE email=?',(email,)).fetchone()
        valid = consume_challenge(db,'login',email,data.get('code'))
        if verified and valid:
            token = new_session(db,verified[0])
    if not verified or not valid:
        raise ApiError(400,'验证码无效或已过期 / Invalid or expired code.')
    web.json_response({'signed_in':True,'user_id':verified[0]},headers=web.cookie_header(token,2592000))


def recovery(db, action, data, peer):
    if not options()['recovery']:
        raise ApiError(503, '本站暂未启用找回邮件 / Email recovery is unavailable.')
    email = valid_email(data.get('email'))
    limit(db, 'recovery-ip-'+peer, 25, 600)
    if action == 'request':
        limit(db, 'recovery-mail-'+digest(email), 3, 600)
        if db.execute('SELECT 1 FROM users WHERE email=?', (email,)).fetchone():
            code = f'{secrets.randbelow(1000000):06d}'
            hashed = code_hash(db, email, code)
            db.execute('INSERT OR REPLACE INTO recovery VALUES(?,?,0,?)', (email, hashed, now()+600))
            try:
                mail_code(email, code)
            except (OSError, smtplib.SMTPException, ValueError, KeyError):
                db.execute('DELETE FROM recovery WHERE email=? AND hash=?', (email, hashed))
                raise ApiError(503, '邮件服务暂不可用 / Email delivery is unavailable.')
        return {'received': True}
    pwd, code = data.get('password'), data.get('code')
    if not isinstance(pwd, str) or not 8 <= len(pwd) <= 256 or not isinstance(code, str) or not re.fullmatch('[0-9]{6}', code):
        raise ApiError(400, '请检查验证码和新密码 / Check the code and new password.')
    with write(db):
        row = db.execute('SELECT * FROM recovery WHERE email=?', (email,)).fetchone()
        valid = row and row['expires'] > now() and row['tries'] < 5 and hmac.compare_digest(row['hash'], code_hash(db, email, code))
        if valid:
            salt = secrets.token_bytes(24)
            db.execute('UPDATE users SET salt=?,password=? WHERE email=?', (salt, password_hash(pwd,salt), email))
            db.execute('DELETE FROM sessions WHERE uid=(SELECT id FROM users WHERE email=?)', (email,))
            db.execute('DELETE FROM recovery WHERE email=?', (email,))
            db.execute('DELETE FROM email_challenges WHERE email=?',(email,))
            db.execute('INSERT OR IGNORE INTO verified_mail SELECT id,email FROM users WHERE email=?',(email,))
        elif row:
            db.execute('UPDATE recovery SET tries=tries+1 WHERE email=?', (email,))
    if not valid:
        raise ApiError(400, '验证码无效或已过期 / Invalid or expired code.')
    return {'changed': True}


def redirect(web, destination, headers=None):
    if destination.startswith('/'):
        destination=web.base_path+destination
    web.send_bytes(b'', 'text/plain', 303, dict(headers or {}, Location=destination))


def localized_next(query):
    lang = 'en' if query.get('lang') == 'en' else 'zh'
    path = query.get('next', '/dashboard')
    # Limit the return location to an on-site page, including its query.
    pathname=unquote(path.partition('?')[0])
    if (not re.fullmatch(r'/[\w/%?&=.+~-]{0,800}', path, re.ASCII) or pathname.startswith('//')
            or '\\' in pathname or '..' in pathname.split('/')):
        path = '/dashboard'
    return '/'+lang+path


def return_to_login(web, destination, reason):
    _, lang, path = destination.split('/', 2)
    query = urlencode({'auth_error': reason, 'next': '/' + path})
    return redirect(web, '/' + lang + '/login?' + query)


def provider_json(url, form=None, token=None):
    headers = {'Accept':'application/json', 'User-Agent':'Moodisle'}
    request = Request(url, data=urlencode(form).encode() if form is not None else None, headers=headers)
    if token:
        request.add_unredirected_header('Authorization', 'Bearer '+token)
    try:
        with urlopen(request, timeout=12) as reply:
            return json.loads(reply.read(1024*1024))
    except (OSError, ValueError):
        raise ApiError(502, '登录服务暂不可用 / The identity provider is unavailable.')


def identity(provider, token):
    if provider == 'google':
        data = provider_json('https://openidconnect.googleapis.com/v1/userinfo', token=token)
        if not isinstance(data, dict) or not data.get('sub') or data.get('email_verified') is not True:
            raise ApiError(403, '需要已验证的邮箱 / A verified email is required.')
        return str(data['sub']), valid_email(data.get('email')), str(data.get('name') or '')
    data = provider_json('https://api.github.com/user', token=token)
    addresses = provider_json('https://api.github.com/user/emails', token=token)
    if not isinstance(data, dict) or not data.get('id') or not isinstance(addresses, list):
        raise ApiError(502, '登录服务暂不可用 / The identity provider is unavailable.')
    address = next((v.get('email') for v in addresses if isinstance(v, dict)
                    and v.get('primary') is True and v.get('verified') is True), '')
    if not address:
        raise ApiError(403, '需要已验证的主邮箱 / A verified primary email is required.')
    return str(data['id']), valid_email(address), str(data.get('name') or data.get('login') or '')


def provider_login(web, provider, action):
    client, secret = credentials(provider)
    if not client or not secret:
        raise ApiError(503, '本站暂未启用此登录方式 / This sign-in method is unavailable.')
    db, q = web.db, web.query
    auth, exchange, scope = PROVIDERS[provider]
    callback = web.site_base+'/api/auth/'+provider+'/callback'
    if action == 'start':
        limit(db, 'oauth-start-'+web.client_ip, 30, 600)
        state, browser, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        db.execute('DELETE FROM oauth_state WHERE expires<=?', (now(),))
        db.execute('INSERT INTO oauth_state VALUES(?,?,?,?,?,?)', (digest(state),digest(browser),provider,verifier,localized_next(q),now()+600))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        dest = auth+'?'+urlencode(dict(client_id=client,redirect_uri=callback,response_type='code',scope=scope,state=state,
                                      code_challenge_method='S256',code_challenge=challenge))
        cookie = 'moodisle_oauth_'+digest(state)[:20]+'='+browser+'; Path='+web.base_path+'/api/auth; HttpOnly; SameSite=Lax; Max-Age=600'
        return redirect(web, dest, {'Set-Cookie': cookie+('; Secure' if web.origin.startswith('https://') else '')})
    state = digest(q.get('state', ''))
    # A separate binding lets two tabs complete their own login in either order.
    cookie = web.cookie.get('moodisle_oauth_'+state[:20]) or web.cookie.get('moodisle_oauth')
    with write(db):
        row = db.execute('SELECT * FROM oauth_state WHERE hash=? AND provider=? AND expires>?', (state,provider,now())).fetchone()
        if not row or not cookie or not hmac.compare_digest(row['browser'],digest(cookie.value)):
            raise ApiError(400, '登录已过期，请重试 / Sign in again.')
        db.execute('DELETE FROM oauth_state WHERE hash=?', (state,))
    if q.get('error') or not q.get('code'):
        reason = 'cancelled' if q.get('error') == 'access_denied' else 'provider'
        return return_to_login(web, row['destination'], reason)
    try:
        grant = provider_json(exchange, dict(client_id=client,client_secret=secret,grant_type='authorization_code',
                                             redirect_uri=callback,code=q['code'],code_verifier=row['verifier']))
        if not isinstance(grant, dict) or not isinstance(grant.get('access_token'), str) or not grant['access_token']:
            return return_to_login(web, row['destination'], 'provider')
        subject,email,name = identity(provider, grant['access_token'])
    except ApiError as error:
        reason = 'email' if error.status in (400, 403) else 'provider'
        return return_to_login(web, row['destination'], reason)
    with write(db):
        previous = db.execute('SELECT uid FROM oauth_identity WHERE provider=? AND subject=?', (provider,subject)).fetchone()
        if previous:
            uid = previous[0]
        else:
            if db.execute('SELECT 1 FROM users WHERE email=?', (email,)).fetchone():
                return return_to_login(web, row['destination'], 'existing')
            salt = secrets.token_bytes(24)
            uid = db.execute('INSERT INTO users(email,name,salt,password,reset) VALUES(?,?,?,?,?)',
                             (email,(name or email.split('@')[0])[:80],salt,secrets.token_bytes(32),next_month(now()))).lastrowid
            db.execute('INSERT INTO oauth_identity VALUES(?,?,?)', (provider,subject,uid))
        db.execute('INSERT OR IGNORE INTO verified_mail SELECT id,email FROM users WHERE id=? AND email=?',(uid,email))
        session = new_session(db, uid)
    destination = row['destination']
    # Bind a tab's explicit save action to the account that completed OAuth.
    intent = re.search(r'[?&]save_intent=([a-f0-9]{32})$', destination)
    if intent:
        destination += '#save-account=' + digest(intent[1] + ':' + str(uid))
    return redirect(web, destination, web.cookie_header(session,2592000))


def dispatch(web):
    if web.command == 'GET' and web.route == '/api/auth/options':
        return options()
    provider = re.fullmatch(r'/api/auth/(google|github)/(start|callback)', web.route)
    if web.command == 'GET' and provider:
        name, action = provider.groups()
        try:
            return provider_login(web, name, action)
        except ApiError as error:
            if action == 'callback' and error.status == 400:
                return return_to_login(web, '/zh/dashboard', 'expired')
            raise
    reset = re.fullmatch(r'/api/auth/recovery/(request|confirm)', web.route)
    if web.command == 'POST' and reset:
        return recovery(web.db,reset[1],web.body(),web.client_ip)
    request = re.fullmatch(r'/api/auth/email/(signup|login)/request',web.route)
    if web.command == 'POST' and request:
        return request_email_challenge(web.db,request[1],web.body(),web.client_ip)
    if web.command == 'POST' and web.route=='/api/auth/email/login/confirm':
        return code_login(web,web.body())
    raise ApiError(404, 'Not found.')
