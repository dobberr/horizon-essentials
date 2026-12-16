// Adds Essentials' bridged usages to the session's command tree, so mods can see them.
fn ess_register_commands(commands: &mut Vec<mod_api::Command>) {
    crate::game::ess_glue_commands::register_commands(commands);
}
