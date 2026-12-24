# Windows updater: design

Status: waiting for approval. Nothing is built yet.

## Intent

An Installomator for Windows. One script updates (or installs) apps straight from their vendors, using small community-contributed recipes. The same script serves a home user on a gaming PC and an admin deploying through Intune.

Why it is needed: winget and Store deployments through Intune have been unreliable. The winget command line is not supported in the SYSTEM context, and per-user apps such as Loom need hand-written scripts to deploy.

## Goals

- Runs on Windows 10 and 11, Home to Enterprise, on x64, x86 and ARM64, with nothing to install first.
- Per-user apps work from any starting point: a normal admin, a different admin account, or SYSTEM.
- Adding an app means adding one data file, with no code.
- A result of "updated" means the new version was read back from Windows.

## Non-goals

- A GUI, GPU drivers, uninstalling apps, or updating games (their launchers do that).
- Forcing per-user apps into Program Files. It breaks their own updaters.

## Failure even if it works

- It closes a game or loses unsaved work.
- A bad recipe can run its own commands as SYSTEM.
- It reports success for an app that did not change.

## Approaches considered

| Approach | Trade-off |
|---|---|
| **Own engine and recipes (chosen)** | Full control and works as SYSTEM. We maintain the version lookups. |
| Own engine with Evergreen for lookups | Less lookup work, but adds a third-party module that runs as SYSTEM. |
| Wrapper around winget | Least work, but keeps the SYSTEM problem this exists to solve. |

Evergreen is MIT licensed, so its lookups can inform our recipes, with attribution where anything is copied.

## How it is used

```
.\Update-PC.ps1                      list outdated apps, ask, then update
.\Update-PC.ps1 -List                report only, change nothing
.\Update-PC.ps1 -Install loom,7zip   install, or update if present
.\Update-PC.ps1 -Unattended          never prompt (Intune, scheduled runs)
.\Update-PC.ps1 -CloseApps           ask running apps to close first
.\Update-PC.ps1 -Source winget       use winget for this run
```

Without `-Install`, only apps already on the PC are touched. One failure does not stop the others. Each run ends with a summary and writes a log.

Exit codes: `0` success, `3010` success with a reboot needed, `1` if anything failed. The script never reboots.

## Packaging

As in Installomator, recipes are separate files in the repo, and a build step embeds them in one `Update-PC.ps1` for each release. An admin deploys one file, and the release they reviewed is exactly what runs: it never downloads recipes at run time. Each release publishes its SHA-256.

## Recipes

One JSON file per app. Values below are illustrative; real ones are verified when the recipe is written.

```json
{
  "name": "Loom",
  "displayName": "^Loom( |$)",
  "scope": "user",
  "publisher": "<organisation in the signing certificate>",
  "processes": ["Loom"],
  "args": ["/S"],
  "sources": [
    {
      "type": "web",
      "url": "https://<vendor version page>",
      "version": "version: ([0-9.]+)",
      "download": { "x64": "https://<vendor>/Loom-{version}.exe" }
    },
    { "type": "winget", "id": "<winget id>" }
  ]
}
```

- `scope` is `machine` or `user`. Use `machine` whenever the vendor ships a machine-wide installer.
- `github` sources read the latest non-prerelease release and pick a file per architecture.
- `web` sources find the version with a regex, then fill in `{version}`.
- ARM64 uses its own download if listed, else x64 on Windows 11 and x86 on Windows 10.
- Sources are tried in order. The next is used only if a lookup or download fails, never after a failed trust check.

A schema check rejects unknown fields, non-HTTPS URLs, and arguments containing a URL or network path.

## Trust

Before anything runs:

1. The download and every redirect use HTTPS.
2. The file has a valid Authenticode signature, and the certificate's organisation equals `publisher`.
3. For vendors that do not sign, the recipe must say `"unsigned": true` and use a `github` source. The file must match the SHA-256 GitHub publishes for it. This is weaker: it proves the file came from that repo, not who built it.

winget does its own hash check, so its installs rely on that.

Downloads go to a folder under `ProgramData` that only administrators and SYSTEM can write to. The folder's owner and permissions are checked on each run, because a standard user could have created it first.

## User context

The script never relies on "the current user", because that may be SYSTEM or a different admin. The same path is used at home and at work.

1. **Detect:** read machine-wide apps from `HKLM` (64 and 32-bit), and per-user apps from the registry hive of each signed-in user.
2. **Prepare:** as admin or SYSTEM, download and verify the installer once.
3. **Run now:** for each signed-in user who needs it, create a temporary scheduled task that runs as that user, without elevation, in their session.
4. **Run later:** register a sign-in task for users who are not signed in. It does nothing if that user is current. For a plain update it also does nothing if the user does not have the app.
5. **Verify:** read the version back from that user's registry hive. Nothing written by the user's session is trusted.

The sign-in task runs a copy of the script from the protected folder. Each run replaces that app's older task and installer.

Users who are not signed in are reported as "waiting for sign-in", not as updated. A per-user installer that asks for admin rights is reported as unsupported.

If a machine-wide recipe finds an existing per-user copy, it reports it and leaves both alone. Migrating could lose settings.

## Running apps

If a listed process is running, the app is skipped and reported. `-CloseApps` asks it to close, waits 30 seconds, and skips it if it is still open. It is never killed. Tray apps such as Discord and Loom are nearly always running, so they usually need `-CloseApps`.

## winget

winget is a fallback or a choice, never required. It runs only in an interactive session. As SYSTEM it is skipped, and the report says why.

## Phases

1. **Apps.** Everything above, with starter recipes: 7-Zip, Firefox, VLC, OBS, Discord, Steam, Loom.
2. **Windows itself.** Windows updates through the built-in update service, respecting existing WSUS or Intune policy. Store apps by starting the Store's own update scan and comparing versions before and after. Only the Store can deliver these, so we can report failures but not fix them.
3. **Work and servers.** A waiting period (such as 14 days after release), Windows Server, and Intune packaging with detection.

Each phase gets its own plan. Phase 1 is useful alone.

## Testing

- Pester tests for version comparison, recipe checks, source fallback, and trust failures (wrong publisher, bad hash).
- GitHub Actions on Windows, under PowerShell 5.1: a recipe change does a real lookup, download and trust check.
- The per-user path cannot be fully proven there, because the runners are Windows Server with no normal signed-in user.

Phase 1 is done when this works by hand on Windows 10 and 11: run as SYSTEM with a standard user signed in, `-Install loom` puts Loom in that user's profile, it opens, and the next run reports it as current. A second user gets it at their next sign-in.

## Prove first

These could change the design, so they come before the rest of phase 1:

- The temporary task and sign-in task run as the right user when created by SYSTEM.
- Loom's current installer runs silently without admin rights. The only public evidence found is a 2021 forum thread. It shows a per-user install and a silent uninstall switch, but also quotes Loom support saying silent install was not possible.

## Calls made without asking

- Its own repo, not a folder in homelab. Contributors should not need the rest.
- Apache-2.0, the same as Installomator. Some companies avoid homelab's AGPL.
- PowerShell 5.1, which ships with Windows 10 from version 1607. Older builds are not supported.
- The name is open. `Update-PC.ps1` is a placeholder.
