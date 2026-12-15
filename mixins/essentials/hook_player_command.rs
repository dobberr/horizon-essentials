// Runs first in native_player_command, which a server game fires at the top of every guest command:
// Essentials claims the labels it owns and the vanilla run is canceled.
fn ess_player_command(game: &mut crate::game::Game<'_>, player: u128, command: &str, canceled: &mut bool) {
    crate::game::ess_glue::on_player_command(game, player, command, canceled);
}
