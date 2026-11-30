# J.A.R.V.I.S.

A personal Windows AI assistant (galaxy UI, voice, Spotify DJ, Roblox Studio co-pilot, AI video).

**First install:** download `JarvisSetup.zip` from the latest release, unzip, run `SETUP JARVIS.bat`.

**Updates:** Jarvis checks this repo's latest release by itself. Click the version number in the bottom-right
corner (or say "check for updates") and press Install. No re-downloading.

**Releasing a new version:** bump `files/VERSION` and `VERSION` in `files/jarvis_app.py`, write
`files/WHATS_NEW.md`, then push to `main`. GitHub Actions builds `Jarvis.exe` and publishes release `vX.Y.Z`.

No API keys live in this repo: they're saved only on your PC in `%APPDATA%\Jarvis`.
