#!/usr/bin/env python3
"""Install an isolated, authenticated TURN service beside Starly Gateway.

Defaults to read-only preflight. Use --apply only on the intended server.
The script never prints the generated TURN secret or device credentials.
"""
from __future__ import annotations

import argparse
import grp
import ipaddress
import os
import pwd
import secrets
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path

APP = Path('/opt/starly-gateway/app/starly_gateway.py')
CONF = Path('/etc/starly-turn')
SECRET = CONF / 'secret'
TURN_CONF = CONF / 'turnserver.conf'
SERVICE = Path('/etc/systemd/system/starly-turn.service')
DEFAULT_TURN_UNIT = Path('/etc/systemd/system/coturn.service')
DROPIN = Path('/etc/systemd/system/starly-gateway.service.d/turn.conf')
HOOK = Path('/etc/letsencrypt/renewal-hooks/deploy/starly-turn')
BACKUPS = Path('/root/starly-backups')
LOCAL_SOURCE = Path(__file__).resolve().with_name('starly_gateway.py')
LOCAL_BACKUP = Path(__file__).resolve().with_name('backup.py')


def command(*args: str, capture: bool = False) -> str:
    completed = subprocess.run(args, check=True, text=True,
                               stdout=subprocess.PIPE if capture else None,
                               stderr=subprocess.PIPE if capture else None)
    return completed.stdout.strip() if capture else ''


def atomic_write(path: Path, content: bytes, mode: int, group: str = 'root', owner: int = 0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f'.{path.name}.', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chown(temporary, owner, grp.getgrnam(group).gr_gid)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def detect_private_ip() -> str:
    route = command('ip', '-4', 'route', 'get', '1.1.1.1', capture=True).split()
    return str(ipaddress.IPv4Address(route[route.index('src') + 1]))


def gateway_data_paths() -> tuple[Path, Path]:
    """Find the running service's actual data, without logging its environment."""
    pid = command('systemctl', 'show', 'starly-gateway', '--property=MainPID',
                  '--value', capture=True)
    if not pid.isdigit() or int(pid) <= 0:
        raise ValueError('cannot identify the running Gateway process for backup')
    entries = Path('/proc', pid, 'environ').read_bytes().split(b'\0')
    values = {}
    for entry in entries:
        name, separator, value = entry.partition(b'=')
        if separator and name in (b'STARLY_GATEWAY_DATA', b'STARLY_GATEWAY_PAIRINGS'):
            values[name.decode()] = os.fsdecode(value)
    data = Path(values.get('STARLY_GATEWAY_DATA', ''))
    pairings = Path(values.get('STARLY_GATEWAY_PAIRINGS', ''))
    if not data.is_absolute() or not pairings.is_absolute():
        raise ValueError('Gateway data paths must be explicitly configured as absolute paths')
    data = data.resolve(strict=True)
    pairings = pairings.resolve(strict=True)
    if not data.is_dir() or not (data / 'gateway.sqlite3').is_file() or not pairings.is_file():
        raise ValueError('Gateway database or pairing file is missing; refusing installation')
    return data, pairings


def create_verified_backup(destination: Path, data: Path, pairings: Path) -> Path:
    """Require a consistent private backup before installing or changing services."""
    if not LOCAL_BACKUP.is_file():
        raise ValueError('backup.py must accompany the TURN installer')
    command(sys.executable, str(LOCAL_BACKUP), '--data-dir', str(data),
            '--pairings', str(pairings), '--output-dir', str(destination))
    archives = list(destination.glob('starly-gateway-*.zip'))
    if len(archives) != 1 or not archives[0].is_file():
        raise ValueError('Gateway backup archive was not created')
    archive = archives[0]
    if stat.S_IMODE(archive.stat().st_mode) & 0o077:
        raise ValueError('Gateway backup is accessible to other users')
    with zipfile.ZipFile(archive) as saved:
        if set(saved.namelist()) != {'gateway.sqlite3', 'pairings.json'} or saved.testzip():
            raise ValueError('Gateway backup archive verification failed')
    return archive


def validate(args: argparse.Namespace) -> tuple[str, str, Path]:
    public = ipaddress.IPv4Address(args.public_ip)
    if not public.is_global:
        raise ValueError('TURN public IP must be globally routable')
    private = str(ipaddress.IPv4Address(args.private_ip or detect_private_ip()))
    cert_dir = Path(args.cert_dir)
    if not cert_dir.is_absolute() or not str(cert_dir).startswith('/etc/letsencrypt/live/'):
        raise ValueError('certificate directory must be under /etc/letsencrypt/live')
    if not (cert_dir / 'fullchain.pem').is_file() or not (cert_dir / 'privkey.pem').is_file():
        raise ValueError('certificate files are missing')
    certificate = command('openssl', 'x509', '-in', str(cert_dir / 'fullchain.pem'), '-noout',
                          '-ext', 'subjectAltName', capture=True)
    if f'IP Address:{public}' not in certificate:
        raise ValueError('certificate does not cover the TURN public IP')
    command('openssl', 'x509', '-in', str(cert_dir / 'fullchain.pem'), '-noout', '-checkend', '3600')
    if not APP.is_file() or not LOCAL_SOURCE.is_file() or not LOCAL_BACKUP.is_file():
        raise ValueError('Gateway source or required backup helper not found')
    if CONF.exists() or any(path.exists() for path in (SERVICE, DROPIN, HOOK)):
        raise ValueError('existing TURN configuration detected; inspect it before reinstalling')
    pwd.getpwnam('starly')
    if shutil.which('turnserver'):
        raise ValueError('a TURN installation already exists; refusing to replace it')
    if DEFAULT_TURN_UNIT.exists() or DEFAULT_TURN_UNIT.is_symlink():
        raise ValueError('existing coturn systemd override detected; inspect it first')
    try:
        pwd.getpwnam('starly-turn')
    except KeyError:
        pass
    else:
        raise ValueError('existing starly-turn account detected; inspect it before installing')
    for kind, port in ((socket.SOCK_DGRAM, 3478), (socket.SOCK_STREAM, 3478),
                       (socket.SOCK_STREAM, 5349)):
        with socket.socket(socket.AF_INET, kind) as probe:
            probe.bind((private, port))
    command('systemctl', 'is-active', '--quiet', 'starly-gateway')
    gateway_data_paths()
    command('curl', '--fail', '--silent', '--show-error', f'https://{public}/health')
    return str(public), private, cert_dir


def install_package() -> None:
    command('systemctl', 'mask', 'coturn.service')
    try:
        if shutil.which('apt-get'):
            env = {**os.environ, 'DEBIAN_FRONTEND': 'noninteractive'}
            subprocess.run(['apt-get', 'update'], check=True, env=env)
            subprocess.run(['apt-get', 'install', '-y', '--no-install-recommends', 'coturn'], check=True, env=env)
        elif shutil.which('dnf'):
            command('dnf', 'install', '-y', 'coturn')
        elif shutil.which('yum'):
            command('yum', 'install', '-y', 'coturn')
        else:
            raise ValueError('supported package manager not found')
    finally:
        subprocess.run(['systemctl', 'unmask', 'coturn.service'], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # This package was absent in preflight. Its default service must not run
    # alongside our restricted instance.
    subprocess.run(['systemctl', 'disable', '--now', 'coturn'], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def turn_config(public: str, private: str, secret: str) -> str:
    denied = [
        '0.0.0.0-0.255.255.255', '10.0.0.0-10.255.255.255',
        '100.64.0.0-100.127.255.255', '127.0.0.0-127.255.255.255',
        '169.254.0.0-169.254.255.255', '172.16.0.0-172.31.255.255',
        '192.168.0.0-192.168.255.255', f'{public}-{public}',
    ]
    lines = [f'listening-ip={private}', f'relay-ip={private}', f'external-ip={public}/{private}',
             'listening-port=3478', 'tls-listening-port=5349', 'min-port=49160', 'max-port=49200',
             'fingerprint', 'use-auth-secret', f'static-auth-secret={secret}', 'realm=starly-turn',
             f'cert={CONF / "fullchain.pem"}', f'pkey={CONF / "privkey.pem"}',
             'no-cli', 'no-dtls', 'no-loopback-peers', 'no-multicast-peers', 'no-tcp-relay',
             'stale-nonce=600', 'user-quota=4', 'total-quota=32', 'max-bps=5242880',
             'bps-capacity=10485760', 'relay-threads=2', 'pidfile=/run/starly-turn/turnserver.pid',
             'log-file=stdout', 'simple-log']
    lines.extend(f'denied-peer-ip={value}' for value in denied)
    return '\n'.join(lines) + '\n'


def deploy_hook(cert_dir: Path) -> str:
    cert = shlex.quote(str(cert_dir))
    directory = shlex.quote(str(CONF))
    return f'''#!/bin/sh
set -eu
[ "${{RENEWED_LINEAGE:-}}" = {cert} ] || exit 0
install -o root -g starly-turn -m 0640 {cert}/fullchain.pem {directory}/fullchain.pem.new
install -o root -g starly-turn -m 0640 {cert}/privkey.pem {directory}/privkey.pem.new
mv -f {directory}/fullchain.pem.new {directory}/fullchain.pem
mv -f {directory}/privkey.pem.new {directory}/privkey.pem
systemctl try-restart starly-turn.service
'''


def apply(public: str, private: str, cert_dir: Path) -> None:
    BACKUPS.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup_root = BACKUPS.stat()
    if BACKUPS.is_symlink() or backup_root.st_uid != 0 or stat.S_IMODE(backup_root.st_mode) & 0o077:
        raise ValueError('Gateway backup directory must be private and owned by root')
    backup = BACKUPS / ('before-turn-' + datetime.now().strftime('%Y%m%d-%H%M%S'))
    backup.mkdir(mode=0o700)
    original_stat = APP.stat()
    app_group = grp.getgrgid(original_stat.st_gid).gr_name
    app_mode = stat.S_IMODE(original_stat.st_mode)
    shutil.copy2(APP, backup / 'starly_gateway.py')
    data, pairings = gateway_data_paths()
    create_verified_backup(backup, data, pairings)
    install_package()
    if not shutil.which('turnserver'):
        raise ValueError('coturn package did not install turnserver')
    command('useradd', '--system', '--no-create-home', '--shell', '/usr/sbin/nologin',
            '--user-group', 'starly-turn')
    CONF.mkdir(mode=0o711, parents=True, exist_ok=False)
    secret = secrets.token_hex(32)
    atomic_write(SECRET, (secret + '\n').encode(), 0o640, 'starly')
    atomic_write(TURN_CONF, turn_config(public, private, secret).encode(), 0o640, 'starly-turn')
    atomic_write(CONF / 'fullchain.pem', (cert_dir / 'fullchain.pem').read_bytes(), 0o640, 'starly-turn')
    atomic_write(CONF / 'privkey.pem', (cert_dir / 'privkey.pem').read_bytes(), 0o640, 'starly-turn')
    turnserver = shutil.which('turnserver')
    unit = f'''[Unit]
Description=Starly authenticated TURN relay
After=network-online.target
Wants=network-online.target
[Service]
Type=simple
User=starly-turn
Group=starly-turn
ExecStart={turnserver} -c {TURN_CONF}
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict
RuntimeDirectory=starly-turn
[Install]
WantedBy=multi-user.target
'''
    atomic_write(SERVICE, unit.encode(), 0o644)
    atomic_write(HOOK, deploy_hook(cert_dir).encode(), 0o755)
    command('systemctl', 'daemon-reload')
    try:
        command('systemctl', 'enable', '--now', 'starly-turn.service')
        time.sleep(2)
        command('systemctl', 'is-active', '--quiet', 'starly-turn.service')
        urls = f'stun:{public}:3478,turn:{public}:3478?transport=udp,turns:{public}:5349?transport=tcp'
        dropin = ('[Service]\nEnvironment=STARLY_TURN_SECRET_FILE=' + str(SECRET) +
                  '\nEnvironment=STARLY_TURN_URLS=' + urls + '\n')
        atomic_write(DROPIN, dropin.encode(), 0o644)
        atomic_write(APP, LOCAL_SOURCE.read_bytes(), app_mode, app_group, original_stat.st_uid)
        command('/opt/starly-gateway/venv/bin/python', '-m', 'py_compile', str(APP))
        command('systemctl', 'daemon-reload')
        command('systemctl', 'restart', 'starly-gateway.service')
        command('systemctl', 'is-active', '--quiet', 'starly-gateway.service')
        command('curl', '--fail', '--silent', '--show-error', '--retry', '5', '--retry-connrefused',
                '--retry-delay', '1', f'https://{public}/health')
    except Exception:
        # Only remove the drop-in created by this invocation; preserve all
        # existing Gateway data and restore its original executable source.
        if DROPIN.exists():
            DROPIN.unlink()
        atomic_write(APP, (backup / 'starly_gateway.py').read_bytes(), app_mode, app_group, original_stat.st_uid)
        subprocess.run(['systemctl', 'daemon-reload'], check=False)
        subprocess.run(['systemctl', 'restart', 'starly-gateway.service'], check=False)
        subprocess.run(['systemctl', 'disable', '--now', 'starly-turn.service'], check=False)
        raise
    print('TURN and Gateway services started; existing pairing data was preserved.')
    print('Allow TCP/UDP 3478, TCP 5349 and UDP 49160-49200 in the cloud firewall.')
    print('Backup location:', backup)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--public-ip', required=True)
    parser.add_argument('--private-ip', default='')
    parser.add_argument('--cert-dir', required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise SystemExit('run as root')
    public, private, cert_dir = validate(args)
    print('Preflight passed:', public, 'mapped to', private)
    if args.apply:
        apply(public, private, cert_dir)
    else:
        print('No changes made; pass --apply after reviewing firewall and certificate settings.')


if __name__ == '__main__':
    main()
