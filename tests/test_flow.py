import os, tempfile, re, html, sys
from pathlib import Path
from datetime import datetime
os.environ['GIFT_DATA_DIR']=tempfile.mkdtemp(prefix='gift-test-')
os.environ['ADMIN_PASSWORD']='test-password-only'
os.environ['MAIL_MODE']='test'
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app as m
from fastapi.testclient import TestClient

def local(**kw):
    # Admin routes only answer genuine loopback requests, so the test client must look like one.
    return TestClient(m.app,base_url='http://127.0.0.1',client=('127.0.0.1',50000),**kw)

def field(response,name):
    return html.unescape(re.search(r'name="'+name+r'" value="([^"]*)"',response.text).group(1))
def post(client,url,source,**data):
    return client.post(url,data={'csrf':field(source,'csrf'),**data},follow_redirects=False)
def person(name,i):
    return dict(name=name,phonetic=f'ㄅ ㄗ {i}',clue=f'獨立線索{i}',email=f'user{i}@example.com',store=f'門市{i}',phone=f'091234567{i}',edit='0')

def test_full_flow():
    m.init()
    a=local(); p=local(); outsider=local()
    assert outsider.get('/admin',follow_redirects=False).status_code==303
    login=a.get('/admin/login'); assert post(a,'/admin/login',login,password='test-password-only').status_code==303
    panel=a.get('/admin'); assert post(a,'/admin/action',panel,action='settings',roster='測試甲\n測試乙\n測試丙',target='3',pack_date='2026-12-18',release_at='2026-12-19T09:00').status_code==303
    assert post(a,'/admin/action',a.get('/admin'),action='draw',confirm='yes').status_code==400
    assert '測試乙' in p.get('/').text
    codes={}
    for i,n in enumerate(['測試甲','測試乙','測試丙']):
        d=person(n,i); c=post(p,'/confirm',p.get('/'),**d); assert c.status_code==200
        assert d['email'] in c.text
        back=post(p,'/save',c,**d,sig=field(c,'sig'),action='back'); assert back.status_code==200 and d['email'] in back.text
        c=post(p,'/confirm',back,**d)
        s=post(p,'/save',c,**d,sig=field(c,'sig'),action='save'); assert s.status_code==200
        codes[n]=re.search(r'class="code">([^<]+)',s.text).group(1)
    public=outsider.get('/').text
    assert 'user0@example.com' not in public and '0912345670' not in public and '獨立線索0' not in public and '門市0' not in public
    assert post(p,'/confirm',p.get('/'),**person('測試甲',0)).status_code==400
    edit=post(p,'/edit',p.get('/edit'),name='測試甲',code=codes['測試甲']); assert edit.status_code==200
    d=person('測試甲',0);d.update(edit='1',clue='新線索甲')
    c=post(p,'/confirm',edit,**d)
    assert post(p,'/save',c,**{**d,'clue':'竄改'},sig=field(c,'sig'),action='save').status_code==400
    assert post(p,'/save',c,**d,sig=field(c,'sig'),action='save').status_code==200
    assert post(p,'/edit',p.get('/edit'),name='測試甲',code=codes['測試甲']).status_code==400
    with m.db() as db: pid=db.execute("SELECT id FROM participants WHERE name='測試乙'").fetchone()[0]
    assert post(a,'/admin/action',a.get('/admin'),action='delete',id=pid,confirm='yes').status_code==303
    d=person('測試乙',1)
    assert outsider.get('/admin/add',follow_redirects=False).status_code==303
    c=post(a,'/admin/add',a.get('/admin/add'),**d,action='confirm'); assert c.status_code==200
    assert post(a,'/admin/add',c,**{**d,'clue':'竄改'},sig=field(c,'sig'),action='save').status_code==400
    assert post(a,'/admin/add',c,**d,sig=field(c,'sig'),action='save').status_code==200
    assert post(a,'/admin/add',a.get('/admin/add'),**d,action='confirm').status_code==400
    assert post(a,'/admin/action',a.get('/admin'),action='draw',confirm='yes').status_code==303
    assert post(a,'/admin/action',a.get('/admin'),action='draw',confirm='yes').status_code==400
    assert a.get('/admin/add').status_code==400
    assert post(a,'/admin/action',a.get('/admin'),action='delete',id=pid,confirm='yes').status_code==400
    with m.db() as db:
        pairs=dict(db.execute('SELECT giver,recipient FROM matches').fetchall()); assert len(pairs)==3 and len(set(pairs.values()))==3 and all(x!=y for x,y in pairs.items())
        for r in db.execute('SELECT * FROM outbox'):
            assert r['phase']=='clue' and '門市' not in r['body'] and '091234' not in r['body'] and '測試甲' not in r['body']
    m.now=lambda: datetime(2026,12,18,12,tzinfo=m.TZ)
    m.tick()
    assert post(a,'/admin/action',a.get('/admin'),action='ready',confirm='yes').status_code==303
    m.tick()
    with m.db() as db: assert m.setting(db,'phase')=='drawn'
    m.now=lambda: datetime(2026,12,19,9,tzinfo=m.TZ)
    m.tick();m.tick()
    with m.db() as db:
        assert m.setting(db,'phase')=='released'
        assert db.execute('SELECT COUNT(*) FROM outbox').fetchone()[0]==6
        for r in db.execute("SELECT o.*,p.name,p.store,p.phone FROM outbox o JOIN matches m ON m.giver=o.giver JOIN participants p ON p.id=m.recipient WHERE o.phase='shipping'"):
            assert r['name'] in r['body'] and r['store'] in r['body'] and r['phone'] in r['body'] and r['status']=='simulated'
    assert outsider.get('/admin/preview/1',follow_redirects=False).status_code==303
    assert a.get('/admin/preview/1').status_code==200

def test_admin_smtp(monkeypatch,tmp_path):
    monkeypatch.setattr(m,'DATA',tmp_path); monkeypatch.setattr(m,'DB',tmp_path/'test.sqlite3'); monkeypatch.delenv('MAIL_MODE',raising=False)
    m.init(); a=local(); outsider=local()
    post(a,'/admin/login',a.get('/admin/login'),password='test-password-only')
    assert outsider.post('/admin/mail',data={},follow_redirects=False).status_code==303
    pw='abcdefghijklmnop'; cfg=dict(action='save',sender='bot@gmail.com',sender_name='Gift Bot',password=pw,port='465',mode='smtp')
    r=post(a,'/admin/mail',a.get('/admin'),**cfg); assert r.status_code==200 and pw not in r.text
    assert m.mail_config()['password']==pw
    messages=[]
    class SMTP:
        def __init__(self,*a,**kw): pass
        def __enter__(self): return self
        def __exit__(self,*a): pass
        def login(self,user,password): assert password==pw
        def send_message(self,msg): messages.append(msg)
    monkeypatch.setattr(m.smtplib,'SMTP_SSL',SMTP)
    assert post(a,'/admin/mail',a.get('/admin'),action='test',recipient='test@example.com').status_code==200
    assert len(messages)==2 and all(x['To']=='test@example.com' for x in messages)
    with m.db(True) as c:
        m.put(c,'target',2)
        for i in range(2):
            d=person('人'+str(i),i); d.pop('edit'); c.execute('INSERT INTO participants(name,phonetic,clue,email,store,phone,edit_hash) VALUES(?,?,?,?,?,?,?)',(*d.values(),'x'))
    assert post(a,'/admin/action',a.get('/admin'),action='draw',confirm='yes').status_code==303
    monkeypatch.setattr(m,'now',lambda:datetime(2026,12,18,12,tzinfo=m.TZ)); m.tick()
    assert len(messages)==4 and all('門市' not in x.get_content() for x in messages[2:])
    assert post(a,'/admin/mail',a.get('/admin'),**cfg).status_code==400
    assert post(a,'/admin/action',a.get('/admin'),action='ready',confirm='yes').status_code==303
    m.tick(); assert len(messages)==4
    monkeypatch.setattr(m,'now',lambda:datetime(2026,12,19,9,tzinfo=m.TZ)); m.tick(); m.tick()
    assert len(messages)==6 and all('門市' in x.get_content() for x in messages[4:])
    assert a.get('/admin/preview/1').status_code==403

def test_event_gate_backup_and_retry(monkeypatch,tmp_path):
    monkeypatch.setattr(m,'DATA',tmp_path); monkeypatch.setattr(m,'DB',tmp_path/'gift.sqlite3'); monkeypatch.setattr(m,'PROFILE','production'); m.init()
    a=local(); visitor=local()
    assert visitor.get('/',follow_redirects=False).headers['location']=='/access'
    assert visitor.get('/edit',follow_redirects=False).headers['location']=='/access'
    assert visitor.post('/save',data={},follow_redirects=False).headers['location']=='/access'
    assert visitor.get('/healthz').status_code==200
    assert post(a,'/admin/login',a.get('/admin/login'),password='test-password-only').status_code==303
    with m.db() as c: code=m.setting(c,'event_code')
    assert len(code)>=12
    assert post(visitor,'/access',visitor.get('/access'),code='wrong').status_code==400
    assert post(visitor,'/access',visitor.get('/access'),code=code).status_code==303
    assert visitor.get('/').status_code==200
    assert post(a,'/admin/action',a.get('/admin'),action='event_code',event_code='').status_code==400
    assert post(a,'/admin/action',a.get('/admin'),action='event_code',event_code='new-code-123456').status_code==303
    assert visitor.get('/',follow_redirects=False).headers['location']=='/access'
    with m.db(True) as c:
        for i in range(3):
            d=person('p'+str(i),i); d.pop('edit'); c.execute('INSERT INTO participants(name,phonetic,clue,email,store,phone,edit_hash) VALUES(?,?,?,?,?,?,?)',(*d.values(),'x'))
        m.put(c,'target',3)
        for i,status in enumerate(['failed','uncertain','sent'],1):
            c.execute("INSERT INTO outbox(phase,giver,address,subject,body,status) VALUES('clue',?,?,?,?,?)",(i,'x@example.com','x','x',status))
    assert post(a,'/admin/action',a.get('/admin'),action='draw',confirm='yes').status_code==400
    assert post(a,'/admin/action',a.get('/admin'),action='retry_failed',confirm='yes').status_code==303
    with m.db() as c: assert [r[0] for r in c.execute('SELECT status FROM outbox ORDER BY id')]==['pending','uncertain','sent']
    assert post(a,'/admin/action',a.get('/admin'),action='backup').status_code==200
    import sqlite3
    files=list((tmp_path/'backups').glob('*.sqlite3')); assert len(files)==1
    with sqlite3.connect(files[0]) as c: assert c.execute('SELECT COUNT(*) FROM participants').fetchone()[0]==3

def test_test_profile_rejects_live_mode(monkeypatch,tmp_path):
    monkeypatch.setattr(m,'DATA',tmp_path); monkeypatch.setattr(m,'DB',tmp_path/'gift.sqlite3'); monkeypatch.setattr(m,'PROFILE','test'); monkeypatch.delenv('MAIL_MODE',raising=False); m.init()
    a=local(); post(a,'/admin/login',a.get('/admin/login'),password='test-password-only')
    r=post(a,'/admin/mail',a.get('/admin'),action='save',sender='bot@gmail.com',sender_name='Bot',password='abcdefghijklmnop',port='465',mode='smtp')
    assert r.status_code==400 and not (tmp_path/'smtp-secrets.json').exists()

def test_admin_is_local_only():
    m.init()
    admin_paths=['/admin','/admin/login','/admin/add','/admin/preview/1','/admin/action','/admin/mail','/admin/','/admin/nope','/ADMIN']
    assert {r.path for r in m.app.routes if r.path.startswith('/admin')}<={'/admin','/admin/login','/admin/add','/admin/action','/admin/mail','/admin/preview/{job_id}'}
    a=local(); assert a.get('/admin/login').status_code==200
    assert post(a,'/admin/login',a.get('/admin/login'),password='test-password-only').status_code==303
    assert a.get('/admin').status_code==200 and '管理員' in a.get('/').text
    sc=a.get('/').headers.get('set-cookie','')
    assert 'secure' not in sc.lower()
    unknown=local().get('/no-such-page'); assert unknown.status_code in (303,404)
    hostile=[('example.ngrok-free.app',{}),('127.0.0.1.evil.com',{}),('localhost',{'X-Forwarded-For':'203.0.113.9'}),('localhost',{'X-Forwarded-Host':'x.example'}),
        ('localhost',{'X-Forwarded-Proto':'https'}),('localhost',{'X-Real-IP':'1.2.3.4'}),('localhost',{'Forwarded':'for=1.2.3.4'}),('localhost',{'CF-Connecting-IP':'1.2.3.4'}),
        ('localhost',{'CF-Ray':'abc'}),('localhost',{'Ngrok-Skip-Browser-Warning':'1'}),('localhost',{'ngrok-trace-id':'1'})]
    for host,hdr in hostile:
        c=TestClient(m.app,base_url='http://127.0.0.1',client=('127.0.0.1',50000))
        for path in admin_paths:
            r=c.get(path,headers={'Host':host,**hdr},follow_redirects=False)
            assert r.status_code==404 and r.json()=={'detail':'Not Found'} and 'set-cookie' not in r.headers, (host,hdr,path)
        # a valid admin session cookie must not help either
        r=a.get('/admin',headers={'Host':host,**hdr},follow_redirects=False); assert r.status_code==404, (host,hdr)
        assert c.post('/admin/login',data={'password':'test-password-only'},headers={'Host':host,**hdr},follow_redirects=False).status_code==404
    # non-loopback socket peer (e.g. LAN) with a loopback Host header
    far=TestClient(m.app,base_url='http://127.0.0.1',client=('192.168.1.20',50000))
    assert far.get('/admin/login',follow_redirects=False).status_code==404
    assert TestClient(m.app,base_url='http://localhost',client=('::1',50000)).get('/admin/login').status_code==200
    assert TestClient(m.app,base_url='http://localhost:8001',client=('127.0.0.1',50000)).get('/admin/login').status_code==200

def test_public_pages_hide_admin_link(monkeypatch):
    m.init()
    pub=TestClient(m.app,base_url='https://gift.example.com',client=('127.0.0.1',50000),headers={'X-Forwarded-For':'203.0.113.9'})
    r=pub.get('/'); assert r.status_code==200 and '/admin' not in r.text
    assert local().get('/').text.count('href="/admin"')==1

def test_cookie_secure_only_for_non_local(monkeypatch):
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route
    monkeypatch.setenv('COOKIE_SECURE','1')
    def page(req): req.session['x']=1; return PlainTextResponse('ok')
    gate=m.AdminGate(Starlette(routes=[Route('/',page),Route('/admin',page)]))
    pub=TestClient(gate,base_url='https://gift.example.com',client=('127.0.0.1',50000),headers={'X-Forwarded-For':'203.0.113.9'})
    assert 'secure' in pub.get('/').headers['set-cookie'].lower()
    loc=TestClient(gate,base_url='http://localhost',client=('127.0.0.1',50000))
    assert 'secure' not in loc.get('/admin').headers['set-cookie'].lower()

