// RETURN of Guest::abilities_packet: a player Essentials lets fly (the `essentials:fly` modifier on their body) may
// fly outside creative, and is told when they fly.
fn ess_fly_flags(guest: &Guest, value: play::Clientbound) -> play::Clientbound {
    let allowed = guest
        .motion
        .as_ref()
        .is_some_and(|m| m.attributes.instances().any(|(_, _, i)| i.modifier("essentials:fly").is_some()));
    if !allowed {
        return value;
    }
    match value {
        play::Clientbound::PlayerAbilities(mut packet) => {
            packet.flags |= 4;
            if guest.abilities.flying {
                packet.flags |= 2;
            }
            play::Clientbound::PlayerAbilities(packet)
        }
        other => other,
    }
}
