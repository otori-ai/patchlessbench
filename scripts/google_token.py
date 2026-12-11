#!/usr/bin/env python3
"""Keep a Google Cloud access token from your own sign-in current for a task's metadata service.

A task prepared with `--vertex-tokens FOLDER` runs a Compute Engine style metadata service beside the agent. It
serves the access token in FOLDER/token.json, so that Gemini CLI on Vertex AI signs in as you without any
credentials file in the agent's container. This script writes that file from your Application Default Credentials
(`gcloud auth application-default login`), asking gcloud for a new token before the last one runs out. The token
is never printed; the file is readable by you alone and is replaced in one step. The folder is deleted when the
script stops, so keep it out of the jobs folder.

    python3 scripts/google_token.py check                        is gcloud installed and signed in?
    python3 scripts/google_token.py write FOLDER                 write one token (before prepare.sh)
    python3 scripts/google_token.py run FOLDER -- COMMAND...     keep it current while COMMAND runs
    python3 scripts/google_token.py keep FOLDER --while PID      keep it current while process PID runs

The project is GOOGLE_CLOUD_PROJECT (or --project). `run` starts COMMAND without GOOGLE_APPLICATION_CREDENTIALS and
without the Gemini and Google API key variables, so that Harbor passes none of them to the agent: the agent then
signs in through the metadata service alone.
"""

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

# gcloud gives a new token each time it is asked, valid for an hour. The file claims less than that, and a new one is
# written when the claimed time has REFRESH_BEFORE seconds left: clients ask the metadata service again before then.
CLAIMED_SECONDS = 45 * 60
REFRESH_BEFORE = 15 * 60
POLL_SECONDS = 5
RETRY_SECONDS = 60
UNSET_FOR_RUN = ("GOOGLE_APPLICATION_CREDENTIALS", "GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENERATIVE_AI_API_KEY")
COMMAND = ["gcloud", "auth", "application-default", "print-access-token"]


class TokenError(RuntimeError):
    pass


def access_token():
    """A new access token from gcloud's Application Default Credentials; gcloud's own message if it gives none."""
    if shutil.which("gcloud") is None:
        raise TokenError("gcloud is not installed: install the Google Cloud CLI (https://cloud.google.com/sdk/docs/install), "
                         "then run gcloud auth application-default login")
    try:
        done = subprocess.run(COMMAND, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise TokenError(f"gcloud gave no access token ({error.__class__.__name__})") from None
    token = done.stdout.strip()
    if done.returncode or not token or any(c.isspace() for c in token):
        # gcloud writes its reason to stderr; the token, when there is one, goes to stdout only.
        reason = " ".join(done.stderr.split())[-400:] or f"exit status {done.returncode}"
        raise TokenError("gcloud gave no access token for your Application Default Credentials. Sign in with "
                         f"gcloud auth application-default login, then try again. gcloud said: {reason}")
    return token


def project_of(given):
    project = (given or os.environ.get("GOOGLE_CLOUD_PROJECT") or "").strip()
    if not project:
        raise TokenError("no Google Cloud project: set GOOGLE_CLOUD_PROJECT (or give --project)")
    return project


class Feed:
    def __init__(self, folder, project, clock=time.time, fetch=access_token):
        self.folder, self.project, self.clock, self.fetch = Path(folder), project, clock, fetch
        if not self.folder.is_absolute():
            self.folder = Path.cwd() / self.folder
        self.expires_at = 0.0
        self.stopped = threading.Event()

    @property
    def path(self):
        return self.folder / "token.json"

    def write(self):
        token = self.fetch()
        expires_at = self.clock() + CLAIMED_SECONDS
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.folder, 0o700)
        staged = self.folder / ".token.json"
        handle = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(handle, "w") as out:
            json.dump({"access_token": token, "expires_at": expires_at, "project": self.project, "email": "default"},
                      out)
        os.replace(staged, self.path)
        self.expires_at = expires_at

    def due(self):
        return self.expires_at - self.clock() < REFRESH_BEFORE

    def refresh_while(self, alive):
        """Write a new token whenever one is due, until `alive()` is false or stop() is called."""
        retry_at = 0.0
        while alive() and not self.stopped.wait(POLL_SECONDS):
            if self.due() and self.clock() >= retry_at:
                try:
                    self.write()
                except (TokenError, OSError) as error:
                    retry_at = self.clock() + RETRY_SECONDS
                    print(f"google_token: {error}; trying again in {RETRY_SECONDS} seconds", file=sys.stderr)

    def stop(self):
        self.stopped.set()

    def remove(self):
        shutil.rmtree(self.folder, ignore_errors=True)


def process_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(prog="google_token.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("check", help="check that gcloud gives an access token")
    for name, text in (("write", "write one token into FOLDER/token.json"),
                       ("run", "keep FOLDER/token.json current while COMMAND runs, then delete FOLDER"),
                       ("keep", "keep FOLDER/token.json current while process PID runs, then delete FOLDER")):
        one = sub.add_parser(name, help=text)
        one.add_argument("folder", type=Path)
        one.add_argument("--project", help="the Google Cloud project (default: GOOGLE_CLOUD_PROJECT)")
        if name == "keep":
            one.add_argument("--while", dest="pid", type=int, required=True)
        if name == "run":
            one.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    try:
        if args.action == "check":
            access_token()
            return 0
        feed = Feed(args.folder, project_of(args.project))
        if args.action == "write":
            feed.write()
            return 0
        if args.action == "keep":
            def stop(*_):
                feed.stop()
            signal.signal(signal.SIGTERM, stop)
            signal.signal(signal.SIGINT, stop)
            signal.signal(signal.SIGHUP, stop)
            try:
                if feed.path.is_file():
                    feed.expires_at = feed.path.stat().st_mtime + CLAIMED_SECONDS
                else:
                    feed.write()
                feed.refresh_while(lambda: process_alive(args.pid))
            finally:
                feed.remove()
            return 0
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        if not command:
            parser.error("run needs a command after --")
        feed.write()
        environment = {name: value for name, value in os.environ.items() if name not in UNSET_FOR_RUN}
        try:
            child = subprocess.Popen(command, env=environment)
        except OSError as error:
            feed.remove()
            raise TokenError(f"cannot start {command[0]}: {error}") from None

        def forward(number, _frame):
            child.send_signal(number)
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(number, forward)
        refresher = threading.Thread(target=feed.refresh_while, args=(lambda: child.poll() is None,), daemon=True)
        refresher.start()
        try:
            status = child.wait()
        finally:
            feed.stop()
            refresher.join(timeout=10)
            feed.remove()
        return status if status >= 0 else 128 - status
    except TokenError as error:
        print(f"google_token: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
