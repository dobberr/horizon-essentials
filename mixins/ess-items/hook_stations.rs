// Portable workstations (/anvil, /loom...) are out of the play state while the stations' block checks run.
fn ess_items_stations(game: &mut crate::game::Game<'_>) {
    if let Some(host) = game.lan.as_mut() {
        crate::game::ess_glue_items::hide_portable_stations(host);
    }
}
