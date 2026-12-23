import pytest
from rig import Rig, wait_for


@pytest.fixture
async def rig(tmp_path):
    r = Rig(tmp_path)
    await r.start_server()
    await r.start_agent()
    await wait_for(lambda: r.party.conductor.ready, msg="agent+player ready")
    yield r
    await r.stop_agent()
    # let the server see the goodbye first: uvicorn's shutdown trips over a socket that is mid-close
    await wait_for(lambda: not r.party.link.connected, msg="server noticed the agent leave")
    await asyncio_settle()
    await r.stop_server()


async def asyncio_settle():
    import asyncio

    await asyncio.sleep(0.05)
