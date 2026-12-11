"""Gemini CLI for Harbor, launched as the published runs launched it.

Harbor's own `gemini-cli` agent installs the CLI from the internet and allows every built-in tool. This one runs
the CLI the agent image already holds, at the version data/agent.json pins, with fixed settings and an admin policy
that denies every tool except the file and shell tools and the task's MCP server; telemetry, updates, skills,
hooks and sub-agents are off. scripts/run.sh selects it for `-a gemini-cli`.

The model name says what pays:
  google/<model>     a Gemini API key: GEMINI_API_KEY (or GOOGLE_API_KEY, GOOGLE_GENERATIVE_AI_API_KEY)
  vertex_ai/<model>  Vertex AI: with GOOGLE_API_KEY, a Vertex AI API key; without it, the user's Google sign-in,
                     served by the task's metadata service (a task prepared with --vertex-tokens), for
                     GOOGLE_CLOUD_PROJECT and GOOGLE_CLOUD_LOCATION
Harbor's --effort sets the thinking level: low or high (unset leaves the CLI's default).

Loaded by Harbor's own Python.
"""

import json
import os
import shlex
import tempfile
from pathlib import Path

from harbor.agents.base import BaseAgent
from harbor.agents.capabilities import AgentCapabilities
from harbor.agents.installed.base import NonZeroAgentExitCodeError

ROOT = Path(__file__).resolve().parents[1]
# The stdio relay to the task's MCP endpoint: in this folder's support/ tree, else in release/ where it is kept.
RELAYS = (ROOT / "support/tools/harbor/mcp_relay.py", ROOT / "release/mcp_relay.py")
OPT = "/opt/harbor-cli"
POLICY = OPT + "/gemini-policy.toml"
CONTAINER_RELAY = OPT + "/mcp_relay.py"
ENDPOINT = "http://env:8000/mcp"
TOOLS = ("read_file", "write_file", "replace", "glob", "grep_search", "list_directory", "run_shell_command")
AUTH = {"api": "gemini-api-key", "vertex": "vertex-ai"}
THINKING = {"low": "LOW", "high": "HIGH"}
API_KEYS = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENERATIVE_AI_API_KEY")
PROVIDERS = ("", "google", "gemini", "vertex_ai")


def pinned_version():
    return json.loads((ROOT / "data/agent.json").read_text())["versions"]["GEMINI_CLI_VERSION"]


def policy(server):
    """Deny every tool, then allow the file and shell tools and the task's MCP server."""
    return ('[[rule]]\ntoolName = "*"\ndecision = "deny"\npriority = 100\n'
            "\n[[rule]]\ntoolName = " + json.dumps(list(TOOLS)) + '\ndecision = "allow"\npriority = 200\n'
            "\n[[rule]]\nmcpName = " + json.dumps(server) + '\ntoolName = "*"\ndecision = "allow"\npriority = 200\n')


def settings(server, bridge, auth, model, reasoning):
    """The CLI's settings.json: the chosen sign-in, only the task's MCP server, nothing else turned on."""
    config = {
        "security": {"auth": {"selectedType": AUTH[auth], "enforcedType": AUTH[auth]},
                     "folderTrust": {"enabled": False}},
        "general": {"enableAutoUpdate": False, "enableAutoUpdateNotification": False},
        "privacy": {"usageStatisticsEnabled": False},
        "telemetry": {"enabled": False},
        "skills": {"enabled": False},
        "hooksConfig": {"enabled": False},
        "experimental": {"enableAgents": False},
        "mcp": {"allowed": [server]},
        "mcpServers": {server: {"command": bridge[0], "args": list(bridge[1:]), "trust": True}},
    }
    if reasoning:
        config["modelConfigs"] = {"overrides": [{"match": {"model": model}, "modelConfig": {
            "generateContentConfig": {"thinkingConfig": {"thinkingLevel": THINKING[reasoning]}}}}]}
    return config


def flags(model, server):
    return ["-m", model, "--admin-policy", POLICY, "--approval-mode", "yolo", "--skip-trust",
            "--allowed-mcp-server-names", server, "--output-format", "stream-json"]


def switched_on(value):
    return (value or "").strip().lower() in ("1", "true", "yes")


def connection(model_name, environ):
    """(auth, model id, the CLI's variables) for `model_name` and the credentials in `environ`."""
    provider, _, model = (model_name or "").rpartition("/")
    if not model:
        raise ValueError("Gemini CLI needs a model: -m google/<model> or -m vertex_ai/<model>")
    if provider not in PROVIDERS:
        raise ValueError(f"Gemini CLI takes -m google/<model> or -m vertex_ai/<model>, not {model_name}")
    if provider == "vertex_ai" or switched_on(environ.get("GOOGLE_GENAI_USE_VERTEXAI")):
        if environ.get("GOOGLE_API_KEY"):
            return "vertex", model, {"GOOGLE_GENAI_USE_VERTEXAI": "true", "GOOGLE_API_KEY": environ["GOOGLE_API_KEY"]}
        missing = [name for name in ("GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION") if not environ.get(name)]
        if missing:
            raise ValueError("Gemini CLI on Vertex AI needs GOOGLE_API_KEY, or " + " and ".join(missing)
                             + " for your Google sign-in")
        return "vertex", model, {"GOOGLE_GENAI_USE_VERTEXAI": "true",
                                 "GOOGLE_CLOUD_PROJECT": environ["GOOGLE_CLOUD_PROJECT"],
                                 "GOOGLE_CLOUD_LOCATION": environ["GOOGLE_CLOUD_LOCATION"]}
    for name in API_KEYS:
        if environ.get(name):
            return "api", model, {"GEMINI_API_KEY": environ[name]}
    raise ValueError("Gemini CLI needs GEMINI_API_KEY for -m google/<model>")


def task_server(servers):
    """The task's one MCP server: Gemini CLI reaches it through the stdio relay."""
    endpoints = [(server.name, server.transport, server.url) for server in servers]
    if len(endpoints) != 1 or endpoints[0][1:] != ("streamable-http", ENDPOINT):
        raise ValueError(f"the task must name one MCP endpoint, at {ENDPOINT}")
    if "_" in endpoints[0][0]:
        raise ValueError("a Gemini CLI MCP server name cannot contain an underscore")
    return endpoints[0][0]


class GeminiCli(BaseAgent):
    capabilities = AgentCapabilities(mcp_servers=True, reasoning_effort=True)

    def __init__(self, *args, version=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.reasoning = kwargs.get("reasoning_effort")
        if self.reasoning is not None and self.reasoning not in THINKING:
            raise ValueError("Gemini CLI takes --effort " + " or ".join(THINKING))
        self.pinned = version or pinned_version()

    @staticmethod
    def name():
        return "gemini-cli"

    def version(self):
        return self.pinned

    def environ(self):
        return {**os.environ, **self._extra_env}

    async def as_root(self, environment, command):
        result = await environment.exec(command, user="root")
        if result.return_code:
            raise RuntimeError(f"a setup command failed in the agent's container (exit {result.return_code})")

    async def setup(self, environment):
        server = task_server(self.mcp_servers)
        self.auth, self.model, _ = connection(self.model_name, self.environ())
        found = (await environment.exec("gemini --version")).stdout or ""
        if found.strip() != self.pinned:
            raise RuntimeError(f"the agent's image has Gemini CLI {found.strip() or 'missing'}, not {self.pinned}")
        if self.auth == "vertex" and not self.environ().get("GOOGLE_API_KEY"):
            served = (await environment.exec("printenv GCE_METADATA_HOST")).stdout or ""
            if not served.strip():
                raise RuntimeError("Vertex AI with your Google sign-in needs the task prepared with --vertex-tokens")
        # The agent starts where the task's image does.
        self.work = (await environment.exec("pwd")).stdout.strip() or "/"
        out = (await environment.exec('printf "%s\\n%s:%s" "$HOME" "$(id -u)" "$(id -g)"')).stdout or ""
        lines = out.strip().splitlines()
        self.home, owner = (lines[0].rstrip("/") or "/", lines[1]) if len(lines) == 2 else ("/root", "0:0")
        await self.as_root(environment, "install -d -m 700 " + shlex.quote(self.home + "/.gemini"))
        await self.as_root(environment, "install -d -m 755 " + OPT)
        with tempfile.TemporaryDirectory(prefix="gemini-cli-") as folder:
            local = Path(folder)
            (local / "settings.json").write_text(json.dumps(
                settings(server, ["python3", CONTAINER_RELAY], self.auth, self.model, self.reasoning)))
            (local / "gemini-policy.toml").write_text(policy(server))
            await environment.upload_file(local / "settings.json", self.home + "/.gemini/settings.json")
            await environment.upload_file(local / "gemini-policy.toml", POLICY)
        await environment.upload_file(next(path for path in RELAYS if path.is_file()), CONTAINER_RELAY)
        await self.as_root(environment, "chown -R %s %s" % (owner, shlex.quote(self.home + "/.gemini")))
        self.flags = flags(self.model, server)

    async def run(self, instruction, environment, context):
        _, _, selected = connection(self.model_name, self.environ())
        command = shlex.join(["gemini", *self.flags, "-p", instruction])
        transcript = shlex.quote(str(self.environment_logs_dir / "gemini-cli.txt"))
        transcript += " 2> " + shlex.quote(str(self.environment_logs_dir / "gemini-cli-stderr.txt"))
        env = {"GEMINI_CLI_HOME": self.home, "HOME": self.home, **selected}
        result = await environment.exec(command + " > " + transcript, cwd=self.work, env=env)
        if result.return_code:
            raise NonZeroAgentExitCodeError(f"Gemini CLI exited with code {result.return_code}")
