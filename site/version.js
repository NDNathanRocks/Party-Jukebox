// Says which version the button gets. The button works without this.
fetch("https://api.github.com/repos/NDNathanRocks/Party-Jukebox/releases/latest")
  .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
  .then((r) => {
    const f = r.assets.find((a) => a.name === "PartyJukebox-Setup.exe");
    if (f) document.getElementById("version").textContent = `Free, for Windows 11. Version ${r.tag_name.replace(/^v/, "")}, ${Math.round(f.size / 1048576)} MB`;
  })
  .catch(() => {});
