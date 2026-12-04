#!/usr/bin/env python3
"""Configure native WSL tools to use Windows 1Password. No secrets are read."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

BEGIN = '# BEGIN win-tools WSL'
END = '# END win-tools WSL'
SOCKET = '1password-agent.socket'


def run(args, *, check=True):
    result = subprocess.run(args, capture_output=True, text=True, timeout=20)
    if check and result.returncode:
        raise RuntimeError(f'{args[0]} failed: {result.stderr.strip() or result.stdout.strip()}')
    return result


def managed_block(path, body):
    """Prepend settings, outside any existing SSH Host/Match or shell early return."""
    if path.is_symlink():
        raise RuntimeError(f'{path} is a symlink; manage its target explicitly before setup.')
    old = path.read_text() if path.exists() else ''
    pattern = rf'(?m)^{re.escape(BEGIN)}\n.*?^{re.escape(END)}\n?'
    if old.count(BEGIN) != old.count(END) or old.count(BEGIN) > 1:
        raise RuntimeError(f'Malformed managed block in {path}; repair it before rerunning.')
    old, _ = re.subn(pattern, '', old, flags=re.S)
    if BEGIN in old or END in old:
        raise RuntimeError(f'Malformed managed block in {path}; repair it before rerunning.')
    old = old.lstrip('\n')
    return f'{BEGIN}\n{body.rstrip()}\n{END}\n\n{old}'


def desired_files(user_home, windows_bin):
    env = '''# Managed by win-tools/setup-wsl.py. Sourcing this starts no processes.
case ":${PATH:-}:" in
    *":$HOME/.local/bin:"*) ;;
    *) PATH="$HOME/.local/bin:${PATH:-}" ;;
esac
export PATH
export SSH_AUTH_SOCK="$HOME/.ssh/agent.sock"
'''
    source = '[ ! -r "$HOME/.config/win-tools/wsl-env.sh" ] || . "$HOME/.config/win-tools/wsl-env.sh"'
    libexec = user_home / '.local/libexec/win-tools'
    unit_dir = user_home / '.config/systemd/user'
    files = {
        user_home / '.local/bin/op': (
            '#!/bin/sh\n# Managed by win-tools/setup-wsl.py.\n'
            f'exec {shlex.quote(str(windows_bin / "op.exe"))} "$@"\n', 0o755),
        libexec / 'agent-relay': (
            '#!/bin/sh\n# Managed by win-tools/setup-wsl.py.\n'
            f'exec {shlex.quote(str(windows_bin / "npiperelay.exe"))} '
            '-p -l -ei -s //./pipe/openssh-ssh-agent\n', 0o755),
        user_home / '.config/win-tools/wsl-env.sh': (env, 0o644),
        # Keep the old hook working during migration; old startup references are harmless.
        user_home / '.ssh/agent-bridge.sh': (
            '# Managed by win-tools/setup-wsl.py; compatibility for the old shell hook.\n'
            + source + '\n', 0o644),
        unit_dir / SOCKET: ('''[Unit]
Description=Windows 1Password SSH agent socket

[Socket]
ListenStream=%h/.ssh/agent.sock
SocketMode=0600
DirectoryMode=0700
Accept=yes
RemoveOnStop=yes

[Install]
WantedBy=sockets.target
''', 0o644),
        unit_dir / '1password-agent@.service': ('''[Unit]
Description=Windows 1Password SSH agent connection

[Service]
WorkingDirectory=%h/.local/libexec/win-tools
ExecStart=/usr/bin/socat STDIO EXEC:./agent-relay,nofork
StandardInput=socket
StandardOutput=inherit
StandardError=journal
''', 0o644),
    }
    shell_files = ['.profile', '.bashrc', '.zprofile', '.zshrc']
    shell_files += [name for name in ('.bash_profile', '.bash_login')
                    if (user_home / name).exists()]
    for name in shell_files:
        path = user_home / name
        mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
        files[path] = (managed_block(path, source), mode)
    ssh_config = user_home / '.ssh/config'
    files[ssh_config] = (managed_block(ssh_config, '''Host *
    IdentityAgent ~/.ssh/agent.sock
Host *'''), 0o600)
    return files


def different(path, body, mode):
    return (not path.exists() or path.read_bytes() != body.encode()
            or path.stat().st_mode & 0o777 != mode)


def validate_destinations(files):
    for path in files:
        if path.is_symlink():
            raise RuntimeError(f'{path} is a symlink; manage its target explicitly before setup.')
        if path.exists() and not path.is_file():
            raise RuntimeError(f'{path} is not a regular file.')


def write_files(user_home, files):
    changes = [p for p, (body, mode) in files.items() if different(p, body, mode)]
    if not changes:
        return None
    backup = user_home / '.local/state/win-tools' / datetime.now(timezone.utc).strftime('backup-%Y%m%dT%H%M%S.%fZ')
    backup.mkdir(parents=True, mode=0o700)
    for path in changes:
        if path.exists():
            saved = backup / path.relative_to(user_home)
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, saved)
        else:
            with (backup / 'created-files.txt').open('a') as created:
                created.write(str(path.relative_to(user_home)) + '\n')
        path.parent.mkdir(parents=True, exist_ok=True)
        body, mode = files[path]
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            temporary = Path(tmp.name)
            tmp.write(body.encode())
        try:
            temporary.chmod(mode)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        print(f'Updated {path}')
    return backup


def windows_bin_path(override):
    if override:
        return Path(override).expanduser().resolve()
    powershell = shutil.which('powershell.exe')
    if not powershell:
        raise RuntimeError('Windows interop/PATH is unavailable. Pass --windows-bin with the WSL path to Windows ~/.local/bin.')
    profile = run([powershell, '-NoProfile', '-NonInteractive', '-Command',
                   '[Environment]::GetFolderPath("UserProfile")']).stdout.strip()
    if not profile:
        raise RuntimeError('Windows returned an empty user profile path.')
    return Path(run(['wslpath', '-u', profile]).stdout.strip()) / '.local/bin'


def preflight(windows_bin):
    if 'microsoft' not in Path('/proc/sys/kernel/osrelease').read_text().lower():
        raise RuntimeError('Run this installer inside WSL as your normal Linux user.')
    if os.geteuid() == 0:
        raise RuntimeError('Run this installer as your normal user, without sudo/doas.')
    for command in ('/usr/bin/socat', '/usr/bin/ssh', '/usr/bin/ssh-add', 'systemctl'):
        if not shutil.which(command):
            raise RuntimeError(f'Missing {command}; install socat and openssh-client in WSL first.')
    run(['systemctl', '--user', 'show', '--property=Version', '--value'])
    for name in ('op.exe', 'npiperelay.exe'):
        if not (windows_bin / name).is_file():
            raise RuntimeError(f'Missing {windows_bin / name}; run install.ps1 in Windows first.')
    run([str(windows_bin / 'op.exe'), '--version'])
    # Go help exits successfully and writes its version/options to stderr.
    relay = run([str(windows_bin / 'npiperelay.exe'), '-h'], check=False)
    help_text = relay.stdout + relay.stderr
    if (relay.returncode or not re.search(r'npiperelay v\d+\.\d+\.\d+', help_text)
            or not re.search(r'(?m)^\s+-l\s', help_text)):
        raise RuntimeError('npiperelay lacks bounded pipe retries. Apply the updated tools.dsc.yaml in Windows first.')


def configure(user_home, windows_bin, check=False):
    files = desired_files(user_home, windows_bin)
    validate_destinations(files)
    drift = [p for p, (body, mode) in files.items() if different(p, body, mode)]
    active = run(['systemctl', '--user', 'is-active', '--quiet', SOCKET], check=False).returncode == 0
    enabled = run(['systemctl', '--user', 'is-enabled', '--quiet', SOCKET], check=False).returncode == 0
    if check:
        for path in drift:
            print(f'Needs update: {path}')
        if not active or not enabled:
            print(f'{SOCKET}: active={active}, enabled={enabled}')
        return 1 if drift or not active or not enabled else 0
    socket = user_home / '.ssh/agent.sock'
    if (socket.exists() or socket.is_symlink()) and not active:
        raise RuntimeError(f'{socket} exists without the managed socket running. Stop the old listener and remove its socket before setup.')
    (user_home / '.ssh').mkdir(mode=0o700, exist_ok=True)
    (user_home / '.ssh').chmod(0o700)
    backup = write_files(user_home, files)
    if backup:
        print(f'Backup: {backup}')
        run(['systemctl', '--user', 'daemon-reload'])
    run(['systemctl', '--user', 'enable', '--now', SOCKET])
    # Restart only after a change to the socket definition, never on every shell.
    if active and (user_home / '.config/systemd/user' / SOCKET) in drift:
        run(['systemctl', '--user', 'restart', SOCKET])
    print('WSL integration configured. Open a new shell, then run ssh-add -l and op vault list.')
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='report configuration drift without writing; exit 1 on drift')
    parser.add_argument('--windows-bin', help='WSL path to Windows win-tools bin directory (default: detected Windows profile/.local/bin)')
    args = parser.parse_args(argv)
    try:
        windows_bin = windows_bin_path(args.windows_bin)
        preflight(windows_bin)
        return configure(Path.home(), windows_bin, args.check)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
