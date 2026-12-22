# RomM

## Description

[RomM](https://romm.app/) manages a library of retro games, shows them with pictures and plays them in the browser.

## Overview

This role deploys the official `rommapp/romm` image behind the reverse proxy of the platform, with sign-in through the platform.
The operator names one folder that holds the games.
RomM reads that folder, looks up a picture for every game and starts a game with one click, without anything to install.
The same folder can feed a console menu on a projector, so no game is copied twice.

RomM uses the shared MariaDB and the shared Redis of the platform.
The role ships no game and no firmware, and it names no source for either.

## Features

- **Play in the browser:** EmulatorJS runs most systems, Ruffle runs Flash, js-dos runs Windows 3.x and 9x, FAKE-08 runs PICO-8 and EasyRPG runs RPG Maker games. Every player loads from the own server.
- **One library folder:** `services.romm.library.root` names the folder on the host, read-only for RomM unless `services.romm.library.uploads` is `true`.
- **Automatic scan:** RomM watches the folder and scans it after a change, and it scans the whole library once per night.
- **Pictures without a key:** The server fetches covers from the libretro thumbnails by file name. Optional keys add better pictures.
- **Own save games per person:** Saves and save states live in the volume `romm_saves`, which the volume backup covers.
- **Roles from the platform:** The groups `player`, `editor` and `administrator` decide who gets in and what they may do.
- **Readable refusal:** A person without a role sees a page that says so and links to the access request.

## Library

The role mounts `<root>/roms` and nothing else of the folder.
The deploy stops when `<root>/roms` does not exist, so an unmounted drive never looks like an empty library.

```yaml
applications:
  web-app-romm:
    services:
      romm:
        library:
          root: /srv/games
          uploads: false
```

| Path | Used by |
| --- | --- |
| `<root>/roms/<platform>/<file>` | RomM and the console menu |
| `<root>/saves` | the console menu only |

RomM keeps its own saves in the volume `romm_saves`, because it stores them per account under encoded folder names that no console menu reads.
Without a `root` the library is the named volume `romm_library`, which only an upload can fill.
The deploy prints a warning when uploads are off as well, because nobody can fill that library.
The volume backup covers `romm_library`, but not a folder on the host.
In swarm mode a `root` keeps RomM on the stack host, because only that node holds the folder.

### Platform folders

The folder names are the platform names of RomM.
A console menu that shares the library MUST use the same names.

| Player | Folders |
| --- | --- |
| EmulatorJS, Nintendo | `nes` `famicom` `fds` `snes` `sfam` `n64` `gb` `gbc` `gba` `nds` `nintendo-dsi` `virtualboy` |
| EmulatorJS, Sega | `sms` `gamegear` `genesis` `segacd` `sega32` `saturn` |
| EmulatorJS, Sony | `psx` `psp` |
| EmulatorJS, Atari | `atari2600` `atari5200` `atari7800` `lynx` `jaguar` |
| EmulatorJS, NEC | `tg16` `turbografx-cd` `supergrafx` `pc-fx` |
| EmulatorJS, SNK | `neogeoaes` `neogeomvs` `neo-geo-pocket` `neo-geo-pocket-color` |
| EmulatorJS, Bandai | `wonderswan` `swancrystal` `wonderswan-color` |
| EmulatorJS, arcade | `arcade` `mame` `fbneo` `fba` |
| EmulatorJS, home computers | `amiga` `amiga-cd32` `acpc` `c64` `c128` `c-plus-4` `cpet` `vic-20` `zxs` `dos` |
| EmulatorJS, other | `3do` `colecovision` `doom` `philips-cd-i` |
| Ruffle | `flash` `browser` |
| js-dos | `win3x` `win9x` |
| FAKE-08 | `pico` |
| EasyRPG | `rpg-maker` |

Some systems start only with a firmware file.
The role mounts no firmware folder.

## Sign-in and roles

| Role | Rights in RomM |
| --- | --- |
| `player` | see the library, play, keep own saves |
| `editor` | the rights of a player, correct names and pictures, delete entries, and add or delete game files when uploads are on |
| `administrator` | everything, including the scan by hand and the settings |

When an editor deletes an entry, RomM also deletes the notes, the play status and the own pictures that every person added to that game.
The save games stay.

RomM creates no account at sign-in.
The hook [files/python/rbac_sync.py](./files/python/rbac_sync.py) of [sys-ctl-mtn-rbac-sync](../sys-ctl-mtn-rbac-sync/) creates the account of every member of a role group, gives it the rights of the role and disables every other account.
It runs at every deploy and on the timer of that role, so a new member waits for the next run.
The email address identifies a person, so every member needs one that no other member uses.
The hook reports a member without such an address and creates no account for that member.
A member who changes the name in RomM and gets a new address before the next sign-in receives a second, empty account.

While single sign-on is on, the proxy refuses the calls of RomM that create an account, invite somebody or reset a password.
Covers, screenshots and manuals need a session as well, so an app that loads covers without signing in shows none.

**Login methods:** `services.romm.login.method` declares `sso` and `native`.
While `native` is off, RomM sends every visitor straight to the sign-in of the platform.
The hook also removes the password of every account except the local administrator.

**Break-glass path:** while single sign-on is on, the local administrator is the separate account `romm-breakglass`.
It signs in at `/login?bypass_autologin=true` with its password when the sign-in of the platform is unavailable.
While single sign-on is off, the local administrator is the platform administrator.
[files/shell/start.sh](./files/shell/start.sh) creates the account before the web server listens, and every run of the hook repairs it.
The break-glass account keeps no access token.

## Picture services

Every key is an optional secret of the role, and an empty one switches its service off.

| Service | Secrets |
| --- | --- |
| IGDB | `igdb_client_id`, `igdb_client_secret` |
| SteamGridDB | `steamgriddb_api_key` |
| MobyGames | `mobygames_api_key` |
| ScreenScraper | `screenscraper_user`, `screenscraper_password` |
| RetroAchievements | `retroachievements_api_key` |

## Memory

The image exists for amd64 and arm64.
The numbers below come from an x86 virtual machine and count the RomM container alone, without the shared MariaDB, Redis and Keycloak.
No Raspberry Pi was measured.

| State | Memory |
| --- | --- |
| At rest after a start | 401 to 435 MiB |
| At rest after some use | 542 to 573 MiB |
| Scan of 500 new games, without picture downloads | up to 705 MiB |

[meta/services.yml](./meta/services.yml) limits the container to 1.5 GiB.

## Content security policy

[meta/csp.yml](./meta/csp.yml) loosens four lines of the platform policy, and a game of EmulatorJS starts only with all four.

| Line | Needed by | Without it |
| --- | --- | --- |
| `script-src 'unsafe-eval'` | EmulatorJS: every core builds its control functions from strings. The line also admits WebAssembly, which Ruffle, js-dos, FAKE-08 and EasyRPG need. | The core stops with an `EvalError` before the first picture. |
| `script-src-elem blob:` | EmulatorJS: it unpacks the core in the browser and starts it from memory. | The core never starts. |
| `connect-src blob:` | EmulatorJS: the core loads its WebAssembly part from memory. | The core starts and stops without a picture. |
| `worker-src blob:` | EmulatorJS: a worker unpacks the core. js-dos: the DOS machine runs in a worker. | The core is never unpacked. |

EmulatorJS, js-dos and RomM name foreign hosts as a fallback for a missing file and for version checks.
The policy names none of these hosts, so the browser blocks such a request before it leaves.

## Test game

The Playwright suite plays [Libbet and the Magic Floor](https://github.com/pinobatch/libbet) by Damian Yerrick, a free homebrew game for the Game Boy under the zlib License.
The suite downloads version 0.08 from the release page of its author, compares it with the sha256 in [files/playwright/_shared.js](./files/playwright/_shared.js) and removes it from the library at the end.
The repository holds no copy of the game.

## Persona contract opt-outs

[templates/playwright.env.j2](./templates/playwright.env.j2) declares `PERSONA_BIBER_BLOCKED=true`, because `biber` belongs to no role group of RomM.

## Biber coverage

[files/playwright/test-refused.js](./files/playwright/test-refused.js) covers `biber` as the person without a role: `biber` signs in at the platform, gets the refusal page with status 403 and holds no session.
No spec signs in as `player` or `editor`, because the platform has no persona with one of these roles.
The unit tests of [files/python/rbac_sync.py](./files/python/rbac_sync.py) cover the mapping of both groups.

## Further resources

- [RomM documentation](https://docs.romm.app/)
- [RomM source code](https://github.com/rommapp/romm)
- [EmulatorJS](https://emulatorjs.org/)
