# Harbor invokes installed agents through noninteractive Bash. Keep the guarded
# entrypoints ahead of SDK installers and per-user PATH changes.
codex() { command /usr/local/libexec/cli/bin/codex "$@"; }
claude() { command /usr/local/libexec/cli/bin/claude "$@"; }
opencode() { command /usr/local/libexec/cli/bin/opencode "$@"; }
agy() { command /usr/local/libexec/cli/bin/agy "$@"; }
gemini() { command /usr/local/libexec/cli/bin/gemini "$@"; }
export -f codex claude opencode agy gemini
