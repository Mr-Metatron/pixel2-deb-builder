#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build the Debian walleye kernel from pinned archives on ARM64 or an x86_64 workstation."""
import argparse
from collections import Counter
import fcntl
import hashlib
import json
import os
import platform
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RECIPE = ROOT / 'configs/embedded-server/kernel/manifest.json'
DTS = Path('arch/arm64/boot/dts/qcom')
BOARD = 'msm8998-google-walleye-server'
EPOCH = '1795564800'


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_manifest():
    recipe = json.loads(RECIPE.read_text())
    patches = recipe['patches']
    require(len(patches) == len({p['path'] for p in patches}) == 121, 'Expected 121 distinct patch inputs')
    require(Counter(p['stage'] for p in patches) == {'kernel': 100, 'board': 1, 'soc': 13, 'smb2': 7},
            'Unexpected patch stages')
    inputs = [*patches, recipe['board'], *recipe['board_includes'], recipe['gfx_regulator'],
              *recipe['touch_boost'], *recipe['config_fragments']]
    for item in inputs:
        require(sha(ROOT / item['path']) == item['sha256'], 'Input differs: ' + item['path'])
    return recipe


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def apply_group(recipe, stage, tree):
    for item in recipe['patches']:
        if item['stage'] != stage:
            continue
        path = ROOT / item['path']
        if 'include' in item or 'exclude' in item:
            filters = [f'--{key}={name}' for key in ('include', 'exclude') for name in item.get(key, [])]
            run('git', 'apply', '--no-index', *filters, path, cwd=tree,
                env={**os.environ, 'GIT_CEILING_DIRECTORIES': str(tree.parent)})
        else:
            target = [tree / DTS / (BOARD + '.dts')] if stage == 'board' else ['-p1']
            run('patch', '-s', '--batch', '--forward', '--fuzz=0', '--no-backup-if-mismatch',
                *target, '-i', path, cwd=tree)


def prepare(recipe, sources, out):
    target = out / 'src'
    if target.exists():
        require((target / 'recipe.sha256').read_text() == sha(RECIPE), 'Use a fresh output for this recipe')
        return
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp) / 'src'
        for name, spec in recipe['archives'].items():
            archive = sources / spec['name']
            require(sha(archive) == spec['sha256'], f'Archive differs: {archive}')
            tree = stage / name
            tree.mkdir(parents=True)
            run('tar', '-xf', archive, '--strip-components=1', '-C', tree)
        kernel = stage / 'linux'
        board = kernel / DTS / (BOARD + '.dts')
        apply_group(recipe, 'kernel', kernel)
        shutil.copyfile(ROOT / recipe['board']['path'], board)
        apply_group(recipe, 'board', kernel)
        with board.open('a') as stream:
            for item in recipe['board_includes']:
                src = ROOT / item['path']
                shutil.copyfile(src, board.parent / src.name)
                stream.write(f'\n#include "{src.name}"\n')
        apply_group(recipe, 'soc', kernel)
        with board.open('a') as stream:
            stream.write('\n#include "msm8998-google-walleye-charge.dtsi"\n')
        with (board.parent / 'Makefile').open('a') as stream:
            stream.write(f'\ndtb-$(CONFIG_ARCH_QCOM) += {BOARD}.dtb\n')
        regulator = ROOT / recipe['gfx_regulator']['path']
        shutil.copyfile(regulator, kernel / 'drivers/regulator' / regulator.name)
        apply_group(recipe, 'smb2', stage / 'smb2')
        touch = stage / 'touch-boost'
        touch.mkdir()
        for item in recipe['touch_boost']:
            shutil.copy(ROOT / item['path'], touch)
        (stage / 'recipe.sha256').write_text(sha(RECIPE))
        stage.rename(target)


def config_values(path):
    settings = {}
    for line in path.read_text().splitlines():
        match = re.fullmatch(r'(?:# )?CONFIG_(\w+)(?:=(.*)| is not set)', line)
        if match:
            settings[match[1]] = match[2] or 'n'
    return settings


def verify_config(config, delta):
    expected = config_values(delta)
    require(len(expected) == 123, 'Expected 123 server settings')
    actual = config_values(config)
    for name, wanted in expected.items():
        require(actual.get(name, 'n') == wanted, f'CONFIG_{name}: expected {wanted}, got {actual.get(name)}')


def configure(recipe, tree, obj, make):
    run(*make, 'defconfig')
    platforms = re.findall(r'^config (ARCH_\w+)', (tree / 'arch/arm64/Kconfig.platforms').read_text(), re.M)
    require('ARCH_QCOM' in platforms, 'Missing Qualcomm platform')
    run(tree / 'scripts/config', '--file', obj / '.config',
        *(arg for name in platforms if name != 'ARCH_QCOM' for arg in ('--disable', name)))
    fragments = [ROOT / item['path'] for item in recipe['config_fragments']]
    run(tree / 'scripts/kconfig/merge_config.sh', '-m', '-O', obj, obj / '.config', *fragments, cwd=obj)
    run(*make, 'olddefconfig')
    run(*make, 'syncconfig')
    verify_config(obj / '.config', fragments[-1])
    release = run(*make, '-s', '--no-print-directory', 'kernelrelease', capture_output=True, text=True)
    require(release.stdout.strip() == recipe['release'], f'Unexpected kernelrelease: {release.stdout}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sources', type=Path, default=ROOT / 'sources')
    parser.add_argument('--output', type=Path, default=ROOT / 'build/es-next-kernel')
    parser.add_argument('--jobs', type=int, default=2)
    parser.add_argument('--native', action='store_true', help='Build with GCC on an ARM64 host')
    parser.add_argument('--ccache', action='store_true')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--object', type=Path, help='Rebuild a single in-tree object, e.g. drivers/ufs/host/ufs-qcom.o')
    mode.add_argument('--config-only', action='store_true')
    mode.add_argument('--build-deb', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.jobs <= (len(os.sched_getaffinity(0)) if args.native else 4):
        parser.error('Job count exceeds the available build capacity')
    if args.native and platform.machine() != 'aarch64':
        parser.error('--native requires an ARM64 host')
    prefix = '' if args.native else 'aarch64-linux-gnu-'
    compiler = prefix + 'gcc'
    if os.getpriority(os.PRIO_PROCESS, 0) < 10:
        os.setpriority(os.PRIO_PROCESS, 0, 10)
    os.environ.update(ARCH='arm64', CROSS_COMPILE=prefix, LOCALVERSION='',
                      KBUILD_BUILD_TIMESTAMP='@' + EPOCH, SOURCE_DATE_EPOCH=EPOCH, KBUILD_BUILD_USER='pixel2',
                      KBUILD_BUILD_HOST='builder', KBUILD_BUILD_VERSION='1', LC_ALL='C')
    require(shutil.which(compiler), f'Missing compiler: {compiler}')
    recipe = read_manifest()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    with (out / '.build.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not (args.config_only or args.object) and (out / 'artifacts').exists():
            raise FileExistsError(f'Completed output exists: {out / "artifacts"}')
        prepare(recipe, args.sources.resolve(), out)
        tree = out / 'src/linux'
        obj = out / 'obj'
        obj.mkdir(exist_ok=True)
        cc = ('ccache ' if args.ccache else '') + compiler
        make = ['make', '-C', tree, f'O={obj}', f'-j{args.jobs}', 'ARCH=arm64', 'CC=' + cc,
                'CROSS_COMPILE=' + prefix, 'KCFLAGS=-Werror', 'HOSTCFLAGS=-Werror']
        configure(recipe, tree, obj, make)
        if args.config_only:
            return
        if args.object:
            target = args.object.as_posix()
            require(re.fullmatch(r'[a-zA-Z0-9_+-]+(?:/[a-zA-Z0-9_+-]+)+\.o', target),
                    'Expected a relative in-tree object path')
            run(*make, target)
            return
        run(*make, 'Image.gz', 'qcom/' + BOARD + '.dtb', 'modules')
        for source in ('smb2', 'touch-boost'):
            run(*make, 'M=' + str(out / 'src' / source), 'modules')
        from es_kernel_package import package
        package(recipe, args, out, obj, make)


if __name__ == '__main__':
    main()
