"""Falken hardware profile: i7-14700F / RTX 4060 8 GB / 32 GB RAM.
Applies to the existing Fresh Victory build; no recompilation or menu changes.
Use only with authorized game files.
"""
from __future__ import annotations
import argparse
import csv
import json
from datetime import datetime
import os
from pathlib import Path
import re
import subprocess
import sys

ENGINE = Path('target/release/victory.exe')
SDK = Path('target/release/D3D12/D3D12Core.dll')
SETTINGS = 'victory-settings.txt'


def valid_root(p):
    return all((p / n).is_file() for n in ('Falken.py', ENGINE, SDK))


def root_for(explicit=None):
    if explicit:
        p = Path(explicit).expanduser().resolve()
        if not valid_root(p):
            raise RuntimeError(f'Existing compiled Fresh build not found in {p}.')
        return p
    for p in (Path.cwd(), Path(__file__).resolve().parent):
        if valid_root(p):
            return p.resolve()
    home = Path.home()
    bases = [home / 'Desktop', home / 'Downloads', home / 'OneDrive/Desktop']
    found = set()
    for base in bases:
        if not base.is_dir():
            continue
        for p in [base, *base.glob('*'), *base.glob('*/*')]:
            if p.is_dir() and valid_root(p):
                found.add(p.resolve())
    if len(found) == 1:
        return found.pop()
    if not found:
        raise RuntimeError('Compiled build not found. Put this Python file beside START-FALKEN.cmd and run it there. No rebuild was started.')
    raise RuntimeError('Multiple builds found. Run the script from the game launcher folder, or use --root.\n' + '\n'.join(map(str, sorted(found))))


def existing_settings(path):
    out = {}
    if path.exists():
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            k, sep, v = line.partition('=')
            k = k.strip()
            if sep and re.fullmatch(r'VICTORY_[A-Z0-9_]+', k):
                out[k] = v.strip()
    return out


def dlss_available(root, local):
    exe_dir = (root / ENGINE).parent
    return any((d / 'sl.interposer.dll').is_file() for d in (
        local / 'nvidia-sdk/Streamline/bin/x64', exe_dir / 'nvidia-sdk/Streamline/bin/x64', exe_dir))


def profile_values(old, profile, dlss):
    vals = dict(old)
    # Values supported by the current fork's play.rs, cores.rs,
    # pipeline/make.rs, dstorage.rs, and resource.rs.
    # Empty strings remove native play defaults (not the same as "0").
    vals.update(VICTORY_THIN='', VICTORY_JOIN_PARTS='', VICTORY_ASYNC_SUBMIT='',
                VICTORY_MENU_FRAMEGEN='0', VICTORY_FRAMEGEN='', VICTORY_FRAMEGEN_X='',
                VICTORY_FSR_FRAMEGEN='', VICTORY_MFG_UNLOCKER='',
                VICTORY_BVH_BUILDER='', VICTORY_MENU_FPS='30',
                VICTORY_FAST_CORES='2', VICTORY_HELPER_PRIORITY='1',
                VICTORY_PIPELINE_WORKERS='8', VICTORY_DSTORAGE_WORKERS='12',
                VICTORY_DSTORAGE_PRIORITY='-1', VICTORY_DSTORAGE_STAGING_MB='256',
                VICTORY_DSTORAGE_IO='handles', VICTORY_TEXTURE_ROOM_PERCENT='88',
                VICTORY_CARD_REHASH_RUNS='1', VICTORY_JOIN_COPIES='1')
    # The 88% limit applies to index-selected texture admission, not to all VRAM.
    # Keep Windows/DXGI dynamic budget and the native 32 GiB RAM pressure safeguards.
    for k in ('VICTORY_VRAM_BUDGET_MB', 'VICTORY_ADAPTER', 'VICTORY_NATIVE_1440P',
              'VICTORY_RENDER_1080P', 'VICTORY_DLSS', 'VICTORY_DLSS_MODE',
              'VICTORY_FRAME_INTERVAL_US', 'VICTORY_FSR_PATH', 'VICTORY_MFG_UNLOCKER_DLL',
              'VICTORY_DISPLAY_MODE'):
        vals.pop(k, None)
    # 1080to1440 is ignored on Series S. Native S output is 1080p;
    # DLSS performance is nominally 540p; quality is nominally 720p.
    vals.update(VICTORY_MENU_CONSOLE='series-x' if profile == 'series-x' else 'series-s',
                VICTORY_MENU_RES='1080to1440',
                VICTORY_MENU_DLSS=('quality' if profile == 'quality' else 'performance') if dlss else 'off')
    return vals


def hardware_report():
    """Read only non-identifying hardware fields; no serials or device IDs."""
    ps = r"""$ErrorActionPreference='Stop'; $c=Get-CimInstance Win32_Processor | Select-Object -First 1; $r=Get-CimInstance Win32_ComputerSystem; $g=@(Get-CimInstance Win32_VideoController | ForEach-Object {$_.Name}); [pscustomobject]@{CPU=$c.Name; Cores=$c.NumberOfCores; Threads=$c.NumberOfLogicalProcessors; RAMGiB=[math]::Round($r.TotalPhysicalMemory/1GB,1); GPU=$g} | ConvertTo-Json -Compress"""
    try:
        res = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', ps],
                             capture_output=True, text=True, errors='replace', timeout=30, check=True)
        hw = json.loads(res.stdout)
        print('Detected:', json.dumps(hw, ensure_ascii=True), flush=True)
        gpu = hw.get('GPU', [])
        if isinstance(gpu, str):
            gpu = [gpu]
        if ('i7-14700F' not in hw.get('CPU', '') or hw.get('Threads') != 28
                or not 30 <= hw.get('RAMGiB', 0) <= 33
                or not any('RTX 4060' in g and '4060 Ti' not in g for g in gpu)):
            print('WARNING: Detected hardware differs from the requested profile.', flush=True)
        # Win32_VideoController.AdapterRAM is unreliable above 4 GB; use NVIDIA's own tool.
        try:
            smi = subprocess.run(['nvidia-smi', '--query-gpu=name,memory.total', '--format=csv,noheader,nounits'],
                                 capture_output=True, text=True, errors='replace', timeout=10, check=True)
            print('NVIDIA GPU / dedicated VRAM (MiB):', smi.stdout.strip(), flush=True)
        except (OSError, subprocess.SubprocessError):
            print('Dedicated VRAM not verified (nvidia-smi unavailable).', flush=True)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        print('Windows hardware query unavailable; using requested specifications.', flush=True)


def atomic_write(path, data):
    tmp = path.with_suffix('.fps.tmp')
    tmp.write_bytes(data)
    os.replace(tmp, path)


def backup_and_write(local, vals):
    local.mkdir(parents=True, exist_ok=True)
    folder = local / 'falken-hardware-backups'
    folder.mkdir(exist_ok=True)
    path = local / SETTINGS
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup = folder / (stamp + ('.txt' if path.exists() else '.absent'))
    backup.write_bytes(path.read_bytes() if path.exists() else b'')
    atomic_write(path, ('# Falken i7-14700F / RTX 4060 hardware profile\n' + ''.join(f'{k}={v}\n' for k,v in vals.items())).encode('utf-8'))
    return backup


def restore(local):
    folder = local / 'falken-hardware-backups'
    backups = sorted([*folder.glob('*.txt'), *folder.glob('*.absent')])
    if not backups:
        raise RuntimeError('No hardware profile settings backup exists.')
    last = backups[-1]
    path = local / SETTINGS
    if path.exists():
        (folder / (datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.before-restore')).write_bytes(path.read_bytes())
    if last.suffix == '.absent':
        path.unlink(missing_ok=True)
    else:
        atomic_write(path, last.read_bytes())
    return last


def ensure_closed():
    result = subprocess.run(['tasklist.exe', '/FO', 'CSV', '/NH'], capture_output=True, text=True, errors='replace', check=True)
    for row in csv.reader(result.stdout.splitlines()):
        if row and row[0].casefold() in ('victory.exe', 'victory-3d-rtx-pareto-residency.exe', 'game_scarlett_master.exe'):
            raise RuntimeError('Close the game and its Victory launcher before changing graphics settings. No process was terminated.')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--root', help='Existing compiled Fresh build folder')
    ap.add_argument('--game', help='Authorized game directory or executable (optional)')
    ap.add_argument('--profile', choices=['fast', 'quality', 'series-x'], default='fast')
    ap.add_argument('--restore', action='store_true', help='Restore settings before the most recent hardware profile update')
    ap.add_argument('--settings-only', action='store_true', help='Save settings without launching')
    a = ap.parse_args()
    if sys.platform != 'win32':
        ap.error('Run on Windows.')
    ensure_closed()
    local = Path(os.environ['LOCALAPPDATA']) / 'Falken-Victory-Fresh'
    if a.restore:
        print('Restored:', restore(local)); return 0
    root = root_for(a.root)
    # Confirm the launcher is from the expected Fresh package and uses this same settings home.
    source = (root / 'Falken.py').read_text(encoding='utf-8')
    if 'Falken-Victory-Fresh' not in source or '1080to1440' not in source:
        raise RuntimeError('Unrecognized launcher; no settings changed.')
    hardware_report()
    vals = profile_values(existing_settings(local / SETTINGS), a.profile, dlss_available(root, local))
    print('Existing renderer:', root / ENGINE, flush=True)
    print('Backup:', backup_and_write(local, vals), flush=True)
    print('Profile:', a.profile, '| Console:', vals['VICTORY_MENU_CONSOLE'], '| DLSS:', vals['VICTORY_MENU_DLSS'], '| Thin lists: OFF | Frame generation: OFF', flush=True)
    print('CPU: 8 pipeline workers / 12 storage workers / hybrid-core helper scheduling.', flush=True)
    print('VRAM: dynamic Windows budget; 88% index-selected texture admission threshold.', flush=True)
    print('DLSS availability is checked again by the engine at startup.', flush=True)
    print('F1 and F4 menu code, game files, shader cache and saves unchanged.', flush=True)
    if a.settings_only:
        return 0
    cmd = [sys.executable, str(root / 'Falken.py'), '--dlss', vals['VICTORY_MENU_DLSS']]
    if vals['VICTORY_MENU_CONSOLE'] == 'series-s':
        cmd.append('--series-s')
    if a.game:
        cmd += ['--game', a.game]
    return subprocess.call(cmd, cwd=root)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError, KeyError) as e:
        print('FALKEN HARDWARE:', e, file=sys.stderr)
        sys.exit(1)
