ENV PINNED_CODEX_VERSION=${CODEX_VERSION} \
    PINNED_CLAUDE_VERSION=${CLAUDE_CODE_VERSION} \
    PINNED_OPENCODE_VERSION=${OPENCODE_VERSION} \
    PINNED_AGY_VERSION=${ANTIGRAVITY_VERSION} \
    PINNED_GEMINI_VERSION=${GEMINI_CLI_VERSION}
ENV BASH_ENV=/usr/local/libexec/cli/shell_guard.sh \
    PATH=/usr/local/libexec/cli/bin:${PATH}
COPY --chmod=755 cli_guard.py /usr/local/libexec/cli/cli_guard.py
COPY tools.json /usr/local/libexec/cli/tools.json
COPY shell_guard.sh /usr/local/libexec/cli/shell_guard.sh
RUN --mount=type=tmpfs,target=/root/.codex set -eu; mkdir /usr/local/libexec/cli/bin; \
    for cli in codex claude opencode agy gemini; do \
      command -v "$cli" >/dev/null; \
      original="$(readlink -f "$(command -v "$cli")")"; \
      if [ "$original" = "/usr/local/bin/$cli" ]; then \
        mv "$original" "/usr/local/libexec/cli/$cli.original"; \
        original="/usr/local/libexec/cli/$cli.original"; \
      fi; \
      printf '%s\n' "$original" > "/usr/local/libexec/cli/$cli.path"; \
      rm -f "/usr/local/bin/$cli"; \
      ln -s ../cli_guard.py "/usr/local/libexec/cli/bin/$cli"; \
      ln -s "/usr/local/libexec/cli/bin/$cli" "/usr/local/bin/$cli"; \
      "$cli" --version >/dev/null; \
    done; \
    ln -s cli_guard.py /usr/local/libexec/cli/zcode
