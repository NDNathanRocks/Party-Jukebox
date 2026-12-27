# Party Jukebox for Windows: installer, release and downloads page

Status: waiting for approval. Items marked **(call)** are the author's choices, not something the owner asked for.

## Intent

Someone who has never seen a terminal can download Party Jukebox, install it and host a party. Today that takes
Python, a Render account and two matching secrets.

The owner chose to run everything on the host's PC over Wi-Fi, for a reason that shapes the rest: **guests must not
be able to look in on the jukebox after they leave.**

## Goals

1. A normal Windows installer: no Python, terminal, accounts or keys.
2. The app opens Pear Desktop at launch by default. If Pear isn't installed, it offers to install it.
3. The jukebox can be reached only from the host's own network.
4. A GitHub release built, tested and checksummed by GitHub, not on someone's PC.
5. A downloads page.

## Non-goals

- macOS and Linux. Volume and song timing use Windows features.
- Joining from outside the Wi-Fi. No tunnel, not even as an option: it would break goal 3.
- Bundling Pear, or signing in to YouTube for the user.
- Updates that install themselves, telemetry, or paid services.

## Anti-goals

- A guest at home can still see the queue, song or names.
- Setup fails with no hint about what to do next.
- Pear's settings change, or Pear closes, without the host agreeing.

## Approaches considered

| Where the server runs | Trade-off | |
|---|---|---|
| **On the host's PC, over Wi-Fi** | No accounts. Guests must share the Wi-Fi. No HTTPS, so no one-tap paste or Android sharing | **Picked by the owner** |
| Each host's own Render account | Works from anywhere, but about 20 minutes of setup, and stays visible after guests leave | |
| The owner's Render site | Easiest for hosts, but handles one party, and stays visible after guests leave | |

Packaging **(call)**: PyInstaller (one folder) and Inno Setup, reusing the Python server and agent. An Electron or Tauri
shell would add a second toolchain and still need Python inside it. A single-file exe starts slower and is flagged by
antivirus more often.

## What the host sees

First run, one window, each step ticking itself off:

```
 Party Jukebox                                    Set up
 ------------------------------------------------------
 [x] YouTube Music app (Pear Desktop)          Installed
 [x] Connect to it          Click Allow when Pear asks
 [ ] Sign in to YouTube Music       [ Open YouTube Music ]
     Premium is needed for a party without ads.
 [ ] Check the Wi-Fi                 Home Wi-Fi, 192.168.1.20
```

Every later run opens Pear and goes straight here:

```
 Party Jukebox                              Ready to play
 ------------------------------------------------------
  [QR]   Guests on your Wi-Fi scan this
         http://192.168.1.20:8420
  [ Open TV screen ]   [ Open host controls ]
  Host PIN  482 913   [Change]
  Settings: [x] Open YouTube Music when Party Jukebox starts
            [x] Tell me about new versions
```

## Parts

### 1. The app (`desktop/`)

- One process runs the existing server and the existing agent. The agent connects over `ws://127.0.0.1`, as it already
  may. `server/` and `agent/` stay usable on their own.
- The window is a local page in the current jukebox style, shown with WebView2 through `pywebview` **(call)**. The TV and
  host screens open in the default browser. The setup page and its API answer only to this PC, with a per-launch secret.
- `AGENT_TOKEN`, `SECRET_KEY` and a 6-digit host PIN are random per install, and kept with settings and logs in
  `%LOCALAPPDATA%\PartyJukebox`. Nothing secret ships in the installer.
- Port 8420, or the next free one, remembered so it stays the same. The join address follows the PC's current Wi-Fi or
  Ethernet address; VPN and virtual adapters are skipped, and the host can choose if there are several.
- Opening it twice brings the first window forward. Closing it asks first, then stops the jukebox. Pear stays open.
- If the PC would go to sleep during a party, the app keeps it awake.

### 2. Pear Desktop

- **Find:** the uninstall registry entry, then the usual folder, then "Choose it myself".
- **Missing:** "Install Pear Desktop" gets the current installer from Pear's own GitHub releases, checks it against the
  SHA-256 GitHub publishes, and runs it visibly. A failed check deletes the file. A link to Pear's page is always there.
- **Connect:** Pear's API plugin is off by default and, once on, listens on every network interface. With the host's
  agreement, the app closes Pear, backs up its `config.json`, turns the plugin on, sets it to listen on `127.0.0.1` only,
  and reopens Pear. Other settings are untouched. An unreadable or unfamiliar config is left alone, with
  manual steps shown.
- Turning on the login prompt in Pear ("Auth at first") applies when the app enables the plugin. The host clicks
  Allow once in Pear's own dialog.
- **Open at launch:** on by default, with a switch. If Pear is already running, it is not started again.

### 3. Only on this Wi-Fi

- The server listens on IPv4 only. It refuses callers outside this PC and its own local subnet, for pages, API and
  WebSockets alike, so a forwarded router port doesn't expose it.
- Requests whose Host header isn't one of the PC's addresses or `localhost` are refused (DNS rebinding).
- The installer adds one Windows Firewall rule: this program, `LocalSubnet` only, all network profiles. It must include
  "Public" because Windows 11 often labels home Wi-Fi that way. This needs one admin prompt. Uninstalling removes it.
- These checks apply in the desktop app only, so the Render deployment keeps working.
- Limits to state honestly: anyone who still has the Wi-Fi password and is in range can join, and traffic isn't
  encrypted, so someone technical on the same Wi-Fi could read it.
- Without HTTPS, guest pages hide one-tap paste and explain long-press instead. "Add to Home screen" sharing is off.

### 4. Release

- **Checks** on every pull request and push: lint, server tests, web tests and build.
- **Release** on a `v*` tag, on a Windows runner: checks, build, install silently, start with the mock player, confirm
  `/healthz` and the guest page, uninstall. Then a **draft** release with `PartyJukebox-Setup.exe`, `SHA256SUMS.txt`,
  a build attestation and notes. The fixed file name gives the downloads page a permanent "latest" link.
- One version number shared by the app, server, agent and web. First release: `v1.0.0` **(call)**.
- MIT licence, third-party notices, `CHANGELOG.md`, `SECURITY.md` and a bug-report form. Actions pinned by commit;
  Dependabot on.
- Unsigned at first, so Windows may warn. After release, apply to SignPath Foundation for free signing; approval isn't
  guaranteed.
- Updates: one check of GitHub's latest release at launch, with a link to the downloads page. Can be turned off.

### 5. Downloads page (`site/`, GitHub Pages)

`https://ndnathanrocks.github.io/Party-Jukebox/`: static, in the jukebox style, no trackers.

- One **Download for Windows** button, with version and size. It works without JavaScript.
- Real screenshots of the phone, TV and host screens, made with invented songs.
- What you need: Windows 11, YouTube Music Premium, everyone on one Wi-Fi.
- Three steps to a first party, and what the Windows warning looks like and how to check the download.
- Questions: ads, guests who can't connect (guest networks often isolate devices), privacy, removing it.
- A plain statement that it's unofficial, isn't connected to YouTube, Google, Spotify or Pear, and can break when they
  change.

The README opens with the same download link. Its link to the owner's live Render party is removed, so strangers don't
land there. Developer instructions stay below.

## Errors that need a clear message

Pear missing, closed, refused, or not signed in; no network; port taken; Wi-Fi changed mid-party (the QR updates, and
guests must scan again); Pear's download failing; YouTube Music unreachable.

## Testing

- Unit tests: address choice, subnet and Host checks, Pear config edits (including malformed files), checksum
  failure, version comparison.
- The existing server, agent and browser suites keep passing.
- The installer test in the release workflow.
- By hand before publishing: installed app with real Pear, two phones, the TV video, and a phone on mobile data that must
  fail to connect.

**Check first, because they could change the design:** YouTube's embedded player on `http://localhost`, WebView2 in the
packaged app, and Pear accepting the edited config.

## Shipping

1. Build on a branch from `premium-pass`, then open a pull request to `main`.
2. The owner merges it. **That redeploys the live Render site** and brings its 27 unreleased commits along.
3. Tag, test the draft release by hand, then the owner approves publishing it and the downloads page.

The Render site isn't changed otherwise. It remains reachable from anywhere, so the owner should host with the desktop
app, and can suspend the Render site once happy with it.
