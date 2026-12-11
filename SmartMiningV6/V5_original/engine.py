import json, time, subprocess, sqlite3, pathlib, urllib.request, urllib.parse, logging, re, sys, os, math
from safety import idle_seconds, temperatures as safe_temperatures, thermal_block
ROOT=pathlib.Path(__file__).resolve().parent

def rank(coins, profiles):
    out={}
    for p in profiles:
        if not p.get('enabled') or not p.get('wallet') or not p.get('args'): continue
        try:
            q=coins[p['coin']]; base=float(q['hash_rate']); rate=float(p['hashrate']); rev=float(str(q['revenue']).replace('$','').replace(',','').strip()); fee=float(p.get('fee',0))
            value=rev*rate/base*(1-fee)
            if base>0 and rate>0 and 0<=fee<1 and math.isfinite(value) and value>0 and q.get('algorithm')==p['algorithm']: out[p['coin']]=value
        except (KeyError,ValueError,TypeError,ZeroDivisionError): continue
    return out

def choose(scores,current,age,margin=.10,min_age=1800):
    if not scores: return None
    best=max(scores,key=scores.get)
    if current in scores and (age<min_age or scores[best]<=scores[current]*(1+margin)): return current
    return best

def fetch(url):
    req=urllib.request.Request(url,headers={'User-Agent':'SmartMiningV4/1.0'})
    with urllib.request.urlopen(req,timeout=15) as r: return json.load(r)['coins']

def temperatures():
    s=subprocess.check_output(['nvidia-smi','--query-gpu=temperature.gpu','--format=csv,noheader,nounits'],text=True,timeout=10)
    return max(float(x.strip()) for x in s.splitlines())

def notify(c,msg):
    if not c.get('telegram_token') or not c.get('chat_id'): return
    try:
        with urllib.request.urlopen('https://api.telegram.org/bot'+c['telegram_token']+'/sendMessage',urllib.parse.urlencode({'chat_id':c['chat_id'],'text':msg}).encode(),timeout=8) as r: r.read()
    except Exception: logging.warning('Telegram indisponible')

def stop(p):
    if p is not None and p.poll() is None:
        subprocess.run(['taskkill','/PID',str(p.pid),'/T','/F'],capture_output=True,timeout=20)
        p.wait(timeout=10)

def main():
    c=json.loads((ROOT/'config.json').read_text(encoding='utf-8-sig')); profiles=c['profiles']; active={p['coin']:p for p in profiles if p.get('enabled')}
    if len(active)!=sum(bool(p.get('enabled')) for p in profiles): raise ValueError('Profils dupliqués')
    if not active: raise SystemExit('Aucun profil activé : configurer un pool, wallet, mineur et benchmark.')
    if not 40<=c['resume_c']<c['stop_c']<=80: raise ValueError('Seuils invalides')
    for p in active.values():
        if not pathlib.Path(p['exe']).is_file() or not p['wallet'] or not any('{wallet}' in a for a in p['args']): raise ValueError('Profil incomplet : '+p['coin'])
    logging.basicConfig(filename=ROOT/'events.log',level=logging.INFO,format='%(asctime)s %(message)s')
    db=sqlite3.connect(ROOT/'history.sqlite'); db.execute('create table if not exists events(ts real, coin text, event text, estimate_usd_day real)'); db.commit()
    def record(event,coin='',value=None):
        db.execute('insert into events values(?,?,?,?)',(time.time(),coin,event,value)); db.commit(); logging.info('%s %s %s',event,coin,value)
    p=None; current=None; started=0; last_fetch=-1e9; last_launch=-1e9; scores={}; blocked=False; candidate=None; since=0; report=time.monotonic(); last_good=-1e9
    try:
        while True:
            now=time.monotonic()
            try:
                t,m=safe_temperatures(); blocked=thermal_block(t,m,blocked)
                gaming=idle_seconds()<c.get("idle_seconds",60)
                if gaming and p is not None: stop(p); record("user_active",current or ""); p=None; current=None
            except Exception: blocked=True; gaming=True
            if now-last_fetch>=300:
                last_fetch=now
                try: scores=rank(fetch(c['quotes_url']),profiles); last_good=now; record('quotes',value=max(scores.values(),default=0))
                except Exception: record('quotes_failed')
            if now-last_good>900: scores={}
            target=choose(scores,current,now-started)
            if target!=candidate: candidate=target; since=now
            if blocked or gaming or (ROOT/'PAUSE').exists() or not scores or current not in scores and current is not None:
                if p is not None: stop(p); record('stop',current or ''); p=None; current=None
            elif target and (p is None or p.poll() is not None or (target!=current and now-since>=900)) and now-last_launch>=60:
                stop(p); p=None; last_launch=now; prof=active[target]; exe=pathlib.Path(prof['exe']).resolve(); args=[a.replace('{wallet}',prof['wallet']) for a in prof['args']]
                try:
                    p=subprocess.Popen([str(exe),*args],cwd=exe.parent); current=target; started=now; record('start',target,scores[target])
                except OSError: record('launch_failed',target); current=None
            if now-report>=86400:
                notify(c,f'Rapport : {current or "arrêt"}; estimation brute USD/j {scores.get(current,0):.4f}. Paiements réels : consulter les pools.'); report=now
            time.sleep(2)
    finally: stop(p); db.close()
if __name__=='__main__': main()
