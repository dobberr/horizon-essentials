// Before a guest uses their held item on a block: the stack as it was (unlimited items).
fn ess_items_use(game: &crate::game::Game<'_>, gi: usize) {
    if let Some(host) = game.lan.as_ref() {
        crate::game::ess_glue_items::before_use(host, gi);
    }
}
