import hashlib
import json

import httpx
import pytest
from jukebox_desktop import pear, updates

CONFIG = {"url": "https://music.youtube.com/é", "options": {"tray": True}, "plugins": {"other": {"enabled": True}},
          "__internal__": {"migrations": {"version": "3.12.1"}}}


def write(tmp_path, data):
    f = tmp_path / "config.json"
    f.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return f


def test_only_the_plugin_changes(tmp_path):
    f = write(tmp_path, CONFIG)
    before = f.read_bytes()
    assert not pear.read_api(f).ready
    pear.configure(f)
    after = json.loads(f.read_text(encoding="utf-8"))
    api = after["plugins"].pop("api-server")
    assert after == CONFIG
    assert (api["enabled"], api["hostname"], api["authStrategy"], api["port"]) == (True, "127.0.0.1", "AUTH_AT_FIRST", 26538)
    assert pear.read_api(f) == (True, 26538)
    assert (tmp_path / "config.before-party-jukebox.json").read_bytes() == before


def test_an_open_api_is_closed_and_its_own_choices_kept(tmp_path):
    f = write(tmp_path, {"plugins": {"api-server": {"enabled": True, "hostname": "0.0.0.0", "port": 27000, "authStrategy": "NONE",
                                                    "secret": "s", "authorizedClients": ["a"]}}})
    assert not pear.read_api(f).ready
    pear.configure(f)
    api = json.loads(f.read_text())["plugins"]["api-server"]
    assert (api["port"], api["secret"], api["authorizedClients"]) == (27000, "s", ["a"])
    first = (tmp_path / "config.before-party-jukebox.json").read_bytes()
    pear.configure(f)
    assert (tmp_path / "config.before-party-jukebox.json").read_bytes() == first  # the oldest one is the one worth having


@pytest.mark.parametrize("odd", ['{"plugins": {', "[]", '{"plugins": []}', '{"plugins": {"api-server": true}}', ""])
def test_settings_we_do_not_understand_are_left_alone(tmp_path, odd):
    f = write(tmp_path, odd)
    for touch in (pear.read_api, pear.configure):
        with pytest.raises(pear.PearError):
            touch(f)
    assert f.read_text() == odd and list(tmp_path.iterdir()) == [f]


def test_find_wants_a_real_pear(tmp_path, monkeypatch):
    monkeypatch.setattr(pear, "_registered", lambda: [tmp_path / "gone" / "YouTube Music.exe"])
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    wrong = tmp_path / "notepad.exe"
    wrong.touch()
    assert pear.find(str(wrong)) is None
    right = tmp_path / "Programs" / "youtube-music" / "YouTube Music.exe"
    right.parent.mkdir(parents=True)
    right.touch()
    assert pear.find() == right


def releases(body=b"setup", digest=None, name="YouTube-Music-Web-Setup-9.0.0.exe", host="https://github.com/pear-devs/pear-desktop/x"):
    digest = "sha256:" + hashlib.sha256(body).hexdigest() if digest is None else digest

    def answer(r):
        if r.url.host == "api.github.com":
            return httpx.Response(200, json={"assets": [
                {"name": "YouTube-Music-9.0.0.exe", "digest": "sha256:0", "browser_download_url": "https://github.com/portable"},
                {"name": name, "digest": digest, "browser_download_url": host}]})
        return httpx.Response(200, content=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(answer))


async def test_the_installer_is_checked(tmp_path):
    got = await pear.fetch_installer(tmp_path, releases())
    assert got.read_bytes() == b"setup" and got.suffix == ".exe"


@pytest.mark.parametrize("bad", [{"digest": "sha256:" + "0" * 64}, {"digest": ""}, {"name": "something.dmg"}, {"host": "https://evil.example/x"}])
async def test_a_wrong_installer_is_never_kept(tmp_path, bad):
    with pytest.raises(pear.PearError):
        await pear.fetch_installer(tmp_path, releases(**bad))
    assert not list(tmp_path.iterdir())


async def test_no_internet_is_said_in_words(tmp_path):
    def down(_):
        raise httpx.ConnectError("no")

    http = httpx.AsyncClient(transport=httpx.MockTransport(down))
    with pytest.raises(pear.PearError, match="internet"):
        await pear.fetch_installer(tmp_path, http)
    assert await updates.newer("1.0.0", http) is None


@pytest.mark.parametrize("mine,tag,want", [("1.9.0", "v1.10.0", "1.10.0"), ("1.0.0", "v1.0.0", None), ("2.0.0", "v1.9.9", None),
                                           ("1.0.0", "nightly", None), ("1.0.0", "v1.1.0-beta", None)])
async def test_newer(mine, tag, want):
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"tag_name": tag})))
    assert await updates.newer(mine, http) == want
