import ctypes, math, subprocess, sys

def idle_seconds():
    if sys.platform != 'win32': raise RuntimeError('Windows requis')
    class Input(ctypes.Structure):
        _fields_=[('cbSize',ctypes.c_uint),('dwTime',ctypes.c_uint)]
    x=Input(); x.cbSize=ctypes.sizeof(x)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(x)): raise RuntimeError('Idle indisponible')
    return ((ctypes.windll.kernel32.GetTickCount()-x.dwTime)&0xffffffff)/1000

def parse_temperatures(raw):
    rows=[]
    for line in raw.strip().splitlines():
        a,b=map(float,line.split(','))
        if not all(math.isfinite(x) and 0<=x<=120 for x in (a,b)): raise ValueError('Capteur invalide')
        rows.append((a,b))
    if not rows: raise ValueError('Aucun GPU')
    return max(a for a,b in rows),max(b for a,b in rows)

def temperatures():
    return parse_temperatures(subprocess.check_output(['nvidia-smi','--query-gpu=temperature.gpu,temperature.memory','--format=csv,noheader,nounits'],text=True,timeout=5))

def thermal_block(core,mem,blocked):
    return core >= (65 if blocked else 75) or mem >= (80 if blocked else 90)
