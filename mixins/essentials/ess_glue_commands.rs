// Essentials keeps its commands in its own dispatcher, so other mods (chat-guard's punishment
// bridge, for one) can neither see them through the engine's command tree nor run them through
// it. These two functions bridge the punishment commands both ways: they are registered in the
// session's tree, and a line that arrives through the tree goes back to Essentials.

use super::Game;
use super::ess_glue;

/// The Essentials command roots bridged into the engine's tree. Essentials parses its own
/// arguments (permissions, usage errors and all), so one greedy tail serves every usage.
const BRIDGED: &[&str] = &["mute", "tempban"];

/// Adds each bridged root to the session's command tree (`register_commands`), as
/// `<root> [args:text]`: the bare command and the command with anything after it.
pub(super) fn register_commands(commands: &mut Vec<mod_api::Command>) {
    for root in BRIDGED {
        let usage = format!("{root} [args:text]");
        commands.push(mod_api::Command::new(&usage));
    }
}

/// A command that reached the engine's tree (`run_mod_command`): when it is one of the
/// bridged roots, Essentials takes it, through the same queue as every command it runs.
pub(super) fn run(game: &mut Game<'_>, command: &mod_api::CommandInvocation, ran: &mut bool) {
    let Some(root) = command.literals.first() else {
        return;
    };
    if !BRIDGED.contains(&root.as_str()) {
        return;
    }
    let mut line = command.literals.join(" ");
    for argument in &command.arguments {
        if let mod_api::CommandArgumentValue::String(text) = &argument.value {
            line.push(' ');
            line.push_str(text);
        }
    }
    ess_glue::on_command(game, &line, ran);
}
