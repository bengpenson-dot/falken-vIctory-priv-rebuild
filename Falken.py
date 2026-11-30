"""Fresh standalone Windows build and launcher for this VIctory-NVIDIA source tree."""
from __future__ import annotations
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
EXE_NAME = 'game_scarlett_master.exe'
SDK_NAMES = ('D3D12Core.dll', 'D3D12StateObjectCompiler.dll')
ENGINE = ROOT / 'target' / 'release' / 'victory.exe'
TARGET_HASHES = '49460c1d1b5fafa0,ac8367cf999810a6,89ed0b981f99573c,63296097bcbf71e6'


def clean_environment(base=None):
    base = os.environ if base is None else base
    return {k: v for k, v in base.items()
            if not k.upper().startswith(('VICTORY_', 'FALKEN_'))
            and k.upper() not in ('RUST_LOG', 'RUSTFLAGS', 'CARGO_ENCODED_RUSTFLAGS', 'CARGO_BUILD_TARGET', 'CARGO_TARGET_DIR')}


def asset_dir(path):
    path = Path(path).expanduser().resolve()
    if path.is_file():
        if path.name.lower() != EXE_NAME.lower():
            raise ValueError('Select ' + EXE_NAME)
        path = path.parent
    if not (path / EXE_NAME).is_file() or not (path / 'shaders.rpf').is_file():
        raise ValueError(f'Incomplete installation: {path}. The executable and shaders.rpf must both exist.')
    if path == ROOT or ROOT in path.parents:
        raise ValueError('Your game must be outside the source repository.')
    return path


def choose_game(explicit=None):
    if explicit:
        return asset_dir(explicit)
    downloads = Path.home() / 'Downloads'
    candidates = []
    if downloads.is_dir():
        for directory in [downloads, *[p for p in downloads.iterdir() if p.is_dir()]]:
            try:
                found = asset_dir(directory)
                if found not in candidates:
                    candidates.append(found)
            except (OSError, ValueError):
                pass
    if len(candidates) == 1:
        print('Detected complete installation:', candidates[0], flush=True)
        return candidates[0]
    import tkinter as tk
    from tkinter import filedialog
    window = tk.Tk()
    window.withdraw()
    try:
        chosen = filedialog.askdirectory(title='Select the folder of your legally obtained game files', initialdir=str(downloads))
    finally:
        window.destroy()
    if not chosen:
        raise ValueError('No game directory selected.')
    return asset_dir(chosen)


def run_logged(args, env, logfile, cwd=ROOT):
    logfile.parent.mkdir(parents=True, exist_ok=True)
    print('Log:', logfile, flush=True)
    with logfile.open('w', encoding='utf-8') as f:
        with subprocess.Popen([str(a) for a in args], cwd=str(cwd), env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding='utf-8', errors='replace', bufsize=1) as process:
            for line in process.stdout:
                print(line, end='', flush=True)
                f.write(line)
                f.flush()
            status = process.wait()
    if status:
        raise RuntimeError(f'Exit {status:#x}. See {logfile}')


def sdk_candidates(explicit):
    if explicit:
        return [Path(explicit).expanduser().resolve()]
    desktop = Path.home() / 'Desktop'
    return [desktop / 'Falken-NVIDIA-Clean' / 'kelvaroq-main' / 'D3D12',
            desktop / 'Falken-NVIDIA-Clean' / 'kelvaroq-main' / 'target' / 'release' / 'native' / 'D3D12',
            desktop / 'Falken-AgilitySDK' / 'Extracted' / 'build' / 'native' / 'bin' / 'x64']


def prepare_sdk(args, env, logs):
    dest = ENGINE.parent / 'D3D12'
    if args.sdk_dir or not (dest / SDK_NAMES[0]).is_file():
        for candidate in sdk_candidates(args.sdk_dir):
            if (candidate / SDK_NAMES[0]).is_file():
                dest.mkdir(parents=True, exist_ok=True)
                for name in SDK_NAMES:
                    source = candidate / name
                    if source.is_file() and source.resolve() != (dest / name).resolve():
                        shutil.copy2(source, dest / name)
                print('Reused installed DirectX SDK from:', candidate, flush=True)
                break
        else:
            if args.sdk_dir:
                raise FileNotFoundError(f'D3D12Core.dll not found in {args.sdk_dir}')
            # The supplied fork fetches a pinned, signed official Microsoft runtime.
            run_logged([ENGINE, 'get-d3d12'], env, logs / 'sdk-download.log', ENGINE.parent)
    if not (dest / SDK_NAMES[0]).is_file():
        raise FileNotFoundError(f'DirectX SDK missing: {dest}')
    probe_log = logs / 'agility-probe.log'
    run_logged([ENGINE], env | {'FALKEN_AGILITY_CHECK': '1'}, probe_log, ENGINE.parent)
    report = probe_log.read_text(encoding='utf-8')
    for flag in ('0x401', '0xc00', '0xc01'):
        if f'PASS root-signature flags {flag}' not in report:
            raise RuntimeError(f'Root signature {flag} not verified; see {probe_log}')
    if str(dest / SDK_NAMES[0]).casefold() not in report.casefold():
        raise RuntimeError(f'The probe did not report loading the staged SDK. See {probe_log}')


def build(args, env, logs):
    cargo = shutil.which('cargo', path=env.get('PATH'))
    if not cargo:
        raise RuntimeError('Cargo was not found. Install Rust and Visual Studio C++ Build Tools (MSVC).')
    env = env | {'CARGO_TARGET_DIR': str(ROOT / 'target')}
    run_logged([cargo, 'test', '--release', '--locked', '-p', 'victory-shader', '--lib', 'falken_front_face_tests'], env, logs / 'regression-tests.log')
    tests = (logs / 'regression-tests.log').read_text(encoding='utf-8')
    if '3 passed' not in tests:
        raise RuntimeError('Expected three FrontFace tests to pass. See regression-tests.log.')
    run_logged([cargo, 'build', '--release', '--locked', '-p', 'victory'], env, logs / 'build.log')
    if not ENGINE.is_file():
        raise FileNotFoundError(ENGINE)
    prepare_sdk(args, env, logs)
    print('Build and DirectX probe passed:', ENGINE, flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    action = p.add_mutually_exclusive_group()
    action.add_argument('--build-only', action='store_true', help='Compile, run regression tests and verify D3D12, without launching')
    action.add_argument('--validate', action='store_true', help='Run only the four known regression shader checks')
    p.add_argument('--game', type=Path, help='Authorized game folder or executable')
    p.add_argument('--sdk-dir', type=Path, help='Existing official Microsoft Agility SDK x64 folder')
    p.add_argument('--series-s', action='store_true', help='Use the source fork’s lower-resolution profile')
    p.add_argument('--dlss', choices=['off', 'quality', 'balanced', 'performance'], default='off')
    args = p.parse_args()
    if sys.platform != 'win32':
        p.error('Native build and GPU testing require Windows x64 with MSVC.')
    env = clean_environment()
    env['PATH'] = str(Path.home() / '.cargo' / 'bin') + os.pathsep + env.get('PATH', '')
    local = Path(os.environ['LOCALAPPDATA']) / 'Falken-Victory-Fresh'
    local.mkdir(parents=True, exist_ok=True)
    logs = local / 'build-logs' / time.strftime('%Y%m%d-%H%M%S')
    env['VICTORY_HOME'] = str(local)
    env['VICTORY_ADAPTER'] = 'RTX 4060'
    env['VICTORY_DATA_DIR'] = str(local / 'data')
    if args.build_only or not ENGINE.is_file() or not (ENGINE.parent / 'D3D12' / SDK_NAMES[0]).is_file():
        build(args, env, logs)
    if args.build_only:
        return
    if args.sdk_dir:
        prepare_sdk(args, env, logs)
    # New executable -> new cache. Never import the older Kelvaroq shader cache.
    digest = hashlib.sha256(ENGINE.read_bytes()).hexdigest()[:16]
    env['VICTORY_CACHE_DIR'] = str(local / 'cache' / digest)
    game = choose_game(args.game)
    env['VICTORY_GAME_DIR'] = str(game)
    if args.validate:
        env['VICTORY_TRANSLATE_ONLY'] = TARGET_HASHES
        env['VICTORY_D3D12_DEBUG'] = '1'
        run_logged([ENGINE, 'translate', '--validate', '--pipelines', '--list', '--jobs', '1', '--', game / 'shaders.rpf'],
                   env, local / 'validation' / f'targeted-{time.strftime("%Y%m%d-%H%M%S")}.log', ENGINE.parent)
        print('Review each validation/pipeline outcome; a zero exit code alone does not mean all shaders passed.')
        return
    # Use the new fork's native play command and its own RTX settings, not raw run or old Kelvaroq flags.
    cmd = [ENGINE, 'play', game / EXE_NAME, '--res', '1080to1440', '--dlss', args.dlss, '--no-framegen-ready', '--fps', '30']
    if args.series_s:
        cmd.append('--series-s')
    print('Fresh settings, saves and logs:', local, flush=True)
    print('Using new fork play command; F1 settings and F3 stats are available.', flush=True)
    status = subprocess.call([str(a) for a in cmd], env=env, cwd=str(ENGINE.parent))
    if status:
        raise RuntimeError(f'Engine exit {status:#x}; see {local / "logs"}')


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        print('FALKEN ERROR:', e, file=sys.stderr)
        sys.exit(1)
