import pytest
import asyncio
from unittest.mock import patch, MagicMock

from src.orchestrator.parser_daemon import ParserDaemon

@pytest.mark.asyncio
async def test_parser_daemon_start_stop():
    daemon = ParserDaemon()
    assert daemon.running is False

    # We will just start it and run a very short task instead of patching create_task
    # to avoid the mock await issue
    async def dummy_run_loop():
        await asyncio.sleep(0.01)

    daemon._run_loop = dummy_run_loop
    await daemon.start()
    assert daemon.running is True

    await daemon.stop()
    assert daemon.running is False
