// horizon-essentials glue (game only): `crate::game::ess_glue`. Owns the running Essentials and implements
// `Host` over Horizon's Game and the server hub. Each Host method an area needs is delegated to that area's
// glue module (`ess_glue_<area>`, in mixins/ess-<area>/), so areas never edit this file.
//
// Commands: the native_command hook claims Essentials' labels and queues them; native_tick runs them (and
// everything else) with every player in the hub, no guest swapped into Game.

use crate::game::ess_core::{self, Ess, GameMode, Host, Item, Loc, Sender, ServerStats, Span, Station, Uuid};
use crate::game::ess_text::Style;
use horizon_protocol::packets::play::{self, Clientbound as C};
use serde_json::{Value, json};
use std::cell::RefCell;

thread_local! {
    /// The running Essentials (None until the first server tick, and while a call is in progress).
    static ESS: RefCell<Option<Ess>> = const { RefCell::new(None) };
    /// Command lines claimed but not yet run: (sender, line).
    static QUEUE: RefCell<Vec<(Sender, String)>> = const { RefCell::new(Vec::new()) };
    /// Players seen online last tick (joins and quits are their difference).
    static ONLINE: RefCell<Vec<Uuid>> = const { RefCell::new(Vec::new()) };
    /// Essentials started once (it is None only while a call holds it, never started twice).
    static STARTED: RefCell<bool> = const { RefCell::new(false) };
    /// The folder the running Essentials keeps its data in.
    static DATA_DIR: RefCell<Option<std::path::PathBuf>> = const { RefCell::new(None) };
    /// True while the glue itself runs a vanilla command: the command hook must not claim it.
    static RUNNING_VANILLA: RefCell<bool> = const { RefCell::new(false) };
}

/// Essentials' view of the server: a borrowed Game (the dedicated server or a world's server thread).
pub(super) struct GameHost<'a, 'g> {
    pub(super) game: &'a mut super::Game<'g>,
}

/// Whether this Game runs Essentials: a dedicated server, single player's server thread (the owner is a guest
/// there), or the window running its world in the frame (`--in-frame`). Not a client: on any server, single
/// player's own thread included, that server runs Essentials.
pub(super) fn serves(game: &super::Game<'_>) -> bool {
    ess_core::serves_world(game.remote.is_some(), game.native_window(), game.title.is_none())
}

/// The window's own player when it runs the world in the frame. Everywhere else players are guests.
pub(super) fn host_uuid(game: &mut super::Game<'_>) -> Option<Uuid> {
    // While a guest's turn runs, `game.player` holds that guest and the host is still there.
    let host = game.native_window() && game.remote.is_none() && (game.player.is_some() || game.lan_acting_uuid.is_some());
    host.then(|| horizon_client::lan::playerdata::ints_uuid(game.level.ensure_player_uuid()))
}

/// Starts Essentials if it isn't running for this world. The window's thread can open one world after another
/// in the frame: the next world gets its own Essentials. (A server thread lives and dies with its world.)
fn ensure_started(game: &super::Game<'_>) {
    let dir = data_dir(game);
    if STARTED.with_borrow(|s| *s) {
        if DATA_DIR.with_borrow(|d| d.as_ref() == Some(&dir)) {
            return;
        }
        // None while a call holds it: that call's world is this one, so nothing to switch from yet.
        let Some(mut old) = ESS.with_borrow_mut(Option::take) else { return };
        old.users.save();
        ONLINE.with_borrow_mut(Vec::clear);
        QUEUE.with_borrow_mut(Vec::clear);
    }
    ESS.with_borrow_mut(|slot| *slot = Some(Ess::new(&dir)));
    STARTED.with_borrow_mut(|s| *s = true);
    DATA_DIR.with_borrow_mut(|d| *d = Some(dir));
}

/// Queue an Essentials command for the next tick when Essentials claims its label.
/// A console command may come before the first tick: start Essentials here then.
pub(super) fn queue_command(game: &mut super::Game<'_>, sender: ess_core::Sender, command: &str) -> bool {
    if !serves(game) || RUNNING_VANILLA.with_borrow(|r| *r) {
        return false;
    }
    ensure_started(game);
    let claims = ESS.with_borrow(|ess| ess.as_ref().is_some_and(|e| e.claims(command)));
    if !claims {
        return false;
    }
    QUEUE.with_borrow_mut(|q| q.push((sender, command.to_string())));
    true
}

/// A command typed by a player or the console, before vanilla's dispatcher. The client also reaches
/// `native_command` before sending a command to its server, so only a game serving its world claims it.
pub(super) fn on_command(game: &mut super::Game<'_>, command: &str, ran: &mut bool) {
    let host = host_uuid(game);
    let sender = ess_core::command_sender(game.lan_acting_uuid, host);
    if queue_command(game, sender, command) {
        *ran = true;
    }
}

/// A guest's command on a server game, heard at the top of `Game::guest_command`
/// (`native_player_command`): claim it for Essentials and stop the vanilla run.
pub(super) fn on_player_command(game: &mut super::Game<'_>, player: u128, command: &str, canceled: &mut bool) {
    if queue_command(game, ess_core::Sender::Player(player), command) {
        *canceled = true;
    }
}

/// A dedicated console (or RCON) line, heard before the dispatcher
/// (`native_console_command`): claim it for Essentials and stop the vanilla run.
pub(super) fn on_console_command(game: &mut super::Game<'_>, command: &str, canceled: &mut bool) {
    if queue_command(game, ess_core::Sender::Console, command) {
        *canceled = true;
    }
}

/// Once per server tick: start Essentials, notice joins and quits, run queued commands, tick.
pub(super) fn on_tick(game: &mut super::Game<'_>) {
    if !serves(game) {
        return;
    }
    ensure_started(game);
    let Some(mut ess) = ESS.with_borrow_mut(Option::take) else {
        return;
    };
    {
        let mut host = GameHost { game: &mut *game };
        let online = host.online();
        let before = ONLINE.with_borrow(|o| o.clone());
        for p in online.iter().filter(|p| !before.contains(p)) {
            ess.on_join(&mut host, *p);
        }
        for p in before.iter().filter(|p| !online.contains(p)) {
            ess.on_quit(&mut host, *p);
        }
        ONLINE.with_borrow_mut(|o| *o = online);
        for (sender, line) in QUEUE.with_borrow_mut(std::mem::take) {
            ess.dispatch(&mut host, sender, &line);
        }
        ess.on_tick(&mut host);
    }
    ESS.with_borrow_mut(|slot| *slot = Some(ess));
}

/// Runs `f` with the running Essentials and a host over `game` (for area hooks: chat, death, blocks...).
/// None before Essentials started or while another Essentials call is in progress.
pub(super) fn with_ess<T>(game: &mut super::Game<'_>, f: impl FnOnce(&mut Ess, &mut GameHost) -> T) -> Option<T> {
    if !serves(game) {
        return None;
    }
    let mut ess = ESS.with_borrow_mut(Option::take)?;
    let out = {
        let mut host = GameHost { game: &mut *game };
        f(&mut ess, &mut host)
    };
    ESS.with_borrow_mut(|slot| *slot = Some(ess));
    Some(out)
}

/// `<server>/essentials` on a dedicated server, `<world>/essentials` in single player.
fn data_dir(game: &super::Game<'_>) -> std::path::PathBuf {
    server_root(game).join("essentials")
}

/// The dedicated server's folder, or the singleplayer world's. (Not `options.dedicated`: single player's server
/// thread sets it too.)
fn server_root(game: &super::Game<'_>) -> std::path::PathBuf {
    if game.options.execution_role == super::execution_role::ExecutionRole::DedicatedServer {
        std::env::current_dir().unwrap_or_default()
    } else {
        game.world_root.clone()
    }
}

/// Styled spans as a chat component (JSON, as the protocol's NBT form expects).
pub(super) fn component(spans: &[Span]) -> Value {
    let extra: Vec<Value> = spans.iter().map(|s| span_json(&s.text, &s.style)).collect();
    match extra.len() {
        0 => json!({"text": ""}),
        _ => json!({"text": "", "extra": extra}),
    }
}

fn span_json(text: &str, style: &Style) -> Value {
    let mut o = serde_json::Map::new();
    o.insert("text".into(), json!(text));
    if let Some(c) = &style.color {
        o.insert("color".into(), json!(c));
    }
    for (key, on) in [("bold", style.bold), ("italic", style.italic), ("underlined", style.underlined), ("strikethrough", style.strikethrough), ("obfuscated", style.obfuscated)] {
        if on {
            o.insert(key.into(), json!(true));
        }
    }
    // Chat text never inherits italics from item names: say so only when asked.
    if let Some((action, value)) = &style.click {
        let field = match action.as_str() {
            "open_url" => "url",
            "change_page" => "page",
            "copy_to_clipboard" => "value",
            _ => "command",
        };
        o.insert("click_event".into(), json!({"action": action, field: value}));
    }
    if let Some(hover) = &style.hover {
        o.insert("hover_event".into(), json!({"action": "show_text", "value": hover}));
    }
    Value::Object(o)
}

pub(super) fn nbt(spans: &[Span]) -> horizon_core::nbt::Tag {
    horizon_client::lan::data::component_nbt(&component(spans))
}

impl GameHost<'_, '_> {
    pub(super) fn hub(&self) -> Option<&horizon_client::lan::hub::Hub> {
        self.game.lan.as_ref().map(|h| &h.hub)
    }
    pub(super) fn hub_mut(&mut self) -> Option<&mut horizon_client::lan::hub::Hub> {
        self.game.lan.as_mut().map(|h| &mut h.hub)
    }
    /// A placed player's index in the hub.
    pub(super) fn index(&self, player: Uuid) -> Option<usize> {
        self.hub()?.guests.iter().position(|g| g.uuid == player && g.placed)
    }
    pub(super) fn guest(&self, player: Uuid) -> Option<&horizon_client::lan::guest::Guest> {
        self.hub()?.guests.iter().find(|g| g.uuid == player && g.placed)
    }
    pub(super) fn update_guest<T>(&mut self, player: Uuid, f: impl FnOnce(&mut horizon_client::lan::guest::Guest) -> T) -> Option<T> {
        self.hub_mut()?.guests.update_by_uuid(player, |g| g.placed, f)
    }
    pub(super) fn conn(&self, player: Uuid) -> Option<u32> {
        self.guest(player).map(|g| g.conn)
    }
    /// Whether `player` is the window's own player, in a world running in the frame.
    pub(super) fn is_host(&mut self, player: Uuid) -> bool {
        host_uuid(self.game) == Some(player)
    }
    /// Whether `player` owns this singleplayer world: the in-frame host, or the server thread's owner guest.
    fn is_owner(&mut self, player: Uuid) -> bool {
        self.is_host(player) || self.game.serving.as_ref().is_some_and(|s| s.owner == player)
    }
    /// Runs a vanilla command line with the hook kept out (Essentials overrides several vanilla names).
    pub(super) fn vanilla<T>(&mut self, f: impl FnOnce(&mut super::Game<'_>) -> T) -> T {
        RUNNING_VANILLA.with_borrow_mut(|r| *r = true);
        let out = f(self.game);
        RUNNING_VANILLA.with_borrow_mut(|r| *r = false);
        out
    }
}

impl Host for GameHost<'_, '_> {
    // ----- Core (this file) ---------------------------------------------------------------------------
    fn now_millis(&mut self) -> i64 {
        std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |d| d.as_millis() as i64)
    }
    fn online(&mut self) -> Vec<Uuid> {
        let mut online: Vec<Uuid> = self.hub().map(|h| h.guests.iter().filter(|g| g.placed).map(|g| g.uuid).collect()).unwrap_or_default();
        online.extend(host_uuid(self.game));
        online
    }
    fn name(&mut self, player: Uuid) -> Option<String> {
        if self.is_host(player) {
            return Some(self.game.options.player_name());
        }
        self.hub()?.guests.iter().find(|g| g.uuid == player).map(|g| g.name.clone())
    }
    fn lookup(&mut self, name: &str) -> Option<(Uuid, String)> {
        if let Some(g) = self.hub().and_then(|h| h.guests.iter().find(|g| g.name.eq_ignore_ascii_case(name))) {
            return Some((g.uuid, g.name.clone()));
        }
        if let Some(host) = host_uuid(self.game) {
            let own = self.game.options.player_name();
            if own.eq_ignore_ascii_case(name) {
                return Some((host, own));
            }
        }
        self.admin_lookup(name)
    }
    fn op_level(&mut self, player: Uuid) -> u8 {
        if self.is_owner(player) {
            return ess_core::HOST_OP_LEVEL;
        }
        self.guest(player).map_or(0, |g| g.permission)
    }
    fn address(&mut self, player: Uuid) -> Option<String> {
        if self.is_host(player) {
            return Some("127.0.0.1".to_string());
        }
        self.guest(player).map(|g| g.address.ip().to_string())
    }
    fn kick(&mut self, player: Uuid, reason: &[Span]) {
        let tag = nbt(reason);
        if let (Some(conn), Some(hub)) = (self.conn(player), self.hub_mut()) {
            hub.kick(conn, tag);
        }
    }
    fn send(&mut self, to: Sender, text: &[Span]) {
        match to {
            Sender::Console => {
                let line = crate::game::ess_text::plain(text);
                if self.game.options.dedicated.is_some() {
                    super::dedicated::log("INFO", &line);
                } else {
                    ::log::info!("[Essentials] {line}");
                }
            }
            Sender::Player(p) if self.is_host(p) => {
                self.game.system_message(horizon_client::scoreboard::comp_text(&component(text)));
            }
            Sender::Player(p) => {
                let content = nbt(text);
                if let (Some(conn), Some(hub)) = (self.conn(p), self.hub()) {
                    hub.send_to(conn, &C::SystemChat(play::SystemChat { content, overlay: false }));
                }
            }
        }
    }
    fn action_bar(&mut self, player: Uuid, text: &[Span]) {
        if self.is_host(player) {
            self.game.titles.set_overlay(horizon_client::scoreboard::comp_text(&component(text)), false);
            return;
        }
        let content = nbt(text);
        if let (Some(conn), Some(hub)) = (self.conn(player), self.hub()) {
            hub.send_to(conn, &C::SystemChat(play::SystemChat { content, overlay: true }));
        }
    }
    fn location(&mut self, player: Uuid) -> Option<Loc> {
        if self.is_host(player) {
            // During a guest's turn `game.player` holds that guest.
            if self.game.lan_acting_uuid.is_some() {
                return None;
            }
            let world = self.game.dim.id().to_owned();
            let p = self.game.player.as_ref()?;
            return Some(Loc { world, x: p.position.x, y: p.position.y, z: p.position.z, yaw: p.yaw, pitch: p.pitch });
        }
        let g = self.guest(player)?;
        Some(Loc { world: g.dimension.as_str().to_owned(), x: g.position[0], y: g.position[1], z: g.position[2], yaw: g.yaw, pitch: g.pitch })
    }
    fn teleport(&mut self, player: Uuid, to: &Loc) -> bool {
        if self.is_host(player) {
            // During a guest's turn `@s` would be that guest.
            if self.game.lan_acting_uuid.is_some() {
                return false;
            }
            // Vanilla's teleport handles the window's level switch, in any dimension. Its feedback stays out of chat.
            let line = format!("execute in {} run tp @s {} {} {} {} {}", to.world, to.x, to.y, to.z, to.yaw, to.pitch);
            return self.console_command(&line).0;
        }
        let Some(i) = self.index(player) else { return false };
        let at = [to.x, to.y, to.z];
        let same = self.hub().is_some_and(|h| h.guests[i].dimension == to.world);
        if same {
            if let Some(hub) = self.hub_mut() {
                hub.guests.update(i, |g| { g.yaw = to.yaw; g.pitch = to.pitch; });
                hub.teleport(i, Some(at));
            }
        } else {
            let Some(name) = self.name(player) else { return false };
            let line = format!("execute in {} run tp {name} {} {} {} {} {}", to.world, at[0], at[1], at[2], to.yaw, to.pitch);
            return self.console_command(&line).0;
        }
        true
    }
    fn console_command(&mut self, line: &str) -> (bool, Vec<String>) {
        let line = line.trim_start_matches('/').to_string();
        self.vanilla(|g| {
            g.chat_capture = Some(Vec::new());
            let ok = g.as_console(|g| g.run_command(&line));
            let lines = g.chat_capture.take().unwrap_or_default().iter().map(|t| t.plain()).collect();
            (ok, lines)
        })
    }
    fn player_command(&mut self, player: Uuid, line: &str, op: bool) -> (bool, Vec<String>) {
        if self.is_host(player) {
            // The window's commands run as its player, their feedback on its chat.
            let line = line.trim_start_matches('/').to_string();
            let ok = self.vanilla(|g| if op { g.as_console(|g| g.run_command(&line)) } else { g.run_command(&line) });
            return (ok, Vec::new());
        }
        let Some(g) = self.guest(player) else { return (false, Vec::new()) };
        let command = super::lan_actions::GuestCommand {
            conn: g.conn,
            command: line.trim_start_matches('/').to_string(),
            permission: if op { 4 } else { g.permission },
            integrated: self.game.options.dedicated.is_none(),
            quiet: false,
        };
        let ok = self.vanilla(|g| g.run_guest_command(command));
        (ok, Vec::new())
    }
    fn server_dir(&mut self) -> std::path::PathBuf {
        server_root(self.game)
    }

    // ----- Area: tp (mixins/ess-tp/ess_glue_tp.rs) ----------------------------------------------------
    fn world_spawn(&mut self, world: &str) -> Option<Loc> {
        self.tp_world_spawn(world)
    }
    fn set_world_spawn(&mut self, at: &Loc) {
        self.tp_set_world_spawn(at)
    }
    fn bed_spawn(&mut self, player: Uuid) -> Option<Loc> {
        self.tp_bed_spawn(player)
    }
    fn block(&mut self, world: &str, pos: [i32; 3]) -> Option<String> {
        self.tp_block(world, pos)
    }
    fn set_block(&mut self, world: &str, pos: [i32; 3], state: &str) -> bool {
        self.tp_set_block(world, pos, state)
    }
    fn highest_y(&mut self, world: &str, x: i32, z: i32) -> Option<i32> {
        self.tp_highest_y(world, x, z)
    }
    fn height_range(&mut self, world: &str) -> (i32, i32) {
        self.tp_height_range(world)
    }
    fn target_block(&mut self, player: Uuid, max: f64) -> Option<[i32; 3]> {
        self.tp_target_block(player, max)
    }
    fn biome(&mut self, world: &str, pos: [i32; 3]) -> Option<String> {
        self.tp_biome(world, pos)
    }

    // ----- Area: social (mixins/ess-social/ess_glue_social.rs) -------------------------------------------
    fn broadcast(&mut self, text: &[Span]) {
        self.social_broadcast(text)
    }
    fn chat_as(&mut self, player: Uuid, text: &[Span]) {
        self.social_chat_as(player, text)
    }
    fn set_display_name(&mut self, player: Uuid, name: Option<&[Span]>) {
        self.social_set_display_name(player, name)
    }
    fn set_tab_name(&mut self, player: Uuid, name: Option<&[Span]>) {
        self.social_set_tab_name(player, name)
    }
    fn set_motd(&mut self, motd: &[Span]) {
        self.social_set_motd(motd)
    }

    // ----- Area: admin (mixins/ess-admin/ess_glue_admin.rs) ---------------------------------------------
    fn set_hidden(&mut self, player: Uuid, hidden: bool, seers: &[Uuid]) {
        self.admin_set_hidden(player, hidden, seers)
    }
    fn bans(&mut self, ip: bool) -> Vec<ess_core::Ban> {
        self.admin_bans(ip)
    }
    fn ban(&mut self, ip: bool, ban: &ess_core::Ban) {
        self.admin_ban(ip, ban)
    }
    fn unban(&mut self, ip: bool, target: &str) -> bool {
        self.admin_unban(ip, target)
    }
    fn stats(&mut self) -> ServerStats {
        self.admin_stats()
    }
    fn max_players(&mut self) -> usize {
        self.admin_max_players()
    }
    fn statistic(&mut self, player: Uuid, stat: &str) -> i64 {
        self.admin_statistic(player, stat)
    }

    // ----- Area: items (mixins/ess-items/ess_glue_items.rs) ----------------------------------------------
    fn inventory(&mut self, player: Uuid) -> Vec<Option<Item>> {
        self.items_inventory(player)
    }
    fn set_slot(&mut self, player: Uuid, slot: usize, item: Option<Item>) {
        self.items_set_slot(player, slot, item)
    }
    fn held_slot(&mut self, player: Uuid) -> usize {
        self.items_held_slot(player)
    }
    fn ender_chest(&mut self, player: Uuid) -> Vec<Option<Item>> {
        self.items_ender_chest(player)
    }
    fn set_ender_slot(&mut self, player: Uuid, slot: usize, item: Option<Item>) {
        self.items_set_ender_slot(player, slot, item)
    }
    fn open_container(&mut self, player: Uuid, container: &ess_core::Container) -> bool {
        self.items_open_container(player, container)
    }
    fn open_station(&mut self, player: Uuid, station: Station) -> bool {
        self.items_open_station(player, station)
    }
    fn close_container(&mut self, player: Uuid) {
        self.items_close_container(player)
    }
    fn drop_item(&mut self, at: &Loc, item: &Item) {
        self.items_drop_item(at, item)
    }
    fn item_ids(&mut self) -> Vec<String> {
        self.items_item_ids()
    }
    fn max_stack(&mut self, item: &str) -> i32 {
        self.items_max_stack(item)
    }
    fn max_damage(&mut self, item: &str) -> i32 {
        self.items_max_damage(item)
    }
    fn enchantments(&mut self) -> Vec<(String, i32)> {
        self.items_enchantments()
    }

    // ----- Area: economy (mixins/ess-economy/ess_glue_economy.rs) ----------------------------------------
    fn sign_lines(&mut self, world: &str, pos: [i32; 3]) -> Option<[String; 4]> {
        self.economy_sign_lines(world, pos)
    }
    fn set_sign_lines(&mut self, world: &str, pos: [i32; 3], lines: &[String; 4]) -> bool {
        self.economy_set_sign_lines(world, pos, lines)
    }

    // ----- Area: world (mixins/ess-world/ess_glue_world.rs) ----------------------------------------------
    fn game_mode(&mut self, player: Uuid) -> GameMode {
        self.world_game_mode(player)
    }
    fn set_game_mode(&mut self, player: Uuid, mode: GameMode) {
        self.world_set_game_mode(player, mode)
    }
    fn health(&mut self, player: Uuid) -> (f64, f64) {
        self.world_health(player)
    }
    fn set_health(&mut self, player: Uuid, health: f64) {
        self.world_set_health(player, health)
    }
    fn food(&mut self, player: Uuid) -> (i32, f32) {
        self.world_food(player)
    }
    fn set_food(&mut self, player: Uuid, food: i32, saturation: f32) {
        self.world_set_food(player, food, saturation)
    }
    fn set_fire_ticks(&mut self, player: Uuid, ticks: i32) {
        self.world_set_fire_ticks(player, ticks)
    }
    fn fire_ticks(&mut self, player: Uuid) -> i32 {
        self.world_fire_ticks(player)
    }
    fn set_freeze_ticks(&mut self, player: Uuid, ticks: i32) {
        self.world_set_freeze_ticks(player, ticks)
    }
    fn exp(&mut self, player: Uuid) -> i64 {
        self.world_exp(player)
    }
    fn set_exp(&mut self, player: Uuid, total: i64) {
        self.world_set_exp(player, total)
    }
    fn flying(&mut self, player: Uuid) -> bool {
        self.world_flying(player)
    }
    fn set_allow_flight(&mut self, player: Uuid, allow: bool) {
        self.world_set_allow_flight(player, allow)
    }
    fn allow_flight(&mut self, player: Uuid) -> bool {
        self.world_allow_flight(player)
    }
    fn set_flying(&mut self, player: Uuid, flying: bool) {
        self.world_set_flying(player, flying)
    }
    fn set_fly_speed(&mut self, player: Uuid, speed: f32) {
        self.world_set_fly_speed(player, speed)
    }
    fn set_walk_speed(&mut self, player: Uuid, speed: f32) {
        self.world_set_walk_speed(player, speed)
    }
    fn set_invulnerable(&mut self, player: Uuid, invulnerable: bool) {
        self.world_set_invulnerable(player, invulnerable)
    }
    fn set_player_time(&mut self, player: Uuid, time: Option<(i64, bool)>) {
        self.world_set_player_time(player, time)
    }
    fn set_player_weather(&mut self, player: Uuid, downfall: Option<bool>) {
        self.world_set_player_weather(player, downfall)
    }
    fn entity_types(&mut self) -> Vec<String> {
        self.world_entity_types()
    }
    fn world_time(&mut self, world: &str) -> i64 {
        self.world_world_time(world)
    }
    fn set_world_time(&mut self, world: &str, time: i64) {
        self.world_set_world_time(world, time)
    }
    fn weather(&mut self, world: &str) -> (bool, bool) {
        self.world_weather(world)
    }
    fn set_weather(&mut self, world: &str, rain: bool, thunder: bool, duration: Option<i32>) {
        self.world_set_weather(world, rain, thunder, duration)
    }
    fn spawn_entity(&mut self, kind: &str, at: &Loc, snbt: Option<&str>) -> bool {
        self.world_spawn_entity(kind, at, snbt)
    }
    fn strike_lightning(&mut self, at: &Loc, effect_only: bool) {
        self.world_strike_lightning(at, effect_only)
    }
    fn remove_entities(&mut self, world: &str, center: Option<&Loc>, radius: Option<f64>, kinds: &[String]) -> usize {
        self.world_remove_entities(world, center, radius, kinds)
    }

    // ----- Area extensions: Host methods an area added (delegate to its ess_glue_<area> functions) ----
    // ---- area tp ----
    fn is_dead(&mut self, player: Uuid) -> bool {
        self.tp_is_dead(player)
    }
    // ---- end tp ----
    // ---- area social ----
    // ---- end social ----
    // ---- area admin ----
    fn whitelisted(&mut self, player: Uuid) -> bool {
        self.admin_whitelisted(player)
    }
    fn first_played(&mut self, player: Uuid) -> Option<i64> {
        self.admin_first_played(player)
    }
    // ---- end admin ----
    // ---- area items ----
    fn recipes(&mut self) -> Vec<Value> {
        self.items_recipes()
    }
    fn can_enchant(&mut self, item: &str, enchantment: &str) -> bool {
        self.items_can_enchant(item, enchantment)
    }
    fn closed_containers(&mut self) -> Vec<(Uuid, String, Vec<Option<Item>>)> {
        self.items_closed_containers()
    }
    fn opened_containers(&mut self) -> Vec<(Uuid, String, usize)> {
        self.items_opened_containers()
    }
    fn set_container_policy(&mut self, player: Uuid, tag: &str, allowed: Vec<bool>) {
        self.items_set_container_policy(player, tag, allowed)
    }
    fn item_uses(&mut self) -> Vec<(Uuid, usize, Item, bool, bool)> {
        self.items_item_uses()
    }
    // ---- end items ----
    // ---- area economy ----
    fn sneaking(&mut self, player: Uuid) -> bool {
        self.economy_sneaking(player)
    }
    fn item_is_block(&mut self, item: &str) -> bool {
        self.economy_item_is_block(item)
    }
    // ---- end economy ----
    // ---- area world ----
    fn speeds(&mut self, player: Uuid) -> (f32, f32) {
        self.world_speeds(player)
    }
    fn set_statistic(&mut self, player: Uuid, stat: &str, value: i64) {
        self.world_set_statistic(player, stat, value)
    }
    fn http_request(&mut self, id: u64, method: &str, url: &str, headers: &[(String, String)], body: Option<&str>) {
        self.world_http_request(id, method, url, headers, body)
    }
    fn http_poll(&mut self) -> Vec<(u64, u16, String)> {
        self.world_http_poll()
    }
    fn tcp_open(&mut self, id: u64, host: &str, port: u16, tls: bool) {
        self.world_tcp_open(id, host, port, tls)
    }
    fn tcp_send(&mut self, id: u64, data: &[u8]) {
        self.world_tcp_send(id, data)
    }
    fn tcp_close(&mut self, id: u64) {
        self.world_tcp_close(id)
    }
    fn tcp_poll(&mut self) -> Vec<(u64, Vec<u8>)> {
        self.world_tcp_poll()
    }
    // ---- end world ----
}
