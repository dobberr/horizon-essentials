# horizon-essentials

**EssentialsX for [Horizon](https://github.com/horizon-rust/horizon)**, the Rust rewrite of Minecraft: Java
Edition 26.3.

- ✅ **Works with the normal Minecraft client.** Players join with vanilla Minecraft 26.3 and need nothing
  installed. Horizon's own client works too.
- ✅ **All 163 EssentialsX commands**, with the same commands, permissions, messages and config files.
- ✅ **No Java.** It's a single native server program: Horizon with Essentials built in.

## What you get

| | |
|---|---|
| **Teleporting** | `/home`, `/sethome`, `/warp`, `/spawn`, `/tpa`, `/tpaccept`, `/back`, `/tpr`, `/top`... |
| **Chat** | `/msg`, `/r`, `/mail`, `/nick`, `/ignore`, `/afk`, chat formats and prefixes, local chat |
| **Items** | `/kit`, `/item`, `/give`, `/repair`, `/enchant`, `/hat`, `/workbench`, `/ec`, powertools |
| **Economy** | `/balance`, `/pay`, `/baltop`, `/sell`, `/worth`, and all the Essentials signs |
| **Moderation** | `/ban`, `/tempban`, `/kick`, `/mute`, `/jail`, `/vanish`, `/invsee`, `/seen`, `/whois` |
| **Player & world** | `/fly`, `/god`, `/heal`, `/feed`, `/gamemode`, `/speed`, `/time`, `/weather` |
| **Extras** | Protect and AntiBuild rules, Discord bridge, GeoIP, XMPP |

**How complete is it?** Every command runs. 142 of the 163 work exactly like EssentialsX; 21 have small gaps,
mostly where Horizon itself can't do something yet (for example, vanished players are invisible but still
there). The full list, with the reason for each gap, is in [PARITY.md](PARITY.md).

## Installation

Choose your setup below:

---

### 🎮 Singleplayer & Client (Horizon Launcher)

Use all Essentials commands directly in your singleplayer worlds and local LAN games:

1. **Download the mod**:
   Grab **`horizon_essentials.hmod`** from the [latest release](../../releases/latest).
2. **Put it in your mods folder**:
   In the Horizon launcher, open your instance's **`mods/`** directory and drop `horizon_essentials.hmod` inside.
3. **Enable & build**:
   * Open launcher **Settings** → **Game** → toggle on **Native mods (experimental)**.
   * Click **Build** (confirm *"I trust these mods: build"*). The launcher compiles the mod into an instance build.
4. **Play**:
   * Click **Play** and launch/create any singleplayer world.
   * You automatically receive full operator permissions (OP level 4).
   * Data (homes, warps, kits, economy) is stored safely inside that world: `<world>/essentials/`.
   * **Open to LAN** works out-of-the-box for friends joining your world!

---

### 🖥️ Dedicated Servers (For Server Owners)

Players join with unmodified vanilla **Minecraft: Java Edition 26.3** clients (no mods or Java required on their end).

#### Option A: Pterodactyl Panel (Recommended & Easiest)

1. Set up a normal Horizon server using **[horizon-egg](https://github.com/LmVictor20/horizon-egg)**.
2. Download **`horizon-engine-essentials`** from the [latest release](../../releases/latest).
3. Upload `horizon-engine-essentials` to the server root (`/mnt/server/`) and ensure executable permissions (`chmod +x horizon-engine-essentials`).
4. In the Pterodactyl server's **Startup** tab:
   * Set **Engine program**: `./horizon-engine-essentials`
   * Set **Keep my own horizon-engine**: `1`
5. Start the server! Type `ping` in the console: it answers `Pong!`.

#### Option B: Standalone Linux Server

In an empty folder, place `horizon-engine-essentials`, your game files in `resources/` (prepared via the Horizon launcher), and a file `eula.txt` with `eula=true` to accept the [Minecraft EULA](https://aka.ms/MinecraftEULA):

```sh
chmod +x horizon-engine-essentials
./horizon-engine-essentials --resources resources --dedicated --nogui --port 25565
```

#### Option C: Build the Server Engine from `.hmod`

If you want the launcher to compile the dedicated server binary from the `.hnmod` bundle:

```sh
horizon-launcher native-build horizon_essentials.hmod --server-output ~/server-export --trust-native-code
```

Then pack `~/server-export` and upload it to your server as described in the `horizon-egg` guide.

### First steps on the new server

Minecraft 26.3 turns the whitelist on by default. In the server console:

```
whitelist add YourName
op YourName
```

Then join with Minecraft 26.3 and try `/sethome`, `/home`, `/spawn` and `/kit tools`.

## Configure

Everything is in the `essentials/` folder, created on the first start. It uses the same layout as EssentialsX's
`plugins/Essentials/`.

| File | What it's for |
|---|---|
| `config.yml` | All of EssentialsX's settings |
| `permissions.yml` | Groups and permissions (this replaces LuckPerms) |
| `kits.yml` | Kits |
| `worth.yml` | Sell prices |
| `motd.txt`, `rules.txt`, `info.txt` | Texts shown by `/motd`, `/rules`, `/info` |
| `userdata/`, `warps/`, `spawn.yml`, `jail.yml` | Saved player data, warps, spawns, jails |

After editing a file, type `essentials reload` in the console.

### Permissions

- Players start in the `default` group: homes, tpa, msg, mail, spawn, warps, balance, pay, the tools kit...
- Server operators can use everything.
- To give a player more, add them to `permissions.yml`:

```yaml
users:
  Steve:                      # a player name or UUID
    groups: [admin]
    permissions:
    - essentials.fly          # allow
    - -essentials.home.others # deny (starts with -)
```

Permission names are EssentialsX's: see its [permissions](https://essentialsx.net/permissions) and
[commands](https://essentialsx.net/commands) lists.

### Moving from EssentialsX on Paper or Spigot

Copy the contents of your old `plugins/Essentials/` folder into `essentials/`. Homes, warps, kits, balances,
spawns and jails carry over.

### Discord, GeoIP and XMPP

These are off by default. Their settings are in `essentials/discord/`, `essentials/discordlink/`,
`essentials/geoip/` and `essentials/xmpp/`.

- **Discord:** chat both ways, join/leave/death messages, account linking. No slash commands.
- **GeoIP:** put a MaxMind `.mmdb` database file in `essentials/geoip/`.
- **XMPP:** works with XMPP servers that allow unencrypted connections.

## Updating

Download the new release, replace `horizon-engine-essentials` with it, and restart. Your settings and player
data stay.

Each release is built for one Horizon version (see `BUILD-INFO.txt` in the release). If the server can't load
your game files, prepare them again with an up-to-date Horizon launcher.

## Contributing

Issues and pull requests are welcome! Report bugs, missing behaviour or ideas in
[Issues](../../issues).

To work on the code, see [AGENTS.md](AGENTS.md): how it's organised, how a feature is built, and how the tests
work. Building it yourself:

```sh
# next to this repository: clones of horizon-rust/horizon and horizon-rust/horizon-mixins
cargo fetch --locked --manifest-path ../horizon-mixins/Cargo.toml
python3 tools/horizon.py stage            # apply the mod to the pinned Horizon version
cargo fetch --locked --manifest-path target/mixins/modded/Cargo.toml
python3 tools/horizon.py build            # -> target/horizon-cargo/fast/horizon-client
```

Tests:

```sh
cargo test --workspace         # about 390 tests, a few seconds
python3 tools/horizon.py test  # the same tests inside Horizon
python3 tools/e2e/run.py       # a real server with test players
```

Packaging native mod archive (`.hmod`):

```sh
python3 tools/pack.py          # creates horizon_essentials.hmod in dist/
python3 tools/pack.py --verify-engine  # also validates with Horizon's native bundle reader
```

Every push is built and tested by GitHub Actions, and pushing a `v*` tag publishes a release.

## Licence

GPL-3.0, like EssentialsX, which this is ported from (see [NOTICE](NOTICE)). Not affiliated with EssentialsX,
Horizon, Mojang or Microsoft.
