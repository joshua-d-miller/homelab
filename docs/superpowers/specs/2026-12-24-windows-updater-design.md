# Windows updater: design

Status: waiting for approval. Nothing is built yet.

## Intent

An Installomator for Windows. One script updates (or installs) apps straight from their vendors, using small community-contributed recipes. The same script serves a home user on a gaming PC and an admin deploying through Intune.

Why it is needed: winget and Store deployments through Intune have been unreliable. The winget command line is not supported in the SYSTEM context, and per-user apps such as Loom need hand-written scripts to deploy.

## Goals

- Runs on Windows 10 and 11, Home to Enterprise, on x64, x86 and ARM64, with nothing to install first.
- Per-user apps work whether a person or SYSTEM starts the updater, with no per-app scripts or tasks.
- Adding an app means adding one data file, with no code.
- A result of "updated" means the new version was read back from Windows.

## Non-goals

- A GUI, GPU drivers, uninstalling apps, or updating games (their launchers do that).
- Copying per-user apps into Program Files by hand. It breaks their own updaters. Using a vendor installer's own all-users switch is fine.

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
.\Update-PC.ps1 loom                 install, or update if present
.\Update-PC.ps1 loom,7zip            several at once
.\Update-PC.ps1                      list everything outdated, ask, then update
.\Update-PC.ps1 -List                report only, change nothing
.\Update-PC.ps1 loom -Test           look up, download and check, but don't install
.\Update-PC.ps1 loom -Unattended     no questions in the console (Intune, scheduled runs)
.\Update-PC.ps1 loom -IfRunning Prompt   see "Running apps"
.\Update-PC.ps1 loom -Source winget  use winget for this run
.\Update-PC.ps1 -Schedule            run daily and at sign-in, as SYSTEM
```

With no app named, only apps already on the PC are touched. One failure does not stop the others. Each run ends with a summary and writes a log.

### Compared with Installomator

| Installomator | Here |
|---|---|
| `Installomator.sh label` | `Update-PC.ps1 label` |
| Label fragments assembled into one script | Recipe files assembled into one script |
| Expected Team ID | Expected `publisher` |
| Blocking process action | `-IfRunning` |
| Debug mode | `-Test` |
| The MDM runs it again after a failure | The same, plus "waiting" and an optional `-Schedule` for home PCs with no MDM |
| Labels are shell code | **Different:** recipes are data, so a contribution cannot run commands as SYSTEM |
| Runs for the apps you name | **Added:** with no name, it updates everything it recognises |

Each app ends as updated, current, waiting or failed. **Waiting** means nothing is wrong but it can't be done now: nobody is signed in, or the app is running. The app is left untouched and the next run tries again.

Exit codes, first match wins: `1` something failed, `1618` something is waiting, `3010` a reboot is needed, `0` success. Intune treats `1618` as "retry" by default. The script never reboots.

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

Downloads for elevated or SYSTEM runs go to a folder under `ProgramData` that only administrators and SYSTEM can write to. The scheduled copy of the script lives there too. The folder's owner and permissions are checked on each run, because a standard user could have created it first.

## User context

No app needs its own scheduled task or wrapper script. How a per-user app is installed depends only on who started the updater:

| Started by | Per-user apps | Machine-wide apps |
|---|---|---|
| A person at the PC | Run directly. The script is already that user. | One UAC prompt starts an elevated copy for just these. |
| SYSTEM (Intune, schedule) | Started directly in each signed-in user's session. | Run directly. |

**As SYSTEM**, the script asks Windows for the signed-in user's token (`WTSQueryUserToken`) and starts the installer with it (`CreateProcessAsUser`). Compared with a delegated task, it can wait for the installer, get its exit code, and leaves nothing to clean up. This needs a small block of C# inside the script, compiled by PowerShell's `Add-Type`.

**If a person starts it elevated**, per-user apps are skipped with a message to run it normally. The elevated account may not be theirs.

**Users who are not signed in** have no session to install into, so their per-user apps are waiting until the next run. Intune can provide that run, or `-Schedule` registers one task for the updater itself, as SYSTEM, daily and at sign-in. It runs the same code, sees the new user and installs what they lack. There is one task however many apps or users there are. Apps requested by name are remembered in the protected folder so it knows what new users should get.

**Detection** reads machine-wide apps from `HKLM` (64 and 32-bit). Per-user apps come from `HKCU` when a person runs it, or each signed-in user's registry hive as SYSTEM. The version is read back from the same place after installing.

**Installers** run by a person's own session use a folder in their profile. Anything run elevated or as SYSTEM uses the protected folder, and the elevated copy does its own download and trust check rather than trusting a file from the user's session.

Problems that waiting will not fix are failures, not waiting: a per-user installer that asks for admin rights, or a PC whose security policy blocks starting programs in the user's session.

If a machine-wide recipe finds an existing per-user copy, it reports it and leaves both alone. Migrating could lose settings.

## Running apps

`-IfRunning` says what to do when a listed process is running:

- `Wait`: leave the app waiting for the next run. Default with `-Unattended`.
- `Prompt`: ask the user to close and update now, or later. Default when a person runs it. As SYSTEM, the question appears on the signed-in user's desktop. No answer within five minutes means later.
- `Close`: ask the app to close without asking the user.

Closing is always a polite request. If the app is still open after 30 seconds, it is left waiting. It is never killed. An app the updater closed is reopened afterwards.

Tray apps such as Discord and Loom are nearly always running, so deployments of those should use `Prompt` or `Close`.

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

Phase 1 is done when this works by hand on Windows 10 and 11: run as SYSTEM with a standard user signed in, `Update-PC.ps1 loom` puts Loom in that user's profile, it opens, and the next run reports it as current. With `-Schedule` on, a second user gets it at their next sign-in.

## Prove first

These could change the design, so they come before the rest of phase 1:

- Starting an installer in a standard user's session from SYSTEM, from PowerShell 5.1, including on PCs where security tools restrict `Add-Type`. If it is commonly blocked, this part of the design needs another look.
- Whether Loom's installer has a working all-users switch. Its uninstaller accepts `/currentuser`, which hints at a matching `/allusers`. If it works, Loom becomes a `machine` recipe and needs no user context at all.
- Loom's silent switch. It has been deployed successfully in user context before, so a working one is expected.

## Calls made without asking

- Its own repo, not a folder in homelab. Contributors should not need the rest.
- Apache-2.0, the same as Installomator. Some companies avoid homelab's AGPL.
- PowerShell 5.1, which ships with Windows 10 from version 1607. Older builds are not supported.
- The name is open. `Update-PC.ps1` is a placeholder.
