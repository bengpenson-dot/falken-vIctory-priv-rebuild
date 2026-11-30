"""Falken60 texture streaming update. Windows x64; no compilation or asset changes."""
from __future__ import annotations
import argparse, hashlib, importlib.util, json, os, re, statistics, sys, tempfile
from pathlib import Path
from datetime import datetime

ENGINE = Path('target/release/victory.exe')
# Verified against the previously supplied Victory NVIDIA source. Keep all
# lifetime fences and the dynamic staging/residency safeguards active.
COMMON = {
    'VICTORY_HEAP_TEXTURES':'1', 'VICTORY_HEAP_RECHECK':'1',
    'VICTORY_TEXTURE_CATCHUP':'1', 'VICTORY_TEXTURE_STAGE_MS':'16',
    'VICTORY_TEXTURE_NO_WAIT':'1', 'VICTORY_TEXTURE_FILL':'1',
    'VICTORY_EXACT_NO_WAIT':'1', 'VICTORY_SHOW_NEW_LATER':'1',
    'VICTORY_TABLED_REREAD':'1', 'VICTORY_QUEUE_MARKS':'1',
    'VICTORY_QUEUE_BATCH':'1', 'VICTORY_PRELUDE_UPLOADS':'1',
    'VICTORY_LIGHT_REFRESH':'1', 'VICTORY_CARD_AWAKE':'0',
    'VICTORY_TEXTURE_ROOM_PERCENT':'80',
}
PROFILES = {
    'balanced': {'VICTORY_TEXSPK_PASS_MS':'12', 'VICTORY_PAGE_WRITES':'guards'},
    'fps': {'VICTORY_TEXSPK_PASS_MS':'8', 'VICTORY_PAGE_WRITES':'guards'},
    'stale': {'VICTORY_TEXSPK_PASS_MS':'12', 'VICTORY_PAGE_WRITES':'1'},
}
# An explicit staging MB override bypasses prefetch_limit in draw.rs.
# Removing it allows the existing memory pressure logic to apply.
REMOVE = {'VICTORY_TEXTURE_STAGE_MB', 'VICTORY_TEXTURE_BUDGET_MB'}
BASE = 'victory-settings.before-texturesync-v5.bak'
ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
QUEUE = re.compile(r'textures picked by index, the queue: (\d+) slots, (\d+) of them due \(the oldest (?:not uploaded yet )?written (\d+) frames ago\), (\d+) waiting for their memory, (\d+) uploaded in part')
FRAME = re.compile(r'([\d.]+) fps, ([\d.]+) ms/frame .*?([\d.]+) on the\s+GPU;\s*([\d.]+) copying back.*?([\d.]+) draws/frame,\s*dropped ([\d.]+) without a host pipeline \((\d+) being made\).*?\(([\d.]+) of all these left out on purpose')

def settings(raw: bytes, profile: str) -> bytes:
    updates = COMMON | PROFILES[profile]
    lines = raw.decode('utf-8-sig').splitlines()
    keep = [l for l in lines if l.partition('=')[0].strip() not in updates.keys() | REMOVE and not l.startswith('# Falken TextureSync V5:')]
    return ('\n'.join(keep + ['# Falken TextureSync V5: '+profile] + [f'{k}={v}' for k,v in updates.items()])+'\n').encode('utf-8')

def atomic(path: Path, raw: bytes):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name); f.write(raw); f.flush(); os.fsync(f.fileno())
    try: os.replace(temp,path)
    finally: temp.unlink(missing_ok=True)

def snapshot(cfg: Path, label: str):
    old = cfg.read_bytes()
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    atomic(cfg.with_name(f'victory-settings.v5-{label}-{stamp}.bak'),old)
    return old

def apply(cfg: Path, profile: str):
    old = cfg.read_bytes(); new = settings(old,profile)
    if new == old: return
    backup = cfg.with_name(BASE)
    if not backup.exists(): atomic(backup,old)
    snapshot(cfg,'before-change'); atomic(cfg,new)
    print('Original settings backup:',backup,flush=True)

def restore(cfg: Path):
    backup = cfg.with_name(BASE)
    if not backup.is_file(): raise FileNotFoundError(backup)
    snapshot(cfg,'before-restore'); atomic(cfg,backup.read_bytes())
    print('Restored pre-V5 settings. Executable, saves and cache untouched.')

def check_stage(stage: Path):
    exe = stage/ENGINE; marker = stage/'.falken60-built.json'
    for f in (exe,marker,stage/'Falken.py',exe.parent/'D3D12/D3D12Core.dll'):
        if not f.is_file(): raise FileNotFoundError(f)
    if json.loads(marker.read_text(encoding='utf-8')).get('exe_sha256') != hashlib.sha256(exe.read_bytes()).hexdigest():
        raise RuntimeError('Candidate executable differs from its build marker. No changes made.')
    # Verify all selected options exist in the local renderer source. Fail closed
    # if a later fork removed or renamed any. This checks source compatibility,
    # not the behaviour of the compiled executable on the user's GPU.
    src = stage/'crates/victory-gpu/src'
    files = ['draw.rs','texture.rs','descriptor/host.rs','resource.rs','watch.rs','host/awake.rs','host.rs']
    corpus = '\n'.join((src/f).read_text(encoding='utf-8') for f in files)
    missing = sorted(set(COMMON | PROFILES['stale']) - {k for k in COMMON | PROFILES['stale'] if k in corpus})
    if missing: raise RuntimeError('Unsupported settings in local source: '+', '.join(missing))

def report(local: Path, explicit: Path|None):
    logs = sorted((local/'logs').glob('*.log'),key=lambda p:p.stat().st_mtime)
    if explicit is None and not logs: raise RuntimeError('No gameplay logs found.')
    path = explicit or logs[-1]; print('Log:',path)
    frames=[]; queues=[]; recent={}
    with path.open(encoding='utf-8',errors='replace') as f:
        for line in f:
            line=ANSI.sub('',line).replace('←[','\x1b['); line=ANSI.sub('',line)
            if m:=FRAME.search(line): frames.append(tuple(map(float,m.groups())))
            if m:=QUEUE.search(line): queues.append(tuple(map(int,m.groups())))
            for term in ("the texture queue's room:", 'texture refreshes per frame, all threads:', 'texture refreshes that did not wait', 'writes behind the guards, since the start:', 'the pass over textures picked by index, its parts'):
                if term in line: recent[term]=line.strip()
    if frames:
        print('Last',len(frames[-12:]),'frame samples (median):')
        for k,v in zip(('Native FPS','Frame ms','GPU ms','Copy-back ms','Draws','Dropped','Pending pipelines','Intentional skips'),zip(*frames[-12:])): print(f'  {k}: {statistics.median(v):.1f}')
    if queues:
        print('First / latest texture queue sample:')
        for k,a,b in zip(('Queued slots','Due','Oldest frames','Waiting for guest memory','Partially uploaded'),queues[0],queues[-1]): print(f'  {k}: {a} -> {b}')
    else: print('Texture queue statistics not present in this log.')
    for line in recent.values(): print(line)
    print('Compare same location/camera/weather. Missing pages cannot be loaded until the title streams them.')

def self_test():
    raw=b'VICTORY_MENU_FRAMEGEN=2\r\nVICTORY_MENU_DLSS=performance\r\nVICTORY_ASYNC_SUBMIT=1\r\nVICTORY_TEXTURE_STAGE_MB=512\r\nVICTORY_TEXTURE_CATCHUP=0\r\n# custom\r\n'
    for p in PROFILES:
        new=settings(raw,p)
        assert b'VICTORY_MENU_FRAMEGEN=2' in new and b'VICTORY_ASYNC_SUBMIT=1' in new and b'# custom' in new
        assert b'VICTORY_TEXTURE_STAGE_MB' not in new
        assert new.count(b'VICTORY_TEXTURE_CATCHUP=') == 1 and b'VICTORY_TEXTURE_CATCHUP=1' in new
        assert settings(new,p)==new
    with tempfile.TemporaryDirectory() as d:
        cfg=Path(d)/'victory-settings.txt'; cfg.write_bytes(raw)
        apply(cfg,'balanced'); apply(cfg,'stale'); restore(cfg); assert cfg.read_bytes()==raw
    assert QUEUE.search('textures picked by index, the queue: 19839 slots, 571 of them due (the oldest not uploaded yet written 438 frames ago), 3990 waiting for their memory, 607 uploaded in part').groups()==('19839','571','438','3990','607')
    print('PASS: all 3 profiles, idempotence, unrelated settings, backup/restore, queue parsing.')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path.home()/'Desktop'/'fuck')
    p.add_argument('--game',type=Path,help='Authorized game installation, optional')
    p.add_argument('--profile',choices=PROFILES,default='balanced')
    p.add_argument('--log',type=Path)
    mode=p.add_mutually_exclusive_group()
    for flag in ('restore','report','settings-only','self-test'): mode.add_argument('--'+flag,action='store_true')
    a=p.parse_args()
    if a.self_test: self_test(); return 0
    if sys.platform!='win32': raise RuntimeError('Windows x64 required to launch.')
    local=Path(os.environ['LOCALAPPDATA'])/'Falken-Victory-Fresh'; cfg=local/'victory-settings.txt'
    if a.report: report(local,a.log); return 0
    root=a.root.resolve(); stage=root.with_name(root.name+'-Falken60')
    spec=importlib.util.spec_from_file_location('tuning',root/'Falken-Renderer-Tuning.py')
    tuning=importlib.util.module_from_spec(spec); spec.loader.exec_module(tuning)
    tuning.ensure_closed()
    if a.restore: restore(cfg); return 0
    check_stage(stage); apply(cfg,a.profile)
    print('TextureSync V5:',a.profile,'|',stage/ENGINE,flush=True)
    if a.profile=='stale': print('Experimental page-write refresh can increase queue work and cause stutter. Revert or choose balanced if needed.',flush=True)
    if a.settings_only: return 0
    cmd=[sys.executable,stage/'Falken.py']
    if a.game: cmd += ['--game',str(a.game.resolve())]
    return tuning.run_job(cmd,stage)

if __name__=='__main__':
    try: sys.exit(main())
    except Exception as e: print('FALKEN TEXTURESYNC:',e,file=sys.stderr); sys.exit(1)
