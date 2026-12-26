# Deploy from zero

This takes about 20 minutes and costs $0. You need a GitHub account, a Render account, and optionally a Spotify developer app.

## 1. Cloud server (Render, free)

1. Push this repo to GitHub.
2. Go to Render → **New → Web Service** → pick the repo.
   - **Runtime:** Docker (Render finds the `Dockerfile`). **Instance type:** Free. **Region:** whichever is closest.
   - Or use **New → Blueprint** with `render.yaml`, which sets this up for you.
3. Environment variables:

| Key | Value |
|---|---|
| `HOST_PIN` | **required**, or nobody can sign in. PIN for `/host`. Pick your own word and keep it out of this public repo |
| `AGENT_TOKEN` | **required**, or the party PC can't connect. A long random string. Generate one with `python -c "import secrets;print(secrets.token_urlsafe(32))"` |
| `SECRET_KEY` | another long random string (signs host logins) |
| `PUBLIC_URL` | `https://<your-service>.onrender.com` (the address on the QR code) |
| `SPOTIFY_CLIENT_ID` / `SPOTIFY_CLIENT_SECRET` | optional; from developer.spotify.com → Dashboard → Create app (Web API). Without them, Spotify links still work through the public embed page. |
| `FALLBACK_URL` | your collaborative YouTube Music playlist link (can also be set in `/host`) |
| `FILLER_URL` | optional; the default is Spotify "Throwback Party" |

4. Optional: in Settings, set **Health Check Path** to `/healthz`.
5. Deploy. Open `https://<service>.onrender.com/healthz`; it should return `{"ok":true,...}`.

Every push to `main` redeploys automatically. The party state survives because the agent restores it.

## 2. Party PC (Windows)

1. Install **Pear Desktop** from github.com/pear-devs/pear-desktop/releases (the `YouTube-Music-Web-Setup-x.y.z.exe` installer). Sign in to YouTube Music Premium.
2. In Pear: **Plugins → API Server → Enabled**. Leave the port at 26538. For auth, either use "None", or keep "Auth at first" and click **Allow** when `party-jukebox-agent` asks once.
3. Install Python 3.12 or newer (python.org) if you don't have it.
4. In this repo, run:
   ```powershell
   powershell -ExecutionPolicy Bypass -File agent\setup.ps1
   ```
   Then edit `agent\agent.env`:
   ```
   SERVER_URL=https://<service>.onrender.com
   AGENT_TOKEN=<the same AGENT_TOKEN as on Render>
   ```
5. Double-click `agent\start-agent.cmd`. Check `https://<service>.onrender.com/healthz`: it should show `"agent":true,"player":true`.
6. Optional, to start the agent automatically at login: `powershell -ExecutionPolicy Bypass -File agent\install-startup.ps1`. In Pear's settings, also turn on "Start at login".

## 3. TV

Open `https://<service>.onrender.com/tv` in a browser on the PC that's connected to the TV. Double-click to go fullscreen, or press F11.

## Costs and free-tier notes

- Render Free: $0. It sleeps after 15 minutes without traffic. The running agent pings every 4 minutes, so it stays awake while the agent is up. 750 free hours a month covers one service running all the time.
- Spotify developer app: free. LRCLIB lyrics: free, no key. YouTube Music: your existing Premium subscription, through Pear.
