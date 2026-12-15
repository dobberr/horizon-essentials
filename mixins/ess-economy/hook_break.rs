// Runs first in break_block_as_player: the block_break listeners may keep the block (Break(Ok(false))).
fn ess_economy_break(game: &mut crate::game::Game<'_>, pos: [i32; 3]) -> ::core::ops::ControlFlow<Result<bool>> {
    if crate::game::ess_glue_economy::on_break(game, pos) {
        return ::core::ops::ControlFlow::Break(Ok(false));
    }
    ::core::ops::ControlFlow::Continue(())
}
