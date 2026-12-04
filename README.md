# win-tools

Declarative installer for a fixed set of Windows CLI tools, built on [DSC v3](https://github.com/PowerShell/DSC). Drops binaries into `%USERPROFILE%\.local\bin` and ensures that directory is on the user `Path`.

## Tools installed

- [ripgrep](https://github.com/BurntSushi/ripgrep) (`rg`)
- [fd](https://github.com/sharkdp/fd)
- [fzf](https://github.com/junegunn/fzf)
- [just](https://github.com/casey/just)
- [uv](https://github.com/astral-sh/uv) (`uv`, `uvx`)
- [gh](https://github.com/cli/cli) — GitHub CLI
- [1Password CLI](https://www.1password.dev/cli/) (`op`)
- [npiperelay](https://github.com/albertony/npiperelay) — maintained Windows named-pipe relay
- [rustup-init](https://rustup.rs/)
- [dprint](https://github.com/dprint/dprint) (+ markdown plugin)
- [beads](https://github.com/gastownhall/beads) (`bd`)
- [RTK](https://github.com/rtk-ai/rtk#installation) (`rtk`) — reduces CLI output for AI agents
- [claude-code](https://claude.ai/install.ps1)

## Prerequisites

- PowerShell 7.2+
- `dsc.exe` (DSC v3) on `PATH` — grab a release from [PowerShell/DSC](https://github.com/PowerShell/DSC/releases)

Optionally set `$env:GITHUB_TOKEN` before running to bump the GitHub API rate limit from 60/hr to 5000/hr. With the current config (all tools use direct release-download URLs), this is rarely needed.

## Usage

```powershell
# Install / update everything to the pinned versions
./install.ps1                # default action = set
./install.ps1 -Action set

# Check current state vs desired state (no changes)
./install.ps1 -Action test

# Read current state of each resource
./install.ps1 -Action get
```

Every run prints `SUCCESS` or `FAIL`, its log location, and a final-state table. `set` and `get` show each resource's status, installed and desired versions, and file/plugin/PATH state; `test` shows whether each resource matches its desired state. Missing files, version mismatches, and unreadable versions are called out separately from whether DSC completed successfully. Failed runs show any reported final state as partial; unreported state is unavailable. DSC's trace output and full result JSON are saved in a timestamped log under `logs/` (ignored by Git).

The log records each resource's `Get`, `Test`, and `Set` calls, the tool name and pinned version/URL, installation stages, errors with PowerShell stack traces, DSC output, and DSC's exit code. Resource logging works inside the PowerShell adapter's child processes.

```powershell
# More detailed DSC tracing, with a chosen log path (appends if it exists)
./install.ps1 -TraceLevel debug -LogPath ./logs/debug.log

# Stream DSC diagnostics to the terminal as well
./install.ps1 -TraceLevel debug -Verbose

# Return DSC JSON for scripts, without the terminal summary
./install.ps1 -Action get -OutputFormat json | ConvertFrom-Json

# Find the resource and stage that failed in the latest default log
$log = Get-ChildItem ./logs/install-*.log | Sort-Object LastWriteTime | Select-Object -Last 1
Select-String -LiteralPath $log.FullName -Pattern 'FAILED|download|extract|locate/copy'
```

Failures include the resource name and stage in the terminal, for example `WinTools/DirectArchive Name='fzf' ... Set Stage='download https://...' failed: ... 404 (Not Found)`. The wrapper preserves DSC's nonzero exit code. A successful `test` command can still report resources that need attention; its exit code describes DSC execution, while the table describes the resource state. Invalid/missing result JSON or a result with `hadErrors: true` is treated as a failure even if DSC exits zero. `-TraceLevel trace` enables the most detailed DSC diagnostics in the log. Logs remain on disk until you remove them.

Offline logging integration checks (requires DSC and PowerShell 7.2+): `pwsh -NoProfile -File ./tests/Logging.Tests.ps1`. These use a temporary module copy with simulated downloads; they do not install real tools.

Offline output checks: `pwsh -NoProfile -File ./tests/Output.Tests.ps1`. These cover final-state summaries, version/PATH drift, clean JSON output, failure exit codes, and appended logs using a native DSC command fixture.

Offline dprint regression checks: `pwsh -NoProfile -File ./tests/DprintPlugin.Tests.ps1`. These verify native stderr handling, exit codes, and recognition of npm and legacy plugin entries through the DSC adapter with a temporary command fixture.

## Adding or updating a tool

Run `./check-updates.ps1 -DryRun` to check GitHub releases without changing the playbook. Run `./check-updates.ps1` to update pins, review `git diff -- tools.dsc.yaml`, then run `./install.ps1` to install them. The checker verifies that every expected asset for a repository exists in its latest release before changing that repository's pins. Missing or renamed assets are reported as `BLOCKED` and require review; it never guesses a replacement platform or asset. This also detects missing assets when the pinned tag already matches the latest release.

The checker's exit codes are `0` for up to date, `1` for updates available/applied, and `2` for blocked assets or API errors. Other repositories with valid assets can still be updated when one is blocked. Non-GitHub sources are skipped. Offline regression checks: `pwsh -NoProfile -File ./tests/CheckUpdates.Tests.ps1`.

Tools are pinned to specific release-download URLs in [`tools.dsc.yaml`](tools.dsc.yaml). To bump a version, edit both `Url` and `Version` on the resource — the next `set` will re-install because `Test()` compares the pinned `Version` against `<binary> --version`.

See [CLAUDE.md](CLAUDE.md) for architecture details and the full set of resource types available in the `WinTools` module.

## WSL: Windows 1Password with native Linux tools

Run `./install.ps1` in Windows first. It installs `op.exe` and the maintained
npiperelay fork in `%USERPROFILE%/.local/bin`; the pinned relay supports bounded
retries when concurrent SSH requests find the Windows pipe busy. `DirectArchive`
accepts `VersionArgs` (default `--version`); npiperelay uses `-h` for its version.

In Windows 1Password, enable the SSH agent, Windows Hello, and **Settings →
Developer → Integrate with 1Password CLI**. Follow the
[desktop integration instructions](https://www.1password.dev/cli/app-integration).
The desktop app remains responsible for authorization and private keys.

Inside each WSL distribution, enable systemd in `/etc/wsl.conf` if it is not
already enabled (`[boot]` with `systemd=true`), then restart WSL from Windows.
For Ubuntu, install the Linux prerequisites:

```bash
sudo apt-get install python3 socat openssh-client
```

Run as your normal WSL user from this checkout:

```bash
python3 setup-wsl.py --check  # exit 0: configured, 1: drift, 2: prerequisite/error
python3 setup-wsl.py          # configure this Linux account; safe to repeat
```

The Python entry point accepts CRLF even in an existing Windows checkout. It
detects the Windows user profile through PowerShell and `wslpath`; if Windows
executables are absent from WSL's PATH, supply an explicit Linux path:

```bash
python3 setup-wsl.py --windows-bin '/mnt/c/Users/Your Name/.local/bin'
```

Setup installs an `op` wrapper with an absolute Windows executable path,
`1password-agent.socket` and its per-connection service under
`~/.config/systemd/user`, and a relay wrapper under `~/.local/libexec/win-tools`.
The socket is `~/.ssh/agent.sock`, mode `0600`, enabled for subsequent logins.
Systemd launches the relay on demand; shell startup creates no background
processes. The shell environment supplies `SSH_AUTH_SOCK` and `~/.local/bin` in
Bash/Zsh, and a managed SSH config block supplies `IdentityAgent` even when
shell startup files are skipped. Linux Git and Ansible can use `/usr/bin/ssh`.

Existing shell and SSH configuration is preserved outside marked blocks. Changed
files are backed up under `~/.local/state/win-tools/backup-*`; the backup also
lists newly created files. Setup owns `~/.local/bin/op`,
`~/.ssh/agent-bridge.sh`, the two unit files, and the win-tools environment/relay
files. The old `agent-bridge.sh` hook becomes a process-free compatibility hook.
Symlinked destination files require managing their targets explicitly. If an old
listener owns `agent.sock` without the managed systemd socket active, setup stops
with instructions: retire that listener and remove its stale socket first.

Remove old `ssh=ssh.exe` / `ssh-add=ssh-add.exe` aliases or Git `core.sshCommand`
overrides if you previously chose Windows SSH. Setup does not replace arbitrary
custom aliases or Git configuration. It does not copy host-key records: verify
new SSH hosts normally, or explicitly transfer already trusted public records.

Open a new WSL shell and verify:

```bash
command -v op ssh git
op --version
op vault list >/dev/null     # metadata only; may prompt in Windows
/usr/bin/ssh-add -l          # public fingerprints only
systemctl --user status 1password-agent.socket
python3 setup-wsl.py --check
```

`op whoami` can report “not signed in” until a normal CLI command initiates
desktop authorization in that session. For bridge errors, inspect
`journalctl --user -u '1password-agent@*'`. To stop the integration, run
`systemctl --user disable --now 1password-agent.socket` and restore the backed-up
files/remove the managed blocks and newly created files.

### Line endings and virtual environments on Windows drives

This repository's `.gitattributes` and `.editorconfig` request LF endings. For
an existing checkout of any project, the repair helper fixes tracked shell
scripts, `justfile`, `.gitattributes`, and `.editorconfig` without executing them:

```bash
python3 scripts/fix-line-endings.py ../home-ansible --check
python3 scripts/fix-line-endings.py ../home-ansible
```

It skips symlinks and binary files and does not change the Git index, private
keys, or encrypted vaults. Add matching LF attributes to the target repository
to preserve the result on future checkouts; an editor that ignores EditorConfig
can still reintroduce CRLF.

For projects on `/mnt/c` or `/mnt/d` whose filesystem cannot support virtualenv
permissions, keep the environment in the Linux filesystem. Set this per project,
using a distinct name for each project, rather than globally for every `uv` run:

```bash
UV_PROJECT_ENVIRONMENT="$HOME/.venvs/home-ansible" uv sync
UV_PROJECT_ENVIRONMENT="$HOME/.venvs/home-ansible" just apply
```

The apply example is user-operated and may read that project's vault and deploy
infrastructure. The WSL installer performs neither operation.

Offline checks: `python3 -m unittest discover -s tests -p 'test_*.py'` and
`pwsh -NoProfile -File ./tests/VersionArgs.Tests.ps1`.
