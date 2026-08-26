"""MCP server tests.

Fully offline, like the rest of the suite: a throwaway config with one local job, the
`echo` model or an explicitly registered fake generator, and a fake delivery backend that
records instead of sending. Nothing here can reach a model API or an inbox.

The tool bodies are plain functions, so most of this tests them directly. The last test
is the only one that starts a process: it runs `agentmailkit mcp` over real stdio and asks
a real MCP client for `tools/list`, because "the four tools are registered on the object"
and "a client can actually see them" are different claims.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from agentmailkit import mcp_server, plugins

_REPO = Path(__file__).resolve().parents[1]
_TOOL_NAMES = {"list_jobs", "run_job", "preview_job", "list_plugins"}


@pytest.fixture
def sent():
    """A delivery backend that records instead of sending, registered as `testsink`."""
    log = []

    @plugins.delivery("testsink")
    def _sink(ctx, subject, body, to):
        log.append({"subject": subject, "to": to, "chars": len(body)})
        return {"backend": "testsink"}

    return log


@pytest.fixture
def cfg_path(tmp_path: Path, monkeypatch) -> str:
    """A temp project: agentmailkit.json plus one job reading only local files."""
    # The server writes AGENTMAILKIT_CONFIG when handed a path, exactly as the CLI does.
    # monkeypatch.delenv keeps that out of the ambient environment for other tests.
    monkeypatch.delenv("AGENTMAILKIT_CONFIG", raising=False)
    (tmp_path / "README.md").write_text("# sample\n\nreal local content.\n", encoding="utf-8")
    jobs = tmp_path / "jobs"
    (jobs / "prompts").mkdir(parents=True)
    (jobs / "probe.json").write_text(json.dumps({
        "id": "probe",
        "schedule": "0 7 * * *",
        "prompt": "Digest for {date}.\n\n{readme}\n",
        "model": "echo",
        "sources": ["readme=file:README.md"],
        "gates": ["nonempty", "min_length:20"],
        "render": "warm",
        "delivery": "testsink",
        "subject": "Probe - {date}",
    }), encoding="utf-8")
    config = tmp_path / "agentmailkit.json"
    config.write_text(json.dumps({
        "root": ".", "jobs_dir": "jobs", "out_dir": "out",
        "default_to": "nobody@example.com", "default_model": "echo",
    }), encoding="utf-8")
    return str(config)


def _edit_job(cfg_path: str, **fields) -> None:
    path = Path(cfg_path).parent / "jobs" / "probe.json"
    spec = json.loads(path.read_text(encoding="utf-8"))
    spec.update(fields)
    path.write_text(json.dumps(spec), encoding="utf-8")


def test_list_jobs_reports_schedule_sources_and_target(cfg_path):
    rows = mcp_server.list_jobs(cfg_path)
    probe = next(r for r in rows if r["id"] == "probe")
    assert probe["schedule"] == "0 7 * * *"
    assert probe["sources"] == ["readme=file:README.md"]
    assert probe["delivery"] == {"backend": "testsink", "to": "nobody@example.com"}


def test_run_job_defaults_to_dry_run_and_cannot_send(cfg_path, sent):
    receipt = mcp_server.run_job("probe", config_path=cfg_path)
    assert receipt["dry_run"] is True
    assert receipt["delivery"]["sent"] is False
    assert receipt["delivery"]["reason"] == "dry-run"
    assert sent == [], "a default run_job reached a delivery backend"


def test_run_job_sends_only_when_dry_run_is_explicitly_false(cfg_path, sent):
    receipt = mcp_server.run_job("probe", dry_run=False, config_path=cfg_path)
    assert receipt["delivery"]["sent"] is True
    assert len(sent) == 1
    assert sent[0]["to"] == "nobody@example.com"


def test_the_generator_is_a_fake_so_no_test_here_can_call_a_model_api(cfg_path, sent):
    """Proves the pipeline routes through the job's named model backend, not a real API."""
    calls = []

    @plugins.model("fakegen")
    def _fake(ctx, prompt):
        calls.append(len(prompt))
        return "Generated body long enough to clear the min_length gate."

    _edit_job(cfg_path, model="fakegen")
    receipt = mcp_server.run_job("probe", dry_run=False, config_path=cfg_path)
    assert calls, "the fake generator was never reached"
    assert receipt["delivery"]["sent"] is True


def test_run_job_on_an_unknown_id_raises_with_the_available_ids(cfg_path):
    with pytest.raises(ValueError) as exc:
        mcp_server.run_job("does-not-exist", config_path=cfg_path)
    assert "probe" in str(exc.value)


def test_preview_job_renders_to_a_file_and_reports_not_sent(cfg_path, sent):
    out = mcp_server.preview_job("probe", config_path=cfg_path)
    assert out["sent"] is False
    assert out["chars"] > 0
    assert Path(out["path"]).is_file()
    assert "mcp-preview" in out["path"]
    assert out["body"].lstrip().startswith("<")
    # The job asks for testsink; the preview path rewrote delivery to `file` anyway.
    assert sent == [], "preview_job reached a delivery backend"
    assert out["would_deliver_to"]["backend"] == "testsink"


def test_preview_job_cannot_send_even_when_the_job_asks_for_gmail(cfg_path, sent):
    _edit_job(cfg_path, delivery="gmail")
    out = mcp_server.preview_job("probe", config_path=cfg_path)
    assert out["sent"] is False
    assert Path(out["path"]).is_file()
    assert out["would_deliver_to"]["backend"] == "gmail"


def test_list_plugins_filters_by_kind(cfg_path):
    every = mcp_server.list_plugins()
    assert {"source", "model", "gate", "delivery", "render", "post"} == set(every)
    assert "echo" in every["model"]
    only = mcp_server.list_plugins(kind="delivery")
    assert set(only) == {"delivery"}
    assert "gmail" in only["delivery"]
    with pytest.raises(ValueError):
        mcp_server.list_plugins(kind="nonsense")


def test_build_server_registers_exactly_the_four_tools(cfg_path):
    pytest.importorskip("mcp", reason="needs pip install 'agentmailkit[mcp]'")
    server = mcp_server.build_server(cfg_path)
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert names == _TOOL_NAMES


def test_stdio_client_sees_the_four_tools(cfg_path):
    """End to end over a real pipe: spawn the server, speak MCP, read tools/list."""
    pytest.importorskip("mcp", reason="needs pip install 'agentmailkit[mcp]'")
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    env = dict(os.environ)
    env["AGENTMAILKIT_CONFIG"] = cfg_path
    env["PYTHONPATH"] = str(_REPO / "src") + os.pathsep + env.get("PYTHONPATH", "")
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "agentmailkit.cli", "-C", cfg_path, "mcp"],
        env=env,
        cwd=str(Path(cfg_path).parent),
    )

    async def go():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.list_tools()
                return {t.name: (t.description or "") for t in result.tools}

    tools = asyncio.run(asyncio.wait_for(go(), timeout=90))
    assert _TOOL_NAMES == set(tools)
    # The one thing a caller must not have to discover by accident.
    assert "dry_run=false" in tools["run_job"]
