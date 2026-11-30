"""Reversible tuning for the existing Victory NVIDIA Fresh build (Windows x64)."""
from __future__ import annotations
import argparse, csv, ctypes, hashlib, os, re, statistics, subprocess, sys, time
from datetime import datetime
from pathlib import Path

ENGINE = Path('target/release/victory.exe')
CONFIG = 'victory-settings.txt'


def root_for(explicit=None):
    def valid(p):
        return (p/'Falken.py').is_file() and (p/ENGINE).is_file() and (p/ENGINE.parent/'D3D12/D3D12Core.dll').is_file()
    if explicit:
        choices = [Path(explicit)]
    else:
        choices = [Path.cwd(), Path(__file__).resolve().parent]
        for p in choices:
            if valid(p): return p.resolve()
        choices = []
        for base in (Path.home()/'Desktop', Path.home()/'Downloads', Path.home()/'OneDrive/Desktop'):
            if base.is_dir(): choices += list(base.glob('*')) + list(base.glob('*/*'))
    found = sorted({p.resolve() for p in choices if valid(p)})
    if len(found) != 1:
        raise RuntimeError('Run from the current compiled build folder (beside START-FALKEN.cmd), or use --root. Found: '+str(found))
    return found[0]


def settings(raw, profile):
    # Empty values remove play.rs defaults; explicit 0 is necessary for switches defaulting on.
    updates = dict(VICTORY_CARD_AWAKE='0', VICTORY_JOIN_PARTS='8', VICTORY_JOIN_LISTS='48',
                   VICTORY_CARD_REHASH_RUNS='1', VICTORY_JOIN_COPIES='1', VICTORY_RELAY='2',
                   VICTORY_RELAY_COPY='1', VICTORY_WIDE_BACK='1', VICTORY_CARD_BUFFERS_MIN_KB='64',
                   VICTORY_CARD_ROOM_FOR_BUFFERS='1', VICTORY_TEXTURE_POOL='1', VICTORY_POOL_SMALL='0',
                   VICTORY_TEXTURE_ROOM_PERCENT='78', VICTORY_PIPELINE_BOOK='1',
                   VICTORY_PIPELINE_WAIT_SHARED='1', VICTORY_INDIRECT_REST='0',
                   VICTORY_PORT_CONSTANTS='1' if profile=='fast' else '0')
    # Do not overwrite the working console, DLSS, frame generation, water, ray tracing,
    # async submission, worker counts or other F1 choices. No global budget override.
    kept = [line for line in raw.splitlines() if line.partition('=')[0].strip() not in updates]
    return '\n'.join(kept+['# Falken renderer tuning: '+profile]+[f'{k}={v}' for k,v in updates.items()])+'\n'


def atomic(path, data):
    tmp = path.with_name(path.name+'.falken-tmp')
    tmp.write_bytes(data); os.replace(tmp,path)


def apply(local, profile):
    path=local/CONFIG
    if not path.is_file(): raise RuntimeError('Existing settings missing: '+str(path))
    old=path.read_bytes(); folder=local/'falken-renderer-backups'; folder.mkdir(exist_ok=True)
    backup=folder/(datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.txt')
    backup.write_bytes(old)
    atomic(path,settings(old.decode('utf-8-sig'),profile).encode('utf-8'))
    return backup


def restore(local):
    folder=local/'falken-renderer-backups'; files=sorted(folder.glob('*.txt'))
    if not files: raise RuntimeError('No renderer backup found.')
    path=local/CONFIG
    if path.exists():
        (folder/(datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.before-restore')).write_bytes(path.read_bytes())
    atomic(path,files[-1].read_bytes()); return files[-1]


def ensure_closed():
    result=subprocess.run(['tasklist.exe','/FO','CSV','/NH'],capture_output=True,text=True,errors='replace',check=True)
    for row in csv.reader(result.stdout.splitlines()):
        if row and (row[0].casefold().startswith('victory') and row[0].casefold().endswith('.exe') or row[0].casefold() in ('game_scarlett_master.exe','kelvaroq-engine.exe')):
            raise RuntimeError('Close the existing game and renderer first: '+row[0]+'. No process was stopped.')


def run_job(args,cwd,env=None):
    """Windows job: only this new process tree. Assign before starting to avoid a child escape race.
    Keep job alive across the native menu's PowerShell relaunch. Ctrl+C ends only this tree.
    """
    from ctypes import wintypes as w
    K=ctypes.WinDLL('kernel32',use_last_error=True)
    SIZE=ctypes.c_size_t; U64=ctypes.c_uint64; I64=ctypes.c_int64
    class Basic(ctypes.Structure):
        _fields_=[('PerProcessUserTimeLimit',I64),('PerJobUserTimeLimit',I64),('LimitFlags',w.DWORD),('MinimumWorkingSetSize',SIZE),('MaximumWorkingSetSize',SIZE),('ActiveProcessLimit',w.DWORD),('Affinity',SIZE),('PriorityClass',w.DWORD),('SchedulingClass',w.DWORD)]
    class IO(ctypes.Structure):
        _fields_=[(n,U64) for n in ('ReadOperationCount','WriteOperationCount','OtherOperationCount','ReadTransferCount','WriteTransferCount','OtherTransferCount')]
    class Extended(ctypes.Structure):
        _fields_=[('BasicLimitInformation',Basic),('IoInfo',IO),('ProcessMemoryLimit',SIZE),('JobMemoryLimit',SIZE),('PeakProcessMemoryUsed',SIZE),('PeakJobMemoryUsed',SIZE)]
    class Accounting(ctypes.Structure):
        _fields_=[(n,I64) for n in ('TotalUserTime','TotalKernelTime','ThisPeriodTotalUserTime','ThisPeriodTotalKernelTime')]+[(n,w.DWORD) for n in ('TotalPageFaultCount','TotalProcesses','ActiveProcesses','TotalTerminatedProcesses')]
    class Startup(ctypes.Structure):
        _fields_=[('cb',w.DWORD),('lpReserved',w.LPWSTR),('lpDesktop',w.LPWSTR),('lpTitle',w.LPWSTR)]+[(n,w.DWORD) for n in ('dwX','dwY','dwXSize','dwYSize','dwXCountChars','dwYCountChars','dwFillAttribute','dwFlags')]+[('wShowWindow',w.WORD),('cbReserved2',w.WORD),('lpReserved2',ctypes.c_void_p),('hStdInput',w.HANDLE),('hStdOutput',w.HANDLE),('hStdError',w.HANDLE)]
    class Process(ctypes.Structure):
        _fields_=[('hProcess',w.HANDLE),('hThread',w.HANDLE),('dwProcessId',w.DWORD),('dwThreadId',w.DWORD)]
    def api(name, restype, *argtypes):
        f=getattr(K,name); f.restype=restype; f.argtypes=argtypes; return f
    P=ctypes.c_void_p; D=w.DWORD; H=w.HANDLE; B=w.BOOL
    createjob=api('CreateJobObjectW',H,P,w.LPCWSTR)
    setjob=api('SetInformationJobObject',B,H,ctypes.c_int,P,D)
    query=api('QueryInformationJobObject',B,H,ctypes.c_int,P,D,P)
    create=api('CreateProcessW',B,w.LPCWSTR,w.LPWSTR,P,P,B,D,P,w.LPCWSTR,ctypes.POINTER(Startup),ctypes.POINTER(Process))
    assign=api('AssignProcessToJobObject',B,H,H)
    resume=api('ResumeThread',D,H)
    close=api('CloseHandle',B,H)
    kill=api('TerminateProcess',B,H,w.UINT)
    exitcode=api('GetExitCodeProcess',B,H,ctypes.POINTER(D))
    def check(ok):
        if not ok: raise ctypes.WinError(ctypes.get_last_error())
    job=createjob(None,None); check(job)
    pi=Process(); started=False; assigned=False
    try:
        limits=Extended(); limits.BasicLimitInformation.LimitFlags=0x2000 # KILL_ON_JOB_CLOSE
        check(setjob(job,9,ctypes.byref(limits),ctypes.sizeof(limits)))
        si=Startup(); si.cb=ctypes.sizeof(si)
        argv=list(map(str,args)); cmd=ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
        block=None if env is None else ctypes.create_unicode_buffer('\0'.join(f'{k}={v}' for k,v in sorted(env.items(),key=lambda kv:kv[0].upper()))+'\0\0')
        # CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT. No breakaway and no inherited job handle.
        check(create(argv[0],cmd,None,None,False,0x4|0x400,ctypes.cast(block,P) if block is not None else None,str(cwd),ctypes.byref(si),ctypes.byref(pi)))
        started=True; check(assign(job,pi.hProcess)); assigned=True
        check(resume(pi.hThread)!=0xffffffff); close(pi.hThread); pi.hThread=None
        print('Supervised game tree started. Keep this console open. Ctrl+C is emergency stop only (save first).',flush=True)
        while True:
            info=Accounting(); check(query(job,1,ctypes.byref(info),ctypes.sizeof(info),None))
            if info.ActiveProcesses==0: break
            time.sleep(0.5)
        result=D(); check(exitcode(pi.hProcess,ctypes.byref(result)))
        print('Game process tree exited; GPU resources owned by it are released by Windows.',flush=True)
        return result.value
    except KeyboardInterrupt:
        print('Emergency stop: closing only the supervised process tree.',flush=True); return 130
    finally:
        if started and not assigned: kill(pi.hProcess,1)
        if pi.hThread: close(pi.hThread)
        if pi.hProcess: close(pi.hProcess)
        close(job)


def warm(root,local):
    engine=root/ENGINE
    digest=hashlib.sha256(engine.read_bytes()).hexdigest()[:16]
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(('VICTORY_','FALKEN_'))}
    env.update(VICTORY_HOME=str(local),VICTORY_CACHE_DIR=str(local/'cache'/digest),VICTORY_DATA_DIR=str(local/'data'),VICTORY_ADAPTER='RTX 4060')
    # Only existing known, used pipelines; cap concurrent compiler processes for 32GB RAM.
    return run_job([engine,'warm','--used','--jobs','4'],engine.parent,env)


def report(local):
    logs=sorted((local/'logs').glob('*.log'),key=lambda p:p.stat().st_mtime)
    if not logs: raise RuntimeError('No .log files found in '+str(local/'logs'))
    p=logs[-1]; print('Log:',p)
    pattern=re.compile(r'([\d.]+) fps, ([\d.]+) ms/frame .*?([\d.]+) on the\s+GPU;\s*([\d.]+) copying back.*?([\d.]+) draws/frame,\s*dropped ([\d.]+) without a host pipeline \((\d+) being made\).*?\(([\d.]+) of all these left out on purpose')
    rows=[]; reasons=[]
    for line in p.open(encoding='utf-8',errors='replace'):
        line=re.sub(r'\x1b\[[0-9;]*m','',line)
        m=pattern.search(line)
        if m: rows.append(tuple(map(float,m.groups())))
        if re.search(r'dropped [\d.]+/frame without a host pipeline:',line): reasons.append(line.strip())
    if rows:
        rows=rows[-12:]; names=('FPS','Frame ms','GPU queue ms','Copy back ms','Draws','Dropped','Pending pipelines','Intentional skips')
        print('Medians over last',len(rows),'logged samples:')
        for name,values in zip(names,zip(*rows)): print(f'{name}: {statistics.median(values):.1f}')
        print('These may cover different scenes; compare the same location and camera.')
    else: print('No complete matching frame summary found. Use F3 in gameplay.')
    for line in reasons[-15:]: print(line)
    if not reasons: print('Per-shader drop reasons unavailable in this log; release builds may not include diagnostics.')



# The supplied fork already handles SC_CLOSE, but not a direct top-level WM_CLOSE.
# Its existing suspend deadline also calls end() under the finish mutex, so a
# stalled cache save can prevent termination. The optional patch handles both.
CLOSE_OLD = """    if message == wm::WM_SYSCOMMAND && wparam & 0xFFF0 == wm::SC_CLOSE as usize {
        end_title("window closed", Box::new(|| {}));
        return 0;
    }"""
CLOSE_NEW = """    if (message == wm::WM_SYSCOMMAND && wparam & 0xFFF0 == wm::SC_CLOSE as usize)
        || (message == wm::WM_CLOSE && unsafe { wm::GetParent(hwnd).is_null() })
    {
        // Falken: one independent last-resort deadline for an explicit user close.
        // Never take the suspend/cache-save locks on this thread. Give normal
        // suspension and pipeline persistence 20 seconds before hard exit.
        static CLOSE_WATCHDOG: AtomicBool = AtomicBool::new(false);
        if !CLOSE_WATCHDOG.swap(true, Ordering::SeqCst) {
            std::thread::spawn(|| {
                std::thread::sleep(Duration::from_secs(20));
                // SAFETY: explicit close was requested; normal shutdown hung.
                unsafe { TerminateProcess(GetCurrentProcess(), 0) };
            });
        }
        end_title("window closed", Box::new(|| {}));
        return 0;
    }"""


def patch_close_text(src):
    if CLOSE_NEW in src: return src
    if src.count(CLOSE_OLD)!=1: raise RuntimeError('Unrecognized lifecycle source; no patch applied.')
    return src.replace(CLOSE_OLD,CLOSE_NEW,1)


def patch_shutdown(root,local):
    path=root/'crates/victory-hle/src/modules/lifecycle.rs'
    raw=path.read_bytes(); src=raw.decode('utf-8'); patched=patch_close_text(src.replace('\r\n','\n'))
    if patched==src.replace('\r\n','\n'):
        print('Shutdown source patch already installed.'); return
    folder=local/'falken-shutdown-source-backups'; folder.mkdir(exist_ok=True)
    stamp=datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    (folder/(stamp+'-lifecycle.rs')).write_bytes(raw)
    # Backup the current executable before the user runs the normal build.
    import shutil
    shutil.copy2(root/ENGINE,folder/(stamp+'-victory.exe'))
    atomic(path,patched.encode('utf-8'))
    print('Shutdown source patch installed. Backups:',folder)
    print('Not compiled. To activate: run BUILD-FALKEN.cmd in this folder. The new binary gets a new cache namespace.')
    print('Save in-game before closing: the 20-second emergency watchdog can interrupt a stalled save/cache flush.')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root'); p.add_argument('--game'); p.add_argument('--profile',choices=['fast','safe'],default='fast')
    a=p.add_mutually_exclusive_group(); a.add_argument('--restore',action='store_true'); a.add_argument('--warm',action='store_true'); a.add_argument('--report',action='store_true'); a.add_argument('--launch-only',action='store_true'); a.add_argument('--settings-only',action='store_true'); a.add_argument('--patch-shutdown',action='store_true')
    args=p.parse_args()
    if sys.platform!='win32': raise RuntimeError('Run on Windows x64.')
    local=Path(os.environ['LOCALAPPDATA'])/'Falken-Victory-Fresh'
    if args.report: report(local); return 0
    ensure_closed()
    if args.restore: print('Restored:',restore(local)); return 0
    root=root_for(args.root)
    source=(root/'Falken.py').read_text(encoding='utf-8')
    if 'Falken-Victory-Fresh' not in source or 'hashlib.sha256(ENGINE.read_bytes())' not in source:
        raise RuntimeError('Unrecognized launcher; no changes made.')
    if args.patch_shutdown: patch_shutdown(root,local); return 0
    if args.warm: return warm(root,local)
    if not args.launch_only:
        print('Backup:',apply(local,args.profile),flush=True)
        print('Profile:',args.profile,'| in-place constants:',args.profile=='fast','| GPU keep-awake: OFF',flush=True)
    if args.settings_only: return 0
    cmd=[sys.executable,root/'Falken.py']
    if args.game: cmd+=['--game',args.game]
    return run_job(cmd,root)

if __name__=='__main__':
    try: sys.exit(main())
    except (OSError,RuntimeError,ValueError,subprocess.SubprocessError) as e:
        print('FALKEN:',e,file=sys.stderr); sys.exit(1)
