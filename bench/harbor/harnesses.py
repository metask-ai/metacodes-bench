from __future__ import annotations

from pathlib import Path
import shlex
from typing import Any, Mapping, Optional, Tuple

from harbor.agents.installed.claude_code import ClaudeCode
from harbor.agents.installed.codex import Codex
from harbor.agents.installed.pi import Pi
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

from bench.harbor import command as cmd
from bench.harbor import harness_install
from bench.harbor.bench.prices import compute_cost
from bench.harbor.metacodes_agent import ensure_ca_bundle, prepare_alpine_apk, trust_relay
from bench.harbor.profiling import TRUST_BUNDLE


RELAY_OPTIONS = ("metrics_proxy", "metrics_ca", "model_price")


class RelayRouted:
    harness: str

    @classmethod
    def parse_options(cls, kwargs: Optional[Mapping[str, Any]] = None, env: Optional[Mapping[str, str]] = None) -> Any:
        options = {k: v for k, v in (kwargs or {}).items() if k not in RELAY_OPTIONS}
        if options.get("reasoning_effort"):
            options["reasoning_effort"] = cmd.harness_effort(cls.harness, options["reasoning_effort"])
        return super().parse_options(options, env)  # type: ignore[misc]

    def __init__(
        self,
        logs_dir: Path,
        *args: Any,
        metrics_proxy: Optional[str] = None,
        metrics_ca: Optional[str] = None,
        model_price: Optional[Any] = None,
        reasoning_effort: Optional[str] = None,
        **kwargs: Any,
    ):
        if not metrics_proxy or not metrics_ca:
            raise ValueError(f"{self.harness} runs only through the Bench relay: pass --ak metrics_proxy and metrics_ca")
        self._metrics_ca = Path(metrics_ca)
        self._model_price = cmd.model_prices_config("model", model_price)
        kwargs.pop("base_url", None)
        kwargs["extra_env"] = {**(kwargs.get("extra_env") or {}), "NODE_EXTRA_CA_CERTS": TRUST_BUNDLE,
                               "METHOD": "script"}
        base_url = cmd.relay_base_url(metrics_proxy, Path(logs_dir).parent.name, self.harness)
        effort = cmd.harness_effort(self.harness, reasoning_effort)
        super().__init__(logs_dir, *args, base_url=base_url, reasoning_effort=effort, skip_model_parsing=True, **kwargs)

    def _env_sources(self) -> Tuple[Mapping[str, str], ...]:
        return (self._resolved_env_vars, self._extra_env)

    async def _install_fallback(self, environment: BaseEnvironment) -> None:
        await super().install(environment)

    async def install(self, environment: BaseEnvironment) -> None:
        await prepare_alpine_apk(self, environment)
        await ensure_ca_bundle(self, environment)
        await trust_relay(self, environment, self._metrics_ca)
        spec = harness_install.harness(self.harness, self._version)
        if await harness_install.place(self, environment, spec):
            if not self.mcp_servers and await self.is_requested_version_installed(environment):
                return
            await harness_install.withdraw(self, environment)
        await self._install_fallback(environment)

    def populate_context_post_run(self, context: AgentContext) -> None:
        super().populate_context_post_run(context)
        rate = self._model_price["model"] if self._model_price else None
        context.cost_usd = compute_cost(rate, context.n_input_tokens, context.n_output_tokens, context.n_cache_tokens)


COMPACTION_ENV = {"auto_compact_window": "CLAUDE_CODE_AUTO_COMPACT_WINDOW",
                  "auto_compact_pct": "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"}


class ClaudeCodeHarness(RelayRouted, ClaudeCode):
    harness = "claude-code"

    @classmethod
    def parse_options(cls, kwargs: Optional[Mapping[str, Any]] = None, env: Optional[Mapping[str, str]] = None) -> Any:
        options = {k: v for k, v in (kwargs or {}).items() if k not in COMPACTION_ENV}
        return super().parse_options(options, env)

    def __init__(self, logs_dir: Path, *args: Any, auto_compact_window: Optional[int] = None,
                 auto_compact_pct: Optional[int] = None, **kwargs: Any):
        compaction = {COMPACTION_ENV[name]: str(value) for name, value in
                      (("auto_compact_window", auto_compact_window), ("auto_compact_pct", auto_compact_pct))
                      if value is not None}
        kwargs["extra_env"] = {**(kwargs.get("extra_env") or {}), **compaction}
        super().__init__(logs_dir, *args, **kwargs)

    def _resolve_auth_env(self) -> dict[str, str]:
        env = super()._resolve_auth_env()
        env["ANTHROPIC_AUTH_TOKEN"] = env.get("ANTHROPIC_AUTH_TOKEN") or env.get("ANTHROPIC_API_KEY") or ""
        env["ANTHROPIC_API_KEY"] = ""
        return env


class CodexHarness(RelayRouted, Codex):
    harness = "codex"
    LOCAL_COMPACTION_PROVIDER = "bench_relay"

    def _build_effective_config(self, openai_base_url: Optional[str] = None) -> dict[str, Any]:
        config = super()._build_effective_config(openai_base_url)
        provider_id = config.get("model_provider")
        if provider_id in (None, "openai"):
            provider_id = self.LOCAL_COMPACTION_PROVIDER
            config["model_provider"] = provider_id
            base_url = config.pop("openai_base_url", None) or openai_base_url
            providers = config.setdefault("model_providers", {})
            entry = providers.setdefault(provider_id, {})
            entry.setdefault("name", "Bench Relay")
            if base_url:
                entry["base_url"] = base_url
            entry.setdefault("env_key", "OPENAI_API_KEY")
            entry.setdefault("wire_api", "responses")
            entry.setdefault("capabilities", {})["remote_compaction"] = "unsupported"
        else:
            providers = config.get("model_providers")
            if isinstance(providers, dict) and isinstance(providers.get(provider_id), dict):
                providers[provider_id].setdefault("capabilities", {})["remote_compaction"] = "unsupported"
        return config


class PiHarness(RelayRouted, Pi):
    harness = "pi"

    @classmethod
    def parse_options(cls, kwargs: Optional[Mapping[str, Any]] = None, env: Optional[Mapping[str, str]] = None) -> Any:
        options = {k: v for k, v in (kwargs or {}).items() if k != "max_tokens"}
        return super().parse_options(options, env)

    def __init__(self, logs_dir: Path, *args: Any, max_tokens: Optional[int] = None, **kwargs: Any):
        self._max_tokens = int(max_tokens) if max_tokens is not None else None
        super().__init__(logs_dir, *args, model_api="openai-completions", **kwargs)

    def _build_custom_models_json(self, access: Any, model_id: str) -> Optional[dict]:
        models = super()._build_custom_models_json(access, model_id)
        if models is not None and self._max_tokens is not None:
            for provider in models["providers"].values():
                for model in provider["models"]:
                    model["maxTokens"] = self._max_tokens
        return models

    async def _install_fallback(self, environment: BaseEnvironment) -> None:
        if self.mcp_servers or await self._get_system_package_manager(environment) != "apk":
            await super()._install_fallback(environment)
            return
        if await self.is_requested_version_installed(environment):
            return
        await self.ensure_system_dependencies(environment, ("curl", "nodejs", "npm"))
        version_spec = f"@{self._version}" if self._version else "@latest"
        package_name = self._package_name()
        await self.exec_as_root(
            environment,
            command=f"npm install -g --ignore-scripts {shlex.quote(package_name + version_spec)}",
            env={"NODE_EXTRA_CA_CERTS": TRUST_BUNDLE},
        )
        await self.exec_as_agent(
            environment,
            command=(
                f'[ -e "$HOME/.nvm/nvm.sh" ] || {{ mkdir -p "$HOME/.nvm" && '
                f'echo {shlex.quote(harness_install.NVM_SHIM)} > "$HOME/.nvm/nvm.sh"; }} && '
                ". ~/.nvm/nvm.sh && pi --version"
            ),
        )
