# Security

Please report a security problem privately: on GitHub, open the **Security** tab and choose **Report a vulnerability**. Don't open a public issue for it. Only the newest release gets fixes.

What the Windows app is meant to guarantee:

- Only this PC and devices on the party's own network get an answer. The app checks this itself, and the installer's firewall rule allows the local subnet only.
- The host controls need the PIN. The setup window's own functions work only from that window.
- Pear Desktop's API is limited to this PC when Party Jukebox sets it up.

What it doesn't protect against: the pages use plain HTTP on your network, so someone technical on the same Wi-Fi could read the traffic, the PIN included. Use a network you trust, and a PIN you don't use elsewhere.
