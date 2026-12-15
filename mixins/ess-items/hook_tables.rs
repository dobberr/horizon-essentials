// The next call after lan_stations_tick: the portable workstations come back.
fn ess_items_tables(game: &mut crate::game::Game<'_>) {
    if let Some(host) = game.lan.as_mut() {
        crate::game::ess_glue_items::restore_portable_stations(host);
    }
}
