// A command reached the engine's tree: hand Essentials' own roots back to Essentials.
fn ess_run_mod_command(game: &mut crate::game::Game<'_>, command: &mod_api::CommandInvocation, ran: &mut bool) {
    crate::game::ess_glue_commands::run(game, command, ran);
}
