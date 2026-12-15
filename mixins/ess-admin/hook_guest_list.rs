// Cancellable HEAD of Game::guest_command: a guest's `/list` is answered by Horizon's own ListPlayersCommand
// before any mod sees it. It is claimed into Essentials' queue instead, so it reaches Essentials' /list
// (or vanilla's /list when Essentials leaves the label).
fn ess_admin_guest_list(
    game: &mut crate::game::Game<'_>,
    conn: u32,
    command: &str,
) -> core::ops::ControlFlow<()> {
    let line = command.trim_start_matches('/');
    if line.split(' ').next() != Some("list") || line == "list uuids" {
        return core::ops::ControlFlow::Continue(());
    }
    if crate::game::ess_glue_admin::claim_list(game, conn, line) {
        return core::ops::ControlFlow::Break(());
    }
    core::ops::ControlFlow::Continue(())
}
