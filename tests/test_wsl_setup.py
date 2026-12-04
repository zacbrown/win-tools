import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('setup_wsl', ROOT / 'setup-wsl.py')
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / 'Linux User'
        self.home.mkdir()
        self.windows = Path(self.temp.name) / "Windows User's bin"
        self.windows.mkdir()
        self.commands = []
        self.active = False
        self.enabled = False

    def systemctl(self, args, check=True):
        self.commands.append(args)
        if 'is-active' in args:
            return subprocess.CompletedProcess(args, 0 if self.active else 3, '', '')
        if 'is-enabled' in args:
            return subprocess.CompletedProcess(args, 0 if self.enabled else 1, '', '')
        if 'enable' in args:
            self.active = self.enabled = True
        return subprocess.CompletedProcess(args, 0, '', '')

    def test_apply_check_and_repeat_preserve_settings(self):
        bashrc = self.home / '.bashrc'
        bashrc.write_bytes(b'# custom\r\nreturn\r\n')
        (self.home / '.ssh').mkdir()
        config = self.home / '.ssh/config'
        config.write_text('Host example\n    User alice\n')
        with patch.object(setup, 'run', self.systemctl):
            before = sorted(self.home.rglob('*'))
            self.assertEqual(setup.configure(self.home, self.windows, check=True), 1)
            self.assertEqual(before, sorted(self.home.rglob('*')))
            self.assertEqual(setup.configure(self.home, self.windows), 0)
            self.assertEqual(setup.configure(self.home, self.windows, check=True), 0)
            files = {p: (p.read_bytes(), p.stat().st_mtime_ns)
                     for p in self.home.rglob('*') if p.is_file()}
            self.commands.clear()
            self.assertEqual(setup.configure(self.home, self.windows), 0)
            self.assertEqual(files, {p: (p.read_bytes(), p.stat().st_mtime_ns)
                                    for p in self.home.rglob('*') if p.is_file()})
            self.assertFalse(any('restart' in cmd or 'daemon-reload' in cmd for cmd in self.commands))
        self.assertIn('# custom\nreturn\n', bashrc.read_text())
        self.assertLess(bashrc.read_text().index(setup.BEGIN), bashrc.read_text().index('return'))
        self.assertIn('Host example\n    User alice\n', config.read_text())
        backup = next((self.home / '.local/state/win-tools').glob('backup-*'))
        self.assertEqual((backup / '.bashrc').read_bytes(), b'# custom\r\nreturn\r\n')
        self.assertEqual(config.stat().st_mode & 0o777, 0o600)
        for p in setup.desired_files(self.home, self.windows):
            self.assertNotIn(b'\r', p.read_bytes())

    def test_wrappers_quote_windows_paths_and_preserve_arguments(self):
        # The fixture contains spaces and an apostrophe in its path.
        for executable in ('op.exe', 'npiperelay.exe'):
            path = self.windows / executable
            path.write_text('#!/bin/sh\nprintf "<%s>\\n" "$@"\n')
            path.chmod(0o755)
        setup.write_files(self.home, setup.desired_files(self.home, self.windows))
        op = self.home / '.local/bin/op'
        output = subprocess.check_output([op, 'argument with spaces', 'literal $HOME'], text=True)
        self.assertEqual(output, '<argument with spaces>\n<literal $HOME>\n')
        relay = self.home / '.local/libexec/win-tools/agent-relay'
        output = subprocess.check_output([relay], text=True)
        self.assertEqual(output, '<-p>\n<-l>\n<-ei>\n<-s>\n<//./pipe/openssh-ssh-agent>\n')

    def test_startup_environment_is_repeatable_without_spawning_processes(self):
        setup.write_files(self.home, setup.desired_files(self.home, self.windows))
        env = dict(os.environ, HOME=str(self.home), PATH='/usr/bin:/bin')
        command = '. "$HOME/.config/win-tools/wsl-env.sh"; . "$HOME/.config/win-tools/wsl-env.sh"; printf "%s\\n%s\\n" "$PATH" "$SSH_AUTH_SOCK"'
        result = subprocess.check_output(['/bin/sh', '-c', command], env=env, text=True)
        self.assertEqual(result, f'{self.home}/.local/bin:/usr/bin:/bin\n{self.home}/.ssh/agent.sock\n')

    def test_refuses_unmanaged_socket_and_symlink(self):
        (self.home / '.ssh').mkdir()
        socket = self.home / '.ssh/agent.sock'
        socket.touch()
        with patch.object(setup, 'run', self.systemctl), self.assertRaisesRegex(RuntimeError, 'old listener'):
            setup.configure(self.home, self.windows)
        self.assertFalse((self.home / '.local').exists())
        socket.unlink()
        (self.home / '.bashrc').symlink_to(self.windows / 'external')
        with self.assertRaisesRegex(RuntimeError, 'symlink'):
            setup.configure(self.home, self.windows)

    def test_legacy_help_exit_gives_upgrade_instruction(self):
        for name in ('op.exe', 'npiperelay.exe'):
            (self.windows / name).touch()

        def probe(args, check=True):
            if args[-1] == '-h':
                return subprocess.CompletedProcess(args, 1, '', 'Usage of npiperelay.exe:')
            return subprocess.CompletedProcess(args, 0, 'version', '')

        with patch.object(setup, 'run', probe), patch.object(setup.os, 'geteuid', return_value=1000), \
                patch.object(setup.shutil, 'which', return_value='/fixture'), \
                patch.object(Path, 'read_text', return_value='Microsoft WSL'):
            with self.assertRaisesRegex(RuntimeError, 'Apply the updated tools.dsc.yaml'):
                setup.preflight(self.windows)

    def test_malformed_marker_is_rejected(self):
        path = self.home / '.profile'
        path.write_text(setup.BEGIN + '\ncustom\n')
        with self.assertRaisesRegex(RuntimeError, 'Malformed'):
            setup.desired_files(self.home, self.windows)


class LineEndingTests(unittest.TestCase):
    def test_repair_only_selected_tracked_regular_files_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            for name in ('hello world.sh', 'justfile', 'secrets.enc', 'notes.md', 'binary.sh'):
                (root / name).write_bytes(b'line\r\n' if name != 'binary.sh' else b'\0binary\r\n')
            (root / 'external').write_bytes(b'external\r\n')
            (root / 'link.sh').symlink_to(root / 'external')
            subprocess.run(['git', '-C', str(root), 'add', '.'], check=True)
            (root / 'untracked.sh').write_bytes(b'keep\r\n')
            cmd = ['python3', str(ROOT / 'scripts/fix-line-endings.py'), str(root)]
            self.assertEqual(subprocess.run(cmd + ['--check'], capture_output=True).returncode, 1)
            self.assertEqual((root / 'hello world.sh').read_bytes(), b'line\r\n')
            subprocess.run(cmd, check=True, capture_output=True)
            self.assertEqual((root / 'hello world.sh').read_bytes(), b'line\n')
            for name in ('secrets.enc', 'notes.md'):
                self.assertEqual((root / name).read_bytes(), b'line\r\n')
            self.assertEqual((root / 'external').read_bytes(), b'external\r\n')
            self.assertEqual((root / 'binary.sh').read_bytes(), b'\0binary\r\n')
            self.assertEqual((root / 'untracked.sh').read_bytes(), b'keep\r\n')
            self.assertEqual(subprocess.run(cmd + ['--check'], capture_output=True).returncode, 0)
            self.assertEqual(subprocess.check_output(cmd), b'')


if __name__ == '__main__':
    unittest.main()
