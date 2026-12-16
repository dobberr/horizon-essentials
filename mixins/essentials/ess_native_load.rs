// Support module inside horizon-mod-host's native_libraries module (full-source
// builds only; pack.py drops it from the .hmod): loads the checked native
// libraries listed in native-mods.json beside the executable, exactly as the
// fixed-executable entry (native_libraries::main) does, and hands their entries
// to the caller. Refuses startup on any load/identity failure, like main does.
static ENTERED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// True when main_with was already intercepted once (our own re-entry).
pub fn enter_once() -> bool {
    ENTERED.swap(true, std::sync::atomic::Ordering::SeqCst)
}

pub fn load_for_game(
) -> (Vec<mod_api::ModEntry>, Vec<mod_api::__private::native::SlotListener>, Vec<mod_api::__private::native::BuiltMod>) {
    let exe = std::env::current_exe().expect("executable path");
    let folder = exe.parent().expect("executable parent");
    let libraries = match super::load(folder) {
        Ok(libraries) => libraries,
        Err(error) => {
            eprintln!("Horizon: refusing native startup: {error}");
            std::process::exit(1);
        }
    };
    let mut installs = Vec::new();
    for library in &libraries {
        installs.extend((library.installs)());
    }
    horizon_client::entry::installed(&installs);
    let mut entries = Vec::new();
    let mut slots = Vec::new();
    let mut built = Vec::new();
    for library in libraries {
        entries.extend((library.entries)());
        slots.extend((library.slots)());
        built.extend_from_slice(library.built);
    }
    (entries, slots, built)
}
