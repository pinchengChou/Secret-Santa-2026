import asyncio, hashlib, hmac, ipaddress, json, os, re, secrets, smtplib, sqlite3, ssl, time
from contextlib import contextmanager, asynccontextmanager
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import parse_qs
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from jinja2 import Environment, FileSystemLoader, select_autoescape

ROOT = Path(__file__).resolve().parent
PROFILE = os.environ.get('GIFT_PROFILE','legacy').lower()
if PROFILE not in ('legacy','test','production'): raise RuntimeError('Invalid GIFT_PROFILE')
DATA = Path(os.environ.get('GIFT_DATA_DIR', ROOT / {'legacy':'data','test':'data-test','production':'data-production'}[PROFILE]))
DATA.mkdir(parents=True, exist_ok=True)
CONFIG = DATA / 'local-secrets.json'
if not CONFIG.exists():
    initial = {'secret': secrets.token_hex(32), 'password': secrets.token_urlsafe(14)}
    try:
        fd = os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f: json.dump(initial, f)
        if not os.environ.get('ADMIN_PASSWORD'):
            if PROFILE=='legacy': print('首次啟動管理員密碼：', initial['password'], flush=True)
            else: print('管理員密碼已建立於 local-secrets.json（請勿分享）',flush=True)
    except FileExistsError: pass
local = json.loads(CONFIG.read_text(encoding='utf-8'))
SECRET = os.environ.get('SESSION_SECRET', local['secret'])
PASSWORD = os.environ.get('ADMIN_PASSWORD', local['password'])
DB = DATA / 'gift.sqlite3'
MODE = os.environ.get('MAIL_MODE', 'test').lower()
if PROFILE=='test' and MODE!='test': raise RuntimeError('測試環境不可正式寄信')
if MODE not in ('test','smtp'): raise RuntimeError('MAIL_MODE must be test or smtp')
TZ = ZoneInfo('Asia/Taipei')
FIELDS = [('name','姓名'),('phonetic','禮物注音'),('clue','線索'),('email','Email'),('store','收件 7-ELEVEN 店到店分店名'),('phone','收件電話')]
DEFAULTS = {'event_code': secrets.token_urlsafe(12) if PROFILE=='production' else '', 'phase':'registration','roster':'[]','target':'0','ready':'0','release_at':'2026-12-19T09:00','pack_date':'2026-12-18','mail_mode':MODE}
ENV = Environment(loader=FileSystemLoader(ROOT/'templates'), autoescape=select_autoescape(['html']))

@contextmanager
def db(write=False):
    c=sqlite3.connect(DB, timeout=15, isolation_level=None)
    c.row_factory=sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    if write: c.execute('BEGIN IMMEDIATE')
    try:
        yield c
        if write: c.commit()
    except BaseException:
        if write: c.rollback()
        raise
    finally: c.close()

def mail_config():
    path=DATA/'smtp-secrets.json'
    if os.environ.get('SMTP_PASSWORD'):
        return dict(sender=os.environ.get('SMTP_FROM',''),user=os.environ.get('SMTP_USER',''),password=os.environ['SMTP_PASSWORD'],host=os.environ.get('SMTP_HOST','smtp.gmail.com'),port=int(os.environ.get('SMTP_PORT','465')),name='Christmas Gift Bot')
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}

def deliver(address,subject,body,message_id=None):
    cfg=mail_config()
    if not cfg.get('password'): raise ValueError('SMTP 尚未設定')
    msg=EmailMessage(); msg['From']=f"{cfg['name']} <{cfg['sender']}>"; msg['To']=address; msg['Subject']=subject; msg.set_content(body)
    if message_id: msg['Message-ID']=message_id
    context=ssl.create_default_context()
    if cfg['port']==465:
        with smtplib.SMTP_SSL(cfg['host'],465,timeout=20,context=context) as smtp:
            smtp.login(cfg['user'],cfg['password']); smtp.send_message(msg)
    else:
        with smtplib.SMTP(cfg['host'],cfg['port'],timeout=20) as smtp:
            smtp.ehlo(); smtp.starttls(context=context); smtp.ehlo(); smtp.login(cfg['user'],cfg['password']); smtp.send_message(msg)

def init():
    with db() as c:
        c.executescript('''CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS participants(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, phonetic TEXT NOT NULL, clue TEXT NOT NULL, email TEXT NOT NULL, store TEXT NOT NULL, phone TEXT NOT NULL, edit_hash TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS matches(giver INTEGER PRIMARY KEY REFERENCES participants(id), recipient INTEGER UNIQUE NOT NULL REFERENCES participants(id), CHECK(giver<>recipient));
        CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY, phase TEXT NOT NULL, giver INTEGER NOT NULL REFERENCES participants(id), address TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', error TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0, updated INTEGER NOT NULL DEFAULT 0, UNIQUE(phase,giver));''')
    with db(True) as c:
        c.executemany('INSERT OR IGNORE INTO settings VALUES (?,?)', DEFAULTS.items())
        if PROFILE=='production' and not setting(c,'event_code'): put(c,'event_code',secrets.token_urlsafe(12))
        if PROFILE=='test' and setting(c,'mail_mode')!='test': raise RuntimeError('測試環境不可使用正式寄信資料庫。')
        if os.environ.get('MAIL_MODE') and setting(c,'mail_mode')!=MODE:
            if setting(c,'phase')!='registration': raise RuntimeError('抽籤後不得切換寄信模式；請另用新資料庫。')
            put(c,'mail_mode',MODE)

def setting(c,k): return c.execute('SELECT v FROM settings WHERE k=?',(k,)).fetchone()[0]
def put(c,k,v): c.execute('UPDATE settings SET v=? WHERE k=?',(str(v),k))
def state(c): return dict(c.execute('SELECT k,v FROM settings').fetchall())
def digest(s): return hashlib.sha256(s.encode()).hexdigest()
def names(c): return [r['name'] for r in c.execute('SELECT name FROM participants ORDER BY id')]
def roster(s): return json.loads(s['roster'])
def eligible(s, ns):
    r=roster(s)
    return len(ns)>=2 and ((set(ns)==set(r)) if r else (int(s['target'])>=2 and len(ns)==int(s['target'])))
def now(): return datetime.now(TZ)
def release_time(s): return datetime.fromisoformat(s['release_at']).replace(tzinfo=TZ)
def validate(f):
    d={k: str(f.get(k,'')).strip() for k,_ in FIELDS}
    limits={'name':60,'phonetic':150,'clue':1000,'email':254,'store':120,'phone':30}
    for k,label in FIELDS:
        if not d[k] or len(d[k])>limits[k]: raise ValueError(f'{label}必填，且不得超過 {limits[k]} 字。')
    if not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+',d['email']) or any(ch in d['email'] for ch in '\r\n,;'): raise ValueError('請輸入有效的 Email。')
    d['phone']=re.sub(r'[\s-]','',d['phone'])
    if not re.fullmatch(r'09\d{8}',d['phone']): raise ValueError('請填寫台灣手機號碼（09 開頭共 10 碼）。')
    if not re.search(r'[ㄅ-ㄩ]',d['phonetic']): raise ValueError('禮物注音至少須包含一個注音符號。')
    return d

def queue(c, phase):
    rows=c.execute('''SELECT a.id,a.email,b.name,b.phonetic,b.clue,b.store,b.phone FROM matches m JOIN participants a ON a.id=m.giver JOIN participants b ON b.id=m.recipient''').fetchall()
    s=state(c)
    for r in rows:
        if phase=='clue':
            subject='🎄 聖誕交換禮物｜你的匿名任務'
            body=f"你的交換禮物任務來了！\n\n禮物注音：{r['phonetic']}\n線索：{r['clue']}\n\n預算 NT$500 上下。請於 {s['pack_date']} 前買好禮物、寫好卡片並包裝完成。卡片可分享你的猜測思路、給對方 2027 年的祝福，或寫個笑話。\n請勿在群組公開你的線索或猜測對象。收件資訊將在大家準備完成後另行通知。\n\n匿名聖誕小幫手"
        else:
            subject='📦 聖誕交換禮物｜你的寄件資訊'
            body=f"可以準備寄出禮物囉！\n\n收件姓名：{r['name']}\n收件 7-ELEVEN 分店：{r['store']}\n收件電話：{r['phone']}\n\n請確認分店及電話後儘速寄出，並保留寄件憑證。目標為聖誕節前送達，實際到貨依物流為準。請勿公開或轉傳收件個資。\n\n匿名聖誕小幫手"
        c.execute('INSERT INTO outbox(phase,giver,address,subject,body) VALUES(?,?,?,?,?)',(phase,r['id'],r['email'],subject,body))

def release(c):
    s=state(c)
    if s['phase']!='drawn' or s['ready']!='1' or now()<release_time(s): return False
    if c.execute("SELECT COUNT(*) FROM outbox WHERE phase='clue' AND status NOT IN ('sent','simulated')").fetchone()[0]: return False
    queue(c,'shipping'); put(c,'phase','released'); return True

def send_one():
    with db(True) as c:
        r=c.execute("SELECT * FROM outbox WHERE status='pending' ORDER BY id LIMIT 1").fetchone()
        if not r: return False
        c.execute("UPDATE outbox SET status='sending',attempts=attempts+1,updated=? WHERE id=?",(int(time.time()),r['id']))
    try:
        with db() as c: active_mode=setting(c,'mail_mode')
        if PROFILE=='test' or active_mode=='test': result='simulated'
        else:
            deliver(r['address'],r['subject'],r['body'],f"<gift-{digest(SECRET)[:12]}-{r['id']}@secret-santa.local>")
            result='sent'
        err=''
    except Exception as e: result='failed'; err=type(e).__name__ # avoid logging addresses/secrets
    with db(True) as c: c.execute('UPDATE outbox SET status=?,error=?,updated=? WHERE id=?',(result,err,int(time.time()),r['id']))
    return True

def tick():
    with db(True) as c:
        # Interrupted deliveries require manual review; automatic retry can duplicate mail.
        c.execute("UPDATE outbox SET status='uncertain',error='Interrupted delivery' WHERE status='sending' AND updated<?",(int(time.time())-600,))
        release(c)
    for _ in range(30):
        if not send_one(): break

def backup_database():
    from backup_db import snapshot
    return snapshot(DB, DATA/'backups')

async def worker():
    next_backup=0
    while True:
        if time.monotonic()>=next_backup:
            try: await asyncio.to_thread(backup_database); next_backup=time.monotonic()+3600
            except Exception as e: print('Backup:',type(e).__name__,flush=True); next_backup=time.monotonic()+60
        try: await asyncio.to_thread(tick)
        except Exception as e: print('Mail worker:',type(e).__name__,flush=True)
        await asyncio.sleep(10)

@asynccontextmanager
async def lifespan(app):
    init(); task=asyncio.create_task(worker())
    try: yield
    finally:
        task.cancel()
        try: await task
        except asyncio.CancelledError: pass

app=FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')

SECURITY_HEADERS={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer','X-Frame-Options':'DENY','Content-Security-Policy':"default-src 'self'; style-src 'self'; img-src 'self' data:; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"}

@app.middleware('http')
async def headers(request,call_next):
    path=request.url.path
    if path not in ('/access','/healthz') and not path.startswith(('/admin','/static/')) and not auth(request):
        with db() as c: code=setting(c,'event_code')
        if code and not hmac.compare_digest(request.session.get('event_access',''),digest(code)):
            res=redirect('/access')
        else: res=await call_next(request)
    else: res=await call_next(request)
    res.headers.update(SECURITY_HEADERS)
    return res

# The admin console is reachable only from the host machine itself (never through a tunnel/proxy).
# A request is local only if the raw socket peer is loopback, the Host is a loopback name and no
# proxy/tunnel header is present. uvicorn may rewrite scope['client'] from X-Forwarded-For, which is
# why the headers are checked as well: a tunneled request always carries at least one of them.
LOCAL_HOSTS={'127.0.0.1','localhost','[::1]'}
PROXY_HEADERS={b'forwarded',b'x-real-ip',b'true-client-ip',b'via'}
PROXY_PREFIXES=(b'x-forwarded-',b'cf-',b'ngrok-')
def is_local(scope):
    client=scope.get('client')
    try:
        ip=ipaddress.ip_address(client[0])
        if getattr(ip,'ipv4_mapped',None): ip=ip.ipv4_mapped
        if not ip.is_loopback: return False
    except (TypeError,ValueError,IndexError): return False
    hosts=[v for k,v in scope.get('headers',()) if k==b'host']
    if len(hosts)!=1: return False
    host=hosts[0].decode('latin-1').strip().lower()
    host=host[:host.index(']')+1] if host.startswith('[') and ']' in host else host.rsplit(':',1)[0] if host.count(':')==1 else host
    if host not in LOCAL_HOSTS: return False
    return not any(k in PROXY_HEADERS or k.startswith(PROXY_PREFIXES) for k,_ in scope.get('headers',()))
def is_admin_path(path): return path.lower().startswith('/admin')

class AdminGate:
    """Outermost ASGI layer: non-local admin requests get a bare 404 before any session/passcode logic.
    Local requests use a session cookie without the Secure flag (plain http on the host machine);
    every other request keeps COOKIE_SECURE as configured."""
    def __init__(self,app):
        self.app=app
        opts=dict(secret_key=SECRET,same_site='lax',max_age=43200)
        self.secure=SessionMiddleware(app,https_only=os.environ.get('COOKIE_SECURE','0')=='1',**opts)
        self.plain=SessionMiddleware(app,https_only=False,**opts)
    async def __call__(self,scope,receive,send):
        if scope['type'] not in ('http','websocket'): return await self.app(scope,receive,send)
        local=is_local(scope)
        if not local and is_admin_path(scope['path']):
            if scope['type']=='websocket': return await send({'type':'websocket.close','code':1008})
            return await JSONResponse({'detail':'Not Found'},status_code=404,headers=SECURITY_HEADERS)(scope,receive,send)
        await (self.plain if local else self.secure)(scope,receive,send)

app.add_middleware(AdminGate)

def csrf(req):
    if 'csrf' not in req.session: req.session['csrf']=secrets.token_urlsafe(24)
    return req.session['csrf']
def render(req,template,status=200,**kw):
    return HTMLResponse(ENV.get_template(template).render(csrf=csrf(req),fields=FIELDS,mode=kw.pop('mode',MODE),local_admin=is_local(req.scope),**kw),status_code=status)
def redirect(path): return RedirectResponse(path,status_code=303)
def auth(req): return req.session.get('admin') is True
async def form(req):
    if req.headers.get('content-type','').split(';')[0]!='application/x-www-form-urlencoded': raise ValueError('無效表單格式。')
    raw=await req.body()
    if len(raw)>20000: raise ValueError('表單過大。')
    f={k:v[-1] for k,v in parse_qs(raw.decode(),keep_blank_values=True,max_num_fields=40).items()}
    if not hmac.compare_digest(f.get('csrf',''),csrf(req)): raise ValueError('表單已過期，請重新整理。')
    return f

def home(req, error='', values=None, edit=False, status=200):
    with db() as c: s=state(c); ns=names(c)
    r=roster(s); return render(req,'home.html',status=status,s=s,ns=ns,missing=[n for n in r if n not in ns],total=len(r) or int(s['target']),error=error,v=values or {},edit=edit)

@app.get('/healthz')
def health():
    with db() as c: c.execute('SELECT 1').fetchone()
    return {'status':'ok'}

access_attempts=[]
@app.get('/access')
def access_page(req:Request): return render(req,'access.html',error='')
@app.post('/access')
async def access_submit(req:Request):
    try:
        f=await form(req); t=time.monotonic()
        access_attempts[:]=[x for x in access_attempts if t-x<60]
        if len(access_attempts)>=30: raise ValueError('嘗試過多，請一分鐘後再試。')
        access_attempts.append(t)
        with db() as c: code=setting(c,'event_code')
        if not hmac.compare_digest(f.get('code','').strip().encode(),code.encode()): raise ValueError('活動通行碼錯誤。')
        req.session['event_access']=digest(code); return redirect('/')
    except ValueError as e: return render(req,'access.html',status=400,error=str(e))

@app.get('/')
def index(req:Request): return home(req)
@app.get('/edit')
def edit_page(req:Request): return render(req,'edit.html',error='')
@app.post('/edit')
async def edit_lookup(req:Request):
    try:
        f=await form(req)
        with db() as c:
            if setting(c,'phase')!='registration': raise ValueError('抽籤後不能修改資料。')
            r=c.execute('SELECT * FROM participants WHERE name=? AND edit_hash=?',(f.get('name','').strip(),digest(f.get('code','').strip()))).fetchone()
        if not r: raise ValueError('姓名或修改碼不正確，請洽管理員。')
        req.session['edit_id']=r['id']; req.session['edit_hash']=r['edit_hash']; return home(req,values=dict(r),edit=True)
    except ValueError as e: return render(req,'edit.html',status=400,error=str(e))

@app.post('/confirm')
async def confirm(req:Request):
    f={}
    try:
        f=await form(req); d=validate(f); editing=f.get('edit')=='1'
        with db() as c:
            s=state(c); check_registration(c,s,d,req,editing)
        # Bind confirmation to exact normalized values and the current session; no PII in cookies.
        sig=sign_confirmation(req,d,editing)
        return render(req,'confirm.html',d=d,edit=editing,sig=sig)
    except ValueError as e: return home(req,error=str(e),values=f,edit=f.get('edit')=='1',status=400)

def sign_confirmation(req,d,editing):
    payload=json.dumps([csrf(req),d,editing,req.session.get('edit_id') if editing else None],ensure_ascii=False,sort_keys=True)
    return hmac.new(SECRET.encode(),payload.encode(),hashlib.sha256).hexdigest()

def check_registration(c,s,d,req,editing):
    if s['phase']!='registration': raise ValueError('登錄已截止。')
    eid=None
    if editing:
        eid=req.session.get('edit_id'); rh=req.session.get('edit_hash','')
        if not eid or not c.execute('SELECT id FROM participants WHERE id=? AND edit_hash=?',(eid,rh)).fetchone(): raise ValueError('修改授權已失效，請重新輸入修改碼。')
    r=roster(s)
    if r and d['name'] not in r: raise ValueError('姓名不在參加名單中，請與管理員確認。')
    if c.execute('SELECT id FROM participants WHERE name=? AND id<>?',(d['name'],eid or -1)).fetchone(): raise ValueError('此姓名已登錄，請使用修改資料功能。')
    if not editing and not r and int(s['target']) and len(names(c))>=int(s['target']): raise ValueError('登錄人數已滿，請聯絡管理員。')
    return eid

@app.post('/save')
async def save(req:Request):
    f={}
    try:
        f=await form(req); d=validate(f); editing=f.get('edit')=='1'
        if f.get('action')=='back': return home(req,values=d,edit=editing)
        if not hmac.compare_digest(f.get('sig',''),sign_confirmation(req,d,editing)): raise ValueError('資料已變更，請重新確認。')
        with db(True) as c:
            eid=check_registration(c,state(c),d,req,editing)
            code=secrets.token_urlsafe(12)
            if editing: c.execute('UPDATE participants SET name=?,phonetic=?,clue=?,email=?,store=?,phone=?,edit_hash=? WHERE id=?',(*d.values(),digest(code),eid))
            else: c.execute('INSERT INTO participants(name,phonetic,clue,email,store,phone,edit_hash) VALUES(?,?,?,?,?,?,?)',(*d.values(),digest(code)))
        req.session.pop('edit_id',None); req.session.pop('edit_hash',None)
        return render(req,'success.html',name=d['name'],code=code,edit=editing)
    except ValueError as e: return home(req,error=str(e),values=f,edit=f.get('edit')=='1',status=400)

@app.get('/admin/login')
def login_page(req:Request): return render(req,'login.html',error='')
# Single process deployment: basic global throttle protects login; use HTTPS and reverse-proxy rate limits in production.
login_attempts=[]
@app.post('/admin/login')
async def login(req:Request):
    try:
        f=await form(req); t=time.monotonic(); login_attempts[:]=[x for x in login_attempts if t-x<60]
        if len(login_attempts)>=8: raise ValueError('登入嘗試過多，請一分鐘後再試。')
        login_attempts.append(t)
        if not hmac.compare_digest(f.get('password','').encode(),PASSWORD.encode()): raise ValueError('密碼錯誤。')
        req.session.clear(); req.session['admin']=True; login_attempts.clear(); return redirect('/admin')
    except ValueError as e: return render(req,'login.html',status=400,error=str(e))

def dashboard(req,error='',status=200):
    if not auth(req): return redirect('/admin/login')
    with db() as c:
        s=state(c); ns=names(c); people=c.execute('SELECT id,name FROM participants ORDER BY id').fetchall(); jobs=c.execute('SELECT o.id,o.phase,o.status,o.attempts,o.error,o.updated,p.name FROM outbox o JOIN participants p ON p.id=o.giver ORDER BY o.id').fetchall()
    return render(req,'admin.html',status=status,s=s,ns=ns,people=people,jobs=jobs,roster_text='\n'.join(roster(s)),can_draw=eligible(s,ns),can_release=s['phase']=='drawn' and s['ready']=='1' and now()>=release_time(s),error=error,mode=s['mail_mode'],smtp={k:v for k,v in mail_config().items() if k!='password'},smtp_env=bool(os.environ.get('SMTP_PASSWORD') or os.environ.get('MAIL_MODE')),profile=PROFILE)

@app.get('/admin')
def admin(req:Request): return dashboard(req)
@app.get('/admin/add')
def admin_add(req:Request):
    if not auth(req): return redirect('/admin/login')
    with db() as c:
        if setting(c,'phase')!='registration': return dashboard(req,'抽籤後已鎖定名單。',400)
    return render(req,'admin_add.html',d={},error='',step='entry')

@app.post('/admin/add')
async def admin_add_save(req:Request):
    if not auth(req): return redirect('/admin/login')
    f={}
    try:
        f=await form(req); d=validate(f); action=f.get('action')
        if action=='back': return render(req,'admin_add.html',d=d,error='',step='entry')
        with db(True) as c:
            check_registration(c,state(c),d,req,False)
            sig=sign_confirmation(req,d,False)
            if action=='confirm': return render(req,'admin_add.html',d=d,error='',step='confirm',sig=sig)
            if action!='save' or not hmac.compare_digest(f.get('sig',''),sig): raise ValueError('請重新確認資料。')
            code=secrets.token_urlsafe(12)
            c.execute('INSERT INTO participants(name,phonetic,clue,email,store,phone,edit_hash) VALUES(?,?,?,?,?,?,?)',(*d.values(),digest(code)))
        return render(req,'admin_add.html',d=d,error='',step='success',code=code)
    except ValueError as e: return render(req,'admin_add.html',status=400,d=f,error=str(e),step='entry')

@app.post('/admin/action')
async def admin_action(req:Request):
    if not auth(req): return redirect('/admin/login')
    try:
        f=await form(req); action=f.get('action','')
        if action=='logout': req.session.clear(); return redirect('/')
        if action=='backup':
            await asyncio.to_thread(backup_database)
            return dashboard(req,'資料庫備份完成。')
        with db(True) as c:
            s=state(c)
            if action in ('settings','delete','draw') and s['phase']!='registration': raise ValueError('抽籤後已鎖定名單與設定。')
            if action=='settings':
                r=[x.strip() for x in f.get('roster','').splitlines() if x.strip()]
                if len(r)!=len(set(r)) or any(len(x)>60 for x in r): raise ValueError('名單姓名不可重複，且每個姓名最多 60 字。')
                try: target=int(f.get('target','0') or 0); pack=datetime.fromisoformat(f['pack_date']); rel=datetime.fromisoformat(f['release_at'])
                except (ValueError,KeyError): raise ValueError('人數或日期格式有誤。')
                if not 0<=target<=500 or len(r)>500 or len(r)==1 or target==1: raise ValueError('請設定 2–500 人（0 表示未設定）。')
                if rel.tzinfo or pack.tzinfo or rel.date()<=pack.date(): raise ValueError('寄件資訊發送日須晚於包裝截止日。')
                ns=names(c)
                if r and not set(ns)<=set(r): raise ValueError('已有登錄者不在新名單內，請先處理。')
                if not r and target and target<len(ns): raise ValueError('預計人數不得少於已登錄人數。')
                put(c,'roster',json.dumps(r,ensure_ascii=False)); put(c,'target',len(r) if r else target); put(c,'pack_date',pack.date().isoformat()); put(c,'release_at',rel.strftime('%Y-%m-%dT%H:%M'))
            elif action=='event_code':
                code=f.get('event_code','').strip()
                if PROFILE=='production' and not code: raise ValueError('正式環境不可關閉通行碼。')
                if code and (len(code)<12 or len(code)>80): raise ValueError('通行碼請使用 12–80 字元。')
                put(c,'event_code',code)
            elif action=='retry_failed':
                if f.get('confirm')!='yes': raise ValueError('請確認重寄可能造成重複收信。')
                c.execute("UPDATE outbox SET status='pending',error='' WHERE status='failed'")
            elif action=='delete':
                if f.get('confirm')!='yes': raise ValueError('請先勾選確認刪除。')
                c.execute('DELETE FROM participants WHERE id=?',(int(f['id']),))
            elif action=='draw':
                if f.get('confirm')!='yes' or not eligible(s,names(c)): raise ValueError('請確認人數到齊，且所有人資料無誤。')
                if PROFILE=='production' and s['mail_mode']!='smtp': raise ValueError('正式環境抽籤前請先設定正式 SMTP 寄信。')
                if s['mail_mode']=='smtp' and not mail_config().get('password'): raise ValueError('請先設定 SMTP。')
                ids=[r[0] for r in c.execute('SELECT id FROM participants')]; secrets.SystemRandom().shuffle(ids)
                c.executemany('INSERT INTO matches VALUES (?,?)',zip(ids,ids[1:]+ids[:1])); queue(c,'clue'); put(c,'phase','drawn')
            elif action=='ready':
                if s['phase']!='drawn': raise ValueError('目前不能更改準備狀態。')
                put(c,'ready','1' if f.get('confirm')=='yes' else '0')
            elif action=='release':
                if f.get('confirm')!='yes' or not release(c): raise ValueError('尚未符合寄件資訊發送條件（日期、全員準備、第一階段寄信完成）。')
            elif action=='retry':
                if f.get('confirm')!='yes': raise ValueError('請確認重寄可能造成重複收信。')
                c.execute("UPDATE outbox SET status='pending',error='' WHERE id=? AND status IN ('failed','uncertain')",(int(f['id']),))
            else: raise ValueError('不支援的操作。')
        return redirect('/admin')
    except (ValueError,KeyError) as e: return dashboard(req,str(e),400)
    except (OSError,sqlite3.Error): return dashboard(req,'資料庫或備份操作失敗，請檢查磁碟及權限。',500)

@app.get('/admin/preview/{job_id}')
def preview(req:Request,job_id:int):
    if not auth(req): return redirect('/admin/login')
    with db() as c: active_mode=setting(c,'mail_mode')
    if active_mode!='test': return HTMLResponse('正式模式不提供信件內容預覽。',status_code=403)
    with db() as c: r=c.execute('SELECT * FROM outbox WHERE id=?',(job_id,)).fetchone()
    if not r: return HTMLResponse('Not found',status_code=404)
    return render(req,'preview.html',r=r)


@app.post('/admin/mail')
async def admin_mail(req:Request):
    if not auth(req): return redirect('/admin/login')
    try:
        f=await form(req); action=f.get('action')
        if action=='save':
            with db(True) as c:
                if setting(c,'phase')!='registration': raise ValueError('抽籤後不得修改寄信設定。')
                if os.environ.get('MAIL_MODE') or os.environ.get('SMTP_PASSWORD'): raise ValueError('環境變數已管理寄信設定。')
                sender=f.get('sender','').strip(); name=f.get('sender_name','').strip(); password=''.join(f.get('password','').split())
                if not re.fullmatch(r'[^\s@<>]+@gmail\.com',sender,re.I) or not name or len(name)>80 or any(x in name for x in '\r\n<>'): raise ValueError('請輸入有效 Gmail 及寄件名稱。')
                old=mail_config()
                if not password and old.get('sender')==sender: password=old.get('password','')
                if not re.fullmatch(r'[A-Za-z0-9]{16}',password): raise ValueError('請輸入 16 位應用程式密碼。')
                port=int(f.get('port','465')); mode=f.get('mode')
                if port not in (465,587) or mode not in ('test','smtp'): raise ValueError('設定無效。')
                if PROFILE=='test' and mode!='test': raise ValueError('測試環境禁止正式活動寄信。')
                tmp=DATA/'smtp-secrets.tmp'; fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
                with os.fdopen(fd,'w',encoding='utf-8') as fp: json.dump(dict(sender=sender,user=sender,password=password,host='smtp.gmail.com',port=port,name=name),fp)
                os.replace(tmp,DATA/'smtp-secrets.json'); put(c,'mail_mode',mode)
            return dashboard(req,'寄信設定已儲存。')
        if action=='test':
            address=f.get('recipient','').strip()
            if not re.fullmatch(r'[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+',address): raise ValueError('測試收件地址無效。')
            await asyncio.to_thread(deliver,address,'[TEST] 匿名任務測試','禮物注音：ㄅ ㄗ\n線索：冬天會用到。')
            try: await asyncio.to_thread(deliver,address,'[TEST] 寄件資訊測試','收件姓名：測試人員\n門市：測試門市\n電話：0900000000')
            except Exception as e: return dashboard(req,'第一封已接受；第二封失敗：'+type(e).__name__,400)
            return dashboard(req,'兩封測試信均已由 SMTP 接受，請確認收件匣。')
        raise ValueError('不支援的操作。')
    except ValueError as e: return dashboard(req,str(e),400)
    except Exception as e: return dashboard(req,'寄信操作失敗：'+type(e).__name__,400)
