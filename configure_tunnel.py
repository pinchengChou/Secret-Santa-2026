from pathlib import Path
from getpass import getpass
import os
root=Path(__file__).resolve().parent/'data-production'; root.mkdir(exist_ok=True)
token=getpass('Cloudflare Tunnel token (hidden; token only): ').strip()
if not token or any(ch.isspace() for ch in token): raise SystemExit('Invalid token.')
path=root/'tunnel-token.txt'; tmp=path.with_suffix('.tmp')
fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
with os.fdopen(fd,'w',encoding='utf-8') as f: f.write(token)
os.replace(tmp,path)
print('Token saved locally. Never share data-production.')
