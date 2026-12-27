"""Pear signs its tokens with a key that can change whenever it restarts. An old token is turned away only after the
connection has opened, which used to look like Pear dropping out: the agent came back with the same token, forever."""
import asyncio

import httpx
import websockets
from rig import free_port, wait_for

from jukebox_agent.players.pear import PearPlayer


async def test_an_old_token_is_swapped_for_a_new_one(tmp_path):
    (tmp_path / "pear_token.txt").write_text("old")
    port, asked, seen = free_port(), [], []

    async def pear(ws):
        token = ws.request.path.partition("token=")[2]
        seen.append(token)
        if token != "new":
            await ws.close(1008, "Unauthorized")
            return
        await ws.wait_closed()

    def auth(r):
        asked.append(r.url.path)
        return httpx.Response(200, json={"accessToken": "new"})

    async def emit(_):
        pass

    p = PearPlayer(f"http://127.0.0.1:{port}", state_dir=tmp_path)
    p.http = httpx.AsyncClient(base_url=p.base, transport=httpx.MockTransport(auth))
    async with websockets.serve(pear, "127.0.0.1", port):
        run = asyncio.create_task(p.run(emit))
        try:
            await wait_for(lambda: "new" in seen, timeout=6, msg="a new token")
            await asyncio.sleep(0.2)
            assert p.connected and seen == ["old", "new"] and asked == ["/auth/party-jukebox-agent"]
            assert (tmp_path / "pear_token.txt").read_text() == "new"
        finally:
            run.cancel()
