# SPDX-License-Identifier: GPL-2.0-only
"""Install and check the ES kernel payload, then optionally produce its local Debian package."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
KERNEL = ROOT / 'configs/embedded-server/kernel'
DTB = 'qcom-msm8998-google-walleye.dtb'
CRITICAL_MODULES = ('qcom_cpufreq_hw', 'qcom_cpr3', 'spm', 'gpucc_msm8998', 'mmcc_msm8998',
                    'ipa', 'rmnet', 'bluetooth', 'btqca', 'hci_uart', 'hidp',
                    'typec', 'tcpm', 'qcom_usb_vbus_regulator', 'qcom_pmic_typec_smb2',
                    'walleye_touch_boost')


def record(path):
    with path.open('rb') as stream:
        return {'bytes': path.stat().st_size, 'sha256': hashlib.file_digest(stream, 'sha256').hexdigest()}


def copy(src, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)


def verify_reserved_memory(dtb):
    def fdt(*args):
        return subprocess.check_output(['fdtget', *args], text=True).split()
    if 'google,walleye' not in fdt('-t', 's', dtb, '/', 'compatible'):
        raise ValueError('DTB is not for walleye')
    regions = []
    for name in fdt('-l', dtb, '/reserved-memory'):
        path = '/reserved-memory/' + name
        if 'reg' not in fdt('-p', dtb, path):
            continue
        cells = iter(int(c, 16) for c in fdt('-t', 'x', dtb, path, 'reg'))
        for hi, lo, shi, slo in zip(cells, cells, cells, cells, strict=True):
            start = hi << 32 | lo
            regions.append((start, start + (shi << 32 | slo)))
    regions.sort()
    if any(previous[1] > current[0] for previous, current in zip(regions, regions[1:])):
        raise ValueError('Overlapping DTB reserved memory')
    stock = json.loads((ROOT / 'configs/stock-reserved-memory.json').read_text())['regions']
    for region in stock:
        cursor = int(region['start'], 16)
        end = cursor + int(region['size'], 16)
        for left, right in regions:
            if left <= cursor < right:
                cursor = right
        if cursor < end:
            raise ValueError('Missing reserved memory: ' + region['node'])
    return len(stock)


def verify_modules(stage, release, obj):
    modules = stage / 'usr/lib/modules' / release
    for flag, symbols in [('-F', 'System.map'), ('-E', 'Module.symvers')]:
        check = subprocess.run(['depmod', '-e', flag, obj / symbols, '-b', stage, release],
                               capture_output=True, text=True, check=True)
        if check.stderr or check.stdout:
            raise ValueError(f'depmod {flag}: {check.stderr}{check.stdout}')
    dependencies = {}
    critical = {}
    for name in CRITICAL_MODULES:
        output = subprocess.check_output(['modprobe', '-C', '/dev/null', '-d', stage, '-S', release,
                                          '--show-depends', name], text=True)
        paths = [Path(line.removeprefix('insmod ').strip()) for line in output.splitlines()
                 if line.startswith('insmod ')]
        if not paths or any(not path.is_file() or not path.resolve().is_relative_to(modules) for path in paths):
            raise ValueError(f'Module dependencies missing: {name}')
        dependencies[name] = [path.name for path in paths]
        module = paths[-1]
        vermagic = subprocess.check_output(['modinfo', '-F', 'vermagic', module], text=True).strip()
        if vermagic.split()[0] != release:
            raise ValueError(f'Wrong ABI for {module.name}: {vermagic}')
        critical[name] = {'file': module.name, 'vermagic': vermagic, **record(module)}
    expected = {name.removesuffix('.o') + '.ko' for name in (obj / 'modules.order').read_text().splitlines()}
    installed = {str(path.relative_to(modules / 'kernel')) for path in (modules / 'kernel').rglob('*.ko')}
    if installed != expected:
        raise ValueError(f'Module inventory differs: {installed ^ expected}')
    files = sorted(modules.rglob('*.ko'))
    if len(files) != len(expected) + 2 or any(p.is_symlink() for p in modules.rglob('*')):
        raise ValueError('Wrong external module count or workstation link in payload')
    return {'in_tree': len(installed), 'external': 2, 'total': len(files),
            'bytes': sum(path.stat().st_size for path in files), 'dependencies': dependencies,
            'critical_modules': critical,
            'depmod_System_map_diagnostics': 0, 'depmod_Module_symvers_diagnostics': 0}


def write_kernel_deb(recipe, stage, deb, result):
    release = recipe['release']
    manifest = stage / 'usr/share/doc/pixel2-walleye-kernel/build-manifest.json'
    manifest.parent.mkdir(parents=True, exist_ok=True)
    public_manifest = {key: result[key] for key in ('release', 'compiler', 'recipe', 'patches',
                       'verified_config_settings', 'stock_memory_ranges_covered', 'modules', 'files')}
    public_manifest['archives'] = recipe['archives']
    manifest.write_text(json.dumps(public_manifest, indent=2) + '\n')
    notice = manifest.with_name('copyright')
    linux = recipe['archives']['linux']['name']
    smb2 = recipe['archives']['smb2']['name'].removeprefix('qcom-pmic-typec-smb2-').removesuffix('.tar.gz')
    public_repo = 'Mr-Metatron/pixel2-deb-builder'
    ref = os.environ['GITHUB_SHA'] if os.environ.get('GITHUB_REPOSITORY') == public_repo else 'main'
    notice.write_text(
        'Linux is copyright Linus Torvalds and the respective kernel contributors.\n'
        'SMB2 includes contributions by The Linux Foundation, Linaro and Sam Day.\n'
        'Linux is distributed under GPL-2.0-only with the Linux syscall exception for UAPI.\n'
        'Individual files retain their SPDX licenses and copyright notices.\n'
        'The full GPL version 2 is in /usr/share/common-licenses/GPL-2 on Debian.\n\n'
        f'Linux source: https://cdn.kernel.org/pub/linux/kernel/v6.x/{linux}\n'
        f'SMB2 source: https://github.com/samcday/qcom-pmic-typec-smb2/archive/{smb2}.tar.gz\n'
        f'Board, modules, patches and build scripts: https://github.com/{public_repo}/tree/{ref}/kernel\n'
        'See the adjacent build-manifest.json for the hashes of the recipe and source archives.\n')
    allowed = {f'boot/Image.gz-{release}', f'boot/config-{release}', f'boot/dtbs/{release}/{DTB}',
               manifest.relative_to(stage).as_posix(), notice.relative_to(stage).as_posix()}
    modules = stage / 'usr/lib/modules' / release
    indexes = {'modules.' + name for name in ('alias', 'alias.bin', 'builtin', 'builtin.alias.bin',
               'builtin.bin', 'builtin.modinfo', 'dep', 'dep.bin', 'devname', 'order', 'softdep',
               'symbols', 'symbols.bin', 'weakdep', 'builtin.ranges')}
    for path in stage.rglob('*'):
        if path.is_symlink():
            raise ValueError(f'Unexpected link in kernel package: {path}')
        if path.is_dir() or path.relative_to(stage).as_posix() in allowed:
            continue
        if path.parent == modules and path.name in indexes:
            continue
        if path.suffix == '.ko' and any(path.is_relative_to(modules / group) for group in ('kernel', 'updates')):
            continue
        raise ValueError(f'Unexpected file in kernel package: {path}')
    config = stage / f'boot/config-{release}'
    if 'CONFIG_EXTRA_FIRMWARE=""' not in config.read_text().splitlines():
        raise ValueError('Kernel embeds extra firmware')
    for name, expected in result['files'].items():
        if record(stage / name) != expected:
            raise ValueError(f'Kernel build output differs: {name}')
    for name in allowed:
        if not (stage / name).is_file():
            raise ValueError(f'Kernel payload missing {name}')
    control = stage / 'DEBIAN'
    control.mkdir()
    (control / 'control').write_text(
        f'Package: pixel2-walleye-kernel\nVersion: {recipe["deb_version"]}\nArchitecture: arm64\n'
        'Depends: kmod\nMaintainer: Pixel 2 Linux project <31785662+Mr-Metatron@users.noreply.github.com>\n'
        'Description: Walleye embedded server Linux kernel, device tree and modules\n')
    for path in [stage, *stage.rglob('*')]:
        os.utime(path, (int(os.environ['SOURCE_DATE_EPOCH']),) * 2)
    subprocess.run(['dpkg-deb', '--root-owner-group', '--threads-max=2', '-Zxz', '-z2',
                    '--build', stage, deb], check=True)
    for field, expected in [('Package', 'pixel2-walleye-kernel'), ('Version', recipe['deb_version']),
                            ('Architecture', 'arm64')]:
        actual = subprocess.check_output(['dpkg-deb', '-f', deb, field], text=True).strip()
        if actual != expected:
            raise ValueError(f'Debian archive {field}: expected {expected}, got {actual}')
    shutil.rmtree(control)


def package(recipe, args, out, obj, make):
    release = recipe['release']
    filename = f'pixel2-walleye-kernel_{recipe["deb_version"]}_arm64.deb'
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        tmp = Path(tmp)
        result_dir = tmp / 'artifacts'
        stage = result_dir / 'payload'
        modules = stage / 'usr/lib/modules' / release
        modules.mkdir(parents=True)
        alias = stage / 'lib'
        alias.symlink_to('usr/lib')
        install = [*make, f'INSTALL_MOD_PATH={stage}', 'INSTALL_MOD_STRIP=1', 'DEPMOD=true']
        subprocess.run([*install, 'modules_install'], check=True)
        for name in ('smb2', 'touch-boost'):
            subprocess.run([*install, 'M=' + str(out / 'src' / name), 'modules_install'], check=True)
        (modules / 'build').unlink()
        info = verify_modules(stage, release, obj)
        alias.unlink()
        boot = stage / 'boot'
        image = boot / ('Image.gz-' + release)
        dtb = boot / 'dtbs' / release / DTB
        config = boot / ('config-' + release)
        copy(obj / 'arch/arm64/boot/Image.gz', image)
        copy(obj / 'arch/arm64/boot/dts/qcom/msm8998-google-walleye-server.dtb', dtb)
        copy(obj / '.config', config)
        intervals = verify_reserved_memory(dtb)
        result = {'release': release, 'compiler': subprocess.check_output(
                    [os.environ['CROSS_COMPILE'] + 'gcc', '--version'], text=True).splitlines()[0],
                  'recipe': record(KERNEL / 'manifest.json'), 'patches': len(recipe['patches']),
                  'verified_config_settings': 123, 'jobs': args.jobs, 'nice': os.getpriority(os.PRIO_PROCESS, 0),
                  'stock_memory_ranges_covered': intervals, 'modules': info,
                  'files': {str(p.relative_to(stage)): record(p) for p in (image, dtb, config)}}
        if args.build_deb:
            deb = result_dir / filename
            write_kernel_deb(recipe, stage, deb, result)
            extracted = tmp / 'unpacked'
            subprocess.run(['dpkg-deb', '-x', deb, extracted], check=True)
            (extracted / 'lib').symlink_to('usr/lib')
            if verify_modules(extracted, release, obj) != info:
                raise ValueError('Debian archive module verification differs')
            for path, expected in result['files'].items():
                if record(extracted / path) != expected:
                    raise ValueError('Debian archive changed ' + path)
            result['deb'] = {'name': filename, **record(deb)}
        manifest = result_dir / 'build-manifest.json'
        manifest.write_text(json.dumps(result, indent=2) + '\n')
        result_dir.rename(out / 'artifacts')
