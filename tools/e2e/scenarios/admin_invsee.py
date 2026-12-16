import time


def _wait_for(bot, pred, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for e in bot.lines:
            if pred(e):
                return e
        time.sleep(0.2)
    return None


def _has_sword(events):
    return any("1050" in str(e) for e in events)


def test_invsee_close_keeps_items(t):
    alice = t.bot("Alice")
    bob = t.bot("Bob")
    t.console("op Alice")
    t.wait_log(r"Made Alice a server operator|Opped Alice")
    t.console("give Bob minecraft:diamond_sword 1")
    t.console("give Bob minecraft:iron_chestplate 1")
    got = _wait_for(bob, lambda e: "1050" in str(e))
    assert got, f"bob never received the sword; events={bob.lines[-12:]}"
    alice.cmd("/invsee Bob")
    opened = _wait_for(alice, lambda e: e.get("ev") == "open")
    assert opened, f"invsee never opened: {alice.lines[-5:]}"
    container = opened["container"]
    assert _wait_for(alice, lambda e: e.get("ev") == "slots" and _has_sword([e])), "invsee view lacks sword"
    alice._send({"op": "close", "container": container})
    time.sleep(3)
    alice.cmd("/invsee Bob")
    opened2 = _wait_for(alice, lambda e: e.get("ev") == "open" and e.get("container") != container)
    assert opened2, "second invsee never opened"
    time.sleep(2)
    views = [e for e in alice.lines if e.get("ev") == "slots" and e.get("container") == opened2["container"]]
    assert views and _has_sword(views), f"invsee close wiped the target: {views[-1:] }"
