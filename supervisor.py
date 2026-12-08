"""Single-instance local web server and optional Cloudflare connector supervisor."""
import argparse, os, shutil, subprocess, sys, time, urllib.request
from pathlib import Path
from contextlib import contextmanager

ROOT=Path(__file__).resolve().parent
@contextmanager
def locked(path):
    with open(path,'a+b') as f:
        f.seek(0,2)
        if f.tell()==0: f.write(b'0'); f.flush()
        f.seek(0)
        if os.name=='nt':
            import msvcrt
            try: msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            except OSError: raise SystemExit('This profile is already running.')
        else:
            import fcntl
            try: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError: raise SystemExit('This profile is already running.')
        yield

def healthy(port):
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/healthz',timeout=3) as r:
            return r.status==200
    except Exception: return False

def stop(p):
    if p and p.poll() is None:
        p.terminate()
        try: p.wait(timeout=10)
        except subprocess.TimeoutExpired: p.kill(); p.wait()

def main():
    p=argparse.ArgumentParser(); p.add_argument('profile',choices=['test','production']); p.add_argument('--tunnel',action='store_true'); args=p.parse_args()
    if args.tunnel and args.profile!='production': p.error('Tunnel requires production profile')
    data=ROOT/f'data-{args.profile}'; data.mkdir(exist_ok=True)
    port=8000 if args.profile=='test' else 8001
    env={k:v for k,v in os.environ.items() if k not in ('GIFT_DATA_DIR','MAIL_MODE','ADMIN_PASSWORD','SESSION_SECRET','COOKIE_SECURE','TUNNEL_TOKEN','TUNNEL_TOKEN_FILE') and not k.startswith('SMTP_')}
    env.update(GIFT_PROFILE=args.profile,GIFT_DATA_DIR=str(data),COOKIE_SECURE='1' if args.tunnel else '0',PYTHONUTF8='1')
    cloud=None; cloud_env=None
    if args.tunnel:
        exe=ROOT/'cloudflared.exe'; exe=str(exe) if exe.is_file() else shutil.which('cloudflared')
        token_path=data/'tunnel-token.txt'
        if not exe or not token_path.is_file() or not token_path.read_text(encoding='utf-8-sig').strip(): raise SystemExit('Install cloudflared and run configure-tunnel.bat first.')
        cloud=[exe,'tunnel','--no-autoupdate','run']; cloud_env=env.copy(); cloud_env['TUNNEL_TOKEN']=token_path.read_text(encoding='utf-8-sig').strip()
    web=tunnel=None
    with locked(data/'supervisor.lock'):
        if healthy(port): raise SystemExit('Port already serving a website. Stop the old process first.')
        log=data/'service.log'
        if log.exists() and log.stat().st_size>5_000_000:
            old=data/'service.previous.log'; old.unlink(missing_ok=True); log.replace(old)
        with log.open('ab',buffering=0) as out:
            def launch(cmd,child_env): return subprocess.Popen(cmd,cwd=ROOT,env=child_env,stdout=out,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL)
            try:
                print(f'{args.profile}: http://127.0.0.1:{port} | logs: {log}',flush=True)
                print(f'Admin password: {data / "local-secrets.json"} (created on first startup)',flush=True)
                failures=0; started=0.0
                while True:
                    if web is None or web.poll() is not None or failures>=3:
                        stop(tunnel); tunnel=None; stop(web)
                        if web is not None: time.sleep(5)
                        web=launch([sys.executable,'-m','uvicorn','app:app','--host','127.0.0.1','--port',str(port),'--no-access-log','--workers','1'],env)
                        started=time.monotonic(); failures=0
                    ok=healthy(port)
                    if ok:
                        failures=0
                        if cloud and (tunnel is None or tunnel.poll() is not None): tunnel=launch(cloud,cloud_env)
                    elif time.monotonic()-started>30: failures+=1
                    time.sleep(5)
            except KeyboardInterrupt: print('Stopping...',flush=True)
            finally: stop(tunnel); stop(web)

if __name__=='__main__': main()
