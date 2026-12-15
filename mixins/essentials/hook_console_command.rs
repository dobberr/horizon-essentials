// Runs first in Game::console_line_allowed, which a dedicated server asks before its dispatcher reads a
// console or RCON line: Essentials claims the labels it owns and the line is refused to vanilla.
fn ess_console_command(game: &mut crate::game::Game<'_>, line: &str) -> core::ops::ControlFlow<bool> {
    let mut canceled = false;
    crate::game::ess_glue::on_console_command(game, line, &mut canceled);
    if canceled {
        core::ops::ControlFlow::Break(false)
    } else {
        core::ops::ControlFlow::Continue(())
    }
}
