"""Reversible performance profiles for the already-built Fresh Victory NVIDIA engine.
Only the graphics settings file is changed; no gameplay or mod-menu changes.
"""
from __future__ import annotations
import argparse
import csv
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
    # Empty values are intentional: native play.rs removes these switches
    # from its defaults instead of passing a potentially ambiguous "0".
    vals.update(VICTORY_THIN='', VICTORY_JOIN_PARTS='', VICTORY_ASYNC_SUBMIT='',
                VICTORY_MENU_FRAMEGEN='0', VICTORY_FRAMEGEN='', VICTORY_FRAMEGEN_X='',
                VICTORY_FSR_FRAMEGEN='', VICTORY_MFG_UNLOCKER='',
                VICTORY_BVH_BUILDER='', VICTORY_MENU_FPS='30')
    # Do not alter ambient, water, descriptor, texture coherency, or shader settings.
    if profile == 'same-resolution':
        vals.setdefault('VICTORY_MENU_CONSOLE', 'series-x')
        vals.setdefault('VICTORY_MENU_RES', '1080to1440')
        vals.setdefault('VICTORY_MENU_DLSS', 'off')
    elif profile == 'series-x':
        vals.update(VICTORY_MENU_CONSOLE='series-x', VICTORY_MENU_RES='1080to1440',
                    VICTORY_MENU_DLSS='performance' if dlss else 'off')
    else:
        vals.update(VICTORY_MENU_CONSOLE='series-s', VICTORY_MENU_RES='1080to1440',
                    VICTORY_MENU_DLSS='performance' if dlss else 'off')
    if not dlss:
        vals['VICTORY_MENU_DLSS'] = 'off'
    # Avoid stale raw resolution/upscaler overrides fighting the chosen native menu profile.
    for k in ('VICTORY_NATIVE_1440P', 'VICTORY_RENDER_1080P', 'VICTORY_DLSS', 'VICTORY_DLSS_MODE', 'VICTORY_FRAME_INTERVAL_US'):
        vals.pop(k, None)
    if profile == 'vram':
        # Opt-in experiment only: more room for targets, at the cost of potentially late textures.
        vals['VICTORY_TEXTURE_ROOM_PERCENT'] = '85'
    return vals


def atomic_write(path, data):
    tmp = path.with_suffix('.fps.tmp')
    tmp.write_bytes(data)
    os.replace(tmp, path)


def backup_and_write(local, vals):
    local.mkdir(parents=True, exist_ok=True)
    folder = local / 'falken-fps-v2-backups'
    folder.mkdir(exist_ok=True)
    path = local / SETTINGS
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup = folder / (stamp + ('.txt' if path.exists() else '.absent'))
    backup.write_bytes(path.read_bytes() if path.exists() else b'')
    atomic_write(path, ('# Falken game FPS profile\n' + ''.join(f'{k}={v}\n' for k,v in vals.items())).encode('utf-8'))
    return backup


def restore(local):
    folder = local / 'falken-fps-v2-backups'
    backups = sorted([*folder.glob('*.txt'), *folder.glob('*.absent')])
    if not backups:
        raise RuntimeError('No FPS v2 settings backup exists.')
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
    ap.add_argument('--profile', choices=['fast', 'same-resolution', 'series-x', 'vram'], default='fast')
    ap.add_argument('--restore', action='store_true', help='Restore settings before the most recent FPS v2 update')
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
    vals = profile_values(existing_settings(local / SETTINGS), a.profile, dlss_available(root, local))
    print('Existing renderer:', root / ENGINE, flush=True)
    print('Backup:', backup_and_write(local, vals), flush=True)
    print('Profile:', a.profile, '| Console:', vals['VICTORY_MENU_CONSOLE'], '| DLSS:', vals['VICTORY_MENU_DLSS'], '| Thin lists: OFF | Frame generation: OFF', flush=True)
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
        print('FALKEN FPS:', e, file=sys.stderr)
        sys.exit(1)
