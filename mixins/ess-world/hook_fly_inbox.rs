// HEAD of Hub::tick_level, before the inboxes are processed: a survival player Essentials lets fly starts and
// stops flying with their client (handlePlayerAbilities only accepts creative and spectator flight).
fn ess_fly_inbox(hub: &mut Hub) {
    fn packet(item: &InboxItem) -> Option<&play::Serverbound> {
        match item {
            InboxItem::Packet(packet, _) | InboxItem::Kept(packet, _) => Some(packet),
            InboxItem::Raw(..) => None,
        }
    }

    hub.guests.update_all(|g| {
        if g.creative() || g.spectator() || !g.inbox.iter().any(|p| matches!(packet(p), Some(S::PlayerAbilities(_)))) {
            return;
        }
        let allowed = g
            .motion
            .as_ref()
            .is_some_and(|m| m.attributes.instances().any(|(_, _, inst)| inst.modifier("essentials:fly").is_some()));
        if !allowed {
            return;
        }
        let mut flying = g.abilities.flying;
        g.inbox.retain(|p| match packet(p) {
            Some(S::PlayerAbilities(a)) => {
                flying = a.flags & 2 != 0;
                false
            }
            _ => true,
        });
        g.abilities.flying = flying;
    });
}
