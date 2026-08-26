"""MCP server - drive agentmailkit from Claude Code, Codex, or any MCP client.

`agentmailkit mcp` speaks the Model Context Protocol over stdio and exposes four
tools: `list_jobs`, `run_job`, `preview_job`, `list_plugins`. It is a thin shell over
the same code paths the CLI uses, so an agent driving the tool and a human driving the
terminal get identical behaviour.

Two invariants this file owns, both enforced in code rather than by convention:

1. **Nothing sends unless the caller says so out loud.** `run_job` takes `dry_run` and
   defaults it to True, so the only way to reach a real inbox through MCP is to pass
   `dry_run=false` explicitly. `preview_job` cannot send at all: it goes through the
   quickstart preview path, which rewrites delivery to the `file` backend before the
   pipeline ever runs.
2. **Nothing pollutes the stdio transport.** A stdio MCP server's stdout *is* the
   JSON-RPC channel, and agentmailkit has backends that print (the `stdout` delivery
   backend, for one). Every tool body runs with stdout redirected to stderr, so a job
   that prints cannot corrupt the protocol stream.

The SDK renamed `FastMCP` to `MCPServer` in mcp 2.0. Both are the same object with the
same `@server.tool()` decorator and `.run("stdio")`, so `_server_class()` picks whichever
is installed rather than pinning the ecosystem to one major version.
"""
from __future__ import annotations

import contextlib
import dataclasses
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__, plugins
from . import config as _config

# The bundled-jobs fallback rule (user's ./jobs, else the five shipped examples, with
# prompts_dir moved to match) lives in one place. Importing it keeps MCP and CLI from
# ever disagreeing about which jobs exist.
from .cli import _jobs as _resolve_jobs
from .quickstart import _preview_job
from .runner import run as _run_pipeline
from .spec import Job

_PLUGIN_KINDS = ("source", "model", "gate", "delivery", "render", "post")

_MISSING_SDK = (
    "the MCP server needs the Model Context Protocol SDK: "
    "pip install 'agentmailkit[mcp]' (requires Python 3.10 or newer)"
)

# Rendered digests are full HTML pages; a whole theme can run tens of thousands of
# characters. Preview bodies are truncated so one tool call cannot flood an agent's
# context, and the receipt says so rather than quietly lying about what it returned.
_PREVIEW_BODY_LIMIT = 20000


def _server_class():
    """`MCPServer` (mcp >= 2) or `FastMCP` (mcp 1.x) - same API under two names."""
    try:
        from mcp.server.mcpserver import MCPServer
        return MCPServer
    except ModuleNotFoundError:
        pass
    try:
        from mcp.server.fastmcp import FastMCP
        return FastMCP
    except ModuleNotFoundError as exc:  # no SDK at all
        raise RuntimeError(_MISSING_SDK) from exc


@contextlib.contextmanager
def _quiet():
    """Anything a plugin prints goes to stderr, never into the JSON-RPC stream."""
    with contextlib.redirect_stdout(sys.stderr):
        yield


def _load_config(config_path: Optional[str]):
    """Config discovery, identical to the CLI's: explicit path, else the search rules."""
    if not config_path:
        return _config.load()
    path = Path(config_path).expanduser()
    # config.load() honours AGENTMAILKIT_CONFIG first; the CLI sets it the same way, so
    # a job's own re-entrant config lookups resolve to the file the caller named.
    os.environ[_config.CONFIG_ENV] = str(path)
    return _config.load(path.parent)


def _lookup(config_path: Optional[str], job_id: str):
    """(job, cfg) for one id. Re-reads config and jobs per call so edits on disk land
    without restarting the server."""
    cfg = _load_config(config_path)
    jobs, cfg = _resolve_jobs(cfg)
    job = jobs.get(job_id)
    if job is None:
        raise ValueError(
            f"no job {job_id!r}; available: {', '.join(sorted(jobs)) or '(none)'}")
    return job, cfg


def _target(job: Job, cfg) -> Dict[str, str]:
    return {"backend": job.delivery, "to": job.to or cfg.default_to or ""}


# --- tool bodies -------------------------------------------------------------------
# Plain functions taking an explicit config path, so the pipeline logic is testable
# without a transport, an event loop, or the SDK installed. `build_server` wraps each
# one in a zero-config signature for the MCP client.


def list_jobs(config_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with _quiet():
        cfg = _load_config(config_path)
        jobs, cfg = _resolve_jobs(cfg)
        return [
            {
                "id": job.id,
                "schedule": job.schedule,
                "sources": list(job.sources),
                "delivery": _target(job, cfg),
                "render": job.render,
                "model": job.model,
                "status": job.status,
            }
            for job in jobs.values()
        ]


def run_job(job_id: str, dry_run: bool = True,
            config_path: Optional[str] = None) -> Dict[str, Any]:
    with _quiet():
        job, cfg = _lookup(config_path, job_id)
        return _run_pipeline(job, cfg, dry_run=bool(dry_run))


def preview_job(job_id: str, model: Optional[str] = None,
                config_path: Optional[str] = None) -> Dict[str, Any]:
    with _quiet():
        job, cfg = _lookup(config_path, job_id)
        out_dir = Path(cfg.out_dir) / "mcp-preview"
        preview_cfg = dataclasses.replace(cfg, out_dir=out_dir)
        # _preview_job forces file delivery and drops dedup and post-hooks.
        # `model or job.model` keeps the job's own backend by default; pass
        # model="echo" for an offline, key-free structural preview.
        receipt = _run_pipeline(
            _preview_job(job, model or job.model), preview_cfg, dry_run=False)
        delivery = receipt.get("delivery", {})
        path = delivery.get("result", {}).get("path", "")
        body = Path(path).read_text(encoding="utf-8") if path else ""
        return {
            "job": job.id,
            "subject": delivery.get("subject", job.id),
            "theme": job.render or "",
            "path": path,
            "chars": len(body),
            "truncated": len(body) > _PREVIEW_BODY_LIMIT,
            "body": body[:_PREVIEW_BODY_LIMIT],
            "sent": False,
            "would_deliver_to": _target(job, cfg),
        }


def list_plugins(kind: Optional[str] = None) -> Dict[str, List[str]]:
    with _quiet():
        plugins.load_builtins()
        if kind:
            if kind not in _PLUGIN_KINDS:
                raise ValueError(
                    f"no plugin kind {kind!r}; have: {', '.join(_PLUGIN_KINDS)}")
            kinds = (kind,)
        else:
            kinds = _PLUGIN_KINDS
        return {k: plugins.registered(k) for k in kinds}


# Bound before `build_server` shadows these names with its zero-config wrappers.
_LIST_JOBS, _RUN_JOB, _PREVIEW_JOB, _LIST_PLUGINS = (
    list_jobs, run_job, preview_job, list_plugins)


def build_server(config_path: Optional[str] = None):
    """The configured MCP server, tools registered, not yet running."""
    server = _server_class()(
        name="agentmailkit",
        instructions=(
            "agentmailkit runs scheduled, LLM-written email digests locally. "
            "Inspect jobs with list_jobs, see what one would produce with preview_job, "
            "and execute one with run_job. run_job only sends real email when it is "
            "called with dry_run=false."
        ),
    )

    @server.tool()
    def list_jobs() -> List[Dict[str, Any]]:
        """List every configured job; takes no arguments and returns one object per job with id, schedule, sources, delivery, render, model and status."""
        return _LIST_JOBS(config_path)

    @server.tool()
    def run_job(job_id: str, dry_run: bool = True) -> Dict[str, Any]:
        """Run the job named by job_id through the real pipeline and return its run receipt; dry_run defaults to true and stops before delivery, while dry_run=false SENDS REAL EMAIL from the configured inbox."""
        return _RUN_JOB(job_id, dry_run, config_path)

    @server.tool()
    def preview_job(job_id: str, model: Optional[str] = None) -> Dict[str, Any]:
        """Render what the job named by job_id would email, optionally overriding its model (pass model="echo" for an offline preview), and return subject, path, chars, truncated, body and would_deliver_to; this path writes to a local file and can never send."""
        return _PREVIEW_JOB(job_id, model, config_path)

    @server.tool()
    def list_plugins(kind: Optional[str] = None) -> Dict[str, List[str]]:
        """List the registered plugin names grouped by kind, optionally narrowed to one kind out of source, model, gate, delivery, render or post."""
        return _LIST_PLUGINS(kind)

    return server


def serve(config_path: Optional[str] = None, transport: str = "stdio") -> None:
    """Run the MCP server. Blocks until the client disconnects."""
    build_server(config_path).run(transport)


__all__ = ["build_server", "serve", "list_jobs", "run_job", "preview_job",
           "list_plugins", "__version__"]
