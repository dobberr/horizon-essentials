#!/usr/bin/env python3
"""Packages horizon-essentials into a Horizon native mod (.hmod) archive.

A native mod bundle (.hmod) is a zip archive checked by horizon-mod-package:
  - horizon-mod.toml at the zip root (the only manifest)
  - Cargo.toml + src/lib.rs (the mod crate; all behaviour lives in the
    [[native.mixin]] helpers and [[native.module]] support modules below)
  - all mixin helpers and support/third-party module sources under src/
  - <= 512 entries, <= 64 MiB expanded size (enforced by the Rust reader)
  - manifest id matching [a-z0-9_]{1,64}, api = "0.2", capabilities = ["registries"]

The seven area bundles in mixins/ are combined into one package, exactly as
the standalone dedicated server is built from them by tools/horizon.py.

Usage:
  python3 tools/pack.py                     # builds horizon_essentials.hmod in dist/
  python3 tools/pack.py --versioned         # outputs horizon_essentials-<version>.hmod
  python3 tools/pack.py --verify-engine     # also verify with Rust horizon_mod_package::index::native
"""
import argparse
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
COMPAT_FILE = ROOT / "compatibility.json"
MIXINS_DIR = ROOT / "mixins"

MAX_ENTRIES = 512
MAX_EXPANDED_BYTES = 64 * 1024 * 1024  # 64 MiB
MOD_ID = "horizon_essentials"
AREAS = ["essentials", "ess-tp", "ess-social", "ess-admin", "ess-items", "ess-economy", "ess-world"]


def load_compatibility() -> dict:
    if not COMPAT_FILE.exists():
        raise FileNotFoundError(f"Missing compatibility.json at {COMPAT_FILE}")
    data = json.loads(COMPAT_FILE.read_text(encoding="utf-8"))
    for key in ("horizon_revision", "horizon_mixins_revision"):
        if not is_revision(data.get(key, "")):
            raise ValueError(f"Invalid {key} in compatibility.json: {data.get(key)}")
    return data


def is_revision(val: str) -> bool:
    return len(val) == 40 and all(c in "0123456789abcdef" for c in val.lower())


def valid_id(mod_id: str) -> bool:
    """Matches [a-z0-9_]{1,64} from horizon_mod_package::manifest::valid_mod_id."""
    return 1 <= len(mod_id) <= 64 and all(c.isascii() and (c.islower() or c.isdigit() or c == "_") for c in mod_id)


def toml_val(v) -> str:
    """Formats a value for simple TOML serialization."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        escaped = v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
        return f'"{escaped}"'
    if isinstance(v, list):
        return "[" + ", ".join(toml_val(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {toml_val(val)}" for k, val in v.items()) + " }"
    raise TypeError(f"Unsupported TOML value type: {type(v)}")


def dump_manifest(compat: dict, version: str, mixins: list, modules: list) -> str:
    lines = [
        f'id = "{MOD_ID}"',
        'name = "Horizon Essentials"',
        f"version = {toml_val(version)}",
        'description = "EssentialsX for Horizon: homes, warps, kits, economy, chat and moderation, for unmodified vanilla clients."',
        "authors = []",
        'license = "GPL-3.0-only"',
        'api = "0.2"',
        'side = "both"',
        'capabilities = ["registries"]',
        "",
        "[native]",
        'game = "26.3"',
        f"horizon = {toml_val(compat['horizon_revision'])}",
        f"mixins = {toml_val(compat['horizon_mixins_revision'])}",
        "",
    ]
    for m in mixins:
        lines.append("[[native.mixin]]")
        lines.append(f"id = {toml_val(m['id'])}")
        lines.append(f"target = {toml_val(m['target'])}")
        lines.append(f"kind = {toml_val(m['kind'])}")
        lines.append(f"helper = {toml_val(m['helper'])}")
        if m.get("cancellable"):
            lines.append("cancellable = true")
        if "priority" in m:
            lines.append(f"priority = {m['priority']}")
        if "bindings" in m:
            lines.append(f"bindings = {toml_val(m['bindings'])}")
        lines.append("")
    for mod in modules:
        lines.append("[[native.module]]")
        lines.append(f"id = {toml_val(mod['id'])}")
        lines.append(f"file = {toml_val(mod['file'])}")
        lines.append(f"name = {toml_val(mod['name'])}")
        lines.append(f"source = {toml_val(mod['source'])}")
        if "visibility" in mod:
            lines.append(f"visibility = {toml_val(mod['visibility'])}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


LIB_RS = """//! Horizon Essentials: EssentialsX for Horizon.
//!
//! This crate registers no hooks itself: every behaviour is compiled into the
//! game by the `[[native.mixin]]` helpers and `[[native.module]]` support
//! modules declared in horizon-mod.toml (the same sources tools/horizon.py
//! stages into the standalone dedicated server).
use mod_api::Hooks;

#[derive(Default)]
struct Mod;

#[mod_api::horizon_mod]
impl Hooks for Mod {}
"""


def cargo_toml(version: str) -> str:
    return f"""[package]
name = "mod-{MOD_ID}"
version = "{version}"
edition = "2024"

[dependencies]
# The pinned SDK's API crate, fetched into .horizon/sdk/ by any `cargo horizon-mod` command
# (the launcher builds against its own copy of the same build).
horizon-mod-api = {{ path = ".horizon/sdk/api/crates/horizon-mod-api" }}
"""


def collect(compat: dict):
    """Returns (version, manifest_text, files) with files mapping archive paths to bytes."""
    mixins, modules, files = [], [], {}
    version = None
    for area in AREAS:
        area_dir = MIXINS_DIR / area
        toml_data = tomllib.loads((area_dir / "horizon-mixin.toml").read_text(encoding="utf-8"))
        if area == "essentials":
            version = toml_data["mod"]["version"]
        for mod in toml_data.get("module", []):
            if mod["id"] == "native-load":
                # Full-source only (see horizon-mixin.toml): the template route
                # registers libraries through its own entry, and this support
                # module lives in horizon-mod-host, not the game crate.
                continue
            row = {k: mod[k] for k in ("id", "file", "name")}
            row["source"] = f"src/modules/{mod['source']}"
            if "visibility" in mod:
                row["visibility"] = mod["visibility"]
            modules.append(row)
            files[row["source"]] = (area_dir / mod["source"]).read_bytes()
        for inj in toml_data.get("injection", []):
            if inj["id"] in ("game-main", "game-main-bin"):
                # Full-source entry overwrite (see horizon-mixin.toml): the template
                # executable already enters through the mod host, and horizon_game::main
                # is not in the SDK function index.
                continue
            row = {k: inj[k] for k in ("id", "target", "kind")}
            helper = inj["helper"]
            # Resolve same-site hook file/id collisions between areas (one package now).
            if inj["id"] == "tick":
                if area == "ess-economy":
                    row["id"], helper, row["priority"] = "tick-economy", "hook_economy_tick.rs", 90
                elif area == "ess-social":
                    row["id"], helper, row["priority"] = "tick-social", "hook_social_tick.rs", 80
                else:
                    row["priority"] = 100
            elif inj["id"] == "world-tick":
                row["priority"] = 70
            elif "priority" in inj:
                row["priority"] = inj["priority"]
            if inj.get("cancellable"):
                row["cancellable"] = True
            if "bindings" in inj:
                row["bindings"] = inj["bindings"]
            row["helper"] = f"src/mixins/{helper}"
            mixins.append(row)
            files[row["helper"]] = (area_dir / inj["helper"]).read_bytes()
    if (ROOT / "LICENSE").exists():
        files["LICENSE"] = (ROOT / "LICENSE").read_bytes()
    if (ROOT / "NOTICE").exists():
        files["NOTICE"] = (ROOT / "NOTICE").read_bytes()
    icon = ROOT / "assets/icon-512.png"
    if icon.exists():
        files["icon.png"] = icon.read_bytes()
    files["Cargo.toml"] = cargo_toml(version).encode()
    files["src/lib.rs"] = LIB_RS.encode()
    manifest = dump_manifest(compat, version, mixins, modules)
    return version, manifest, files


def verify_bundle(path: pathlib.Path) -> dict:
    """Mirrors the checks of horizon_mod_package::index::native::Bundle::read for a native package."""
    if not path.is_file():
        raise ValueError(f"Bundle file does not exist: {path}")
    with zipfile.ZipFile(path, "r") as zf:
        infolist = zf.infolist()
        if len(infolist) > MAX_ENTRIES:
            raise ValueError(f"Bundle has too many entries ({len(infolist)} > {MAX_ENTRIES})")
        total = 0
        files = {}
        for entry in infolist:
            if entry.is_dir():
                continue
            name = entry.filename
            if "\\" in name or name.startswith("/") or ":" in name:
                raise ValueError(f"Invalid bundle path: {name}")
            if any(p in ("", ".", "..") for p in name.split("/")):
                raise ValueError(f"Invalid bundle path: {name}")
            if not name.isascii():
                raise ValueError(f"Non-ASCII bundle path: {name}")
            if name in files:
                raise ValueError(f"Duplicate bundle path: {name}")
            content = zf.read(entry)
            total += len(content)
            if total > MAX_EXPANDED_BYTES:
                raise ValueError("Bundle expands beyond 64 MiB")
            files[name] = content
    if "horizon-mod.toml" not in files:
        raise ValueError("Missing horizon-mod.toml in bundle root")
    for legacy in ("horizon-native.json", "horizon-mixin.toml", "native", "rust"):
        if any(n == legacy or n.startswith(legacy + "/") for n in files):
            raise ValueError(f"Legacy package path in bundle: {legacy}")
    try:
        manifest = tomllib.loads(files["horizon-mod.toml"].decode("utf-8"))
    except Exception as e:
        raise ValueError(f"Corrupt horizon-mod.toml: {e}")
    mod_id = manifest.get("id", "")
    if not valid_id(mod_id) or mod_id != MOD_ID or not manifest.get("version"):
        raise ValueError(f"Invalid manifest id/version: {manifest.get('id')}, {manifest.get('version')}")
    if manifest.get("api") != "0.2" or manifest.get("capabilities") != ["registries"]:
        raise ValueError("Manifest must declare api = \"0.2\" and capabilities = [\"registries\"]")
    native = manifest.get("native") or {}
    if native.get("game") != "26.3" or not is_revision(native.get("horizon", "")) or not is_revision(native.get("mixins", "")):
        raise ValueError(f"Invalid [native] pins: {native.get('game')}, {native.get('horizon')}, {native.get('mixins')}")
    for name in files:
        if name in ("horizon-mod.toml", "Cargo.toml", "Cargo.lock", "icon.png"):
            continue
        if name.startswith(("README", "LICENSE", "LICENCE", "COPYING", "NOTICE")) and "/" not in name:
            continue
        if name.startswith("src/") and (name.endswith(".rs") or name.endswith(".toml")):
            continue
        raise ValueError(f"Unexpected bundle path: {name}")
    for row in native.get("mixin", []):
        if row.get("helper") not in files:
            raise ValueError(f"Mixin {row.get('id')} helper not in bundle: {row.get('helper')}")
    for row in native.get("module", []):
        if row.get("source") not in files:
            raise ValueError(f"Module {row.get('id')} source not in bundle: {row.get('source')}")
    return {
        "id": mod_id,
        "version": manifest.get("version"),
        "game": native.get("game"),
        "horizon": native.get("horizon"),
        "mixins": native.get("mixins"),
        "mixins_count": len(native.get("mixin", [])),
        "modules_count": len(native.get("module", [])),
        "files_count": len(files),
        "total_uncompressed_bytes": total,
        "archive_size": path.stat().st_size,
    }


def verify_with_rust_engine(hnmod_path: pathlib.Path) -> bool:
    """Verifies the bundle using horizon-mod-package's Bundle::read Rust implementation."""
    cargo_toml = ROOT.parent / "horizon/crates/horizon-mod-package/Cargo.toml"
    if not cargo_toml.exists():
        print("Note: horizon checkout not found beside repo; skipping Rust engine verification.")
        return True
    rust_code = f"""
use std::path::Path;
fn main() {{
    let path = Path::new({json.dumps(str(hnmod_path))});
    match horizon_mod_package::index::native::Bundle::read(path) {{
        Ok(bundle) => {{
            println!("Bundle validated by horizon_mod_package: id={{}}, files={{}}", bundle.manifest.id, bundle.files.len());
        }}
        Err(e) => {{
            eprintln!("horizon_mod_package rejection: {{}}", e);
            std::process::exit(1);
        }}
    }}
}}
"""
    with tempfile.TemporaryDirectory() as td:
        src_path = pathlib.Path(td) / "test_read.rs"
        src_path.write_text(rust_code)
        manifest_path = pathlib.Path(td) / "Cargo.toml"
        manifest_path.write_text(f"""[package]
name = "hmod-validator"
version = "0.1.0"
edition = "2024"

[dependencies]
horizon-mod-package = {{ path = {json.dumps(str(cargo_toml.parent))}, features = ["index"] }}

[[bin]]
name = "validate"
path = {json.dumps(str(src_path))}
""")
        cmd = ["cargo", "run", "--quiet", "--manifest-path", str(manifest_path)]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            print(f"Rust engine verification failed for {hnmod_path.name}:", file=sys.stderr)
            print(res.stderr, file=sys.stderr)
            return False
        print(f"  [Rust Engine OK] {res.stdout.strip()}")
        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out-dir", type=pathlib.Path, default=ROOT / "dist", help="Output directory (default: dist/)")
    parser.add_argument("--versioned", action="store_true", help="Include version in filename (e.g. horizon_essentials-0.2.3.hmod)")
    parser.add_argument("--no-verify", action="store_true", help="Skip bundle validation")
    parser.add_argument("--verify-engine", action="store_true", help="Run validation using Rust horizon-mod-package")
    parser.add_argument("--clean", action="store_true", help="Clean output directory before packaging")
    args = parser.parse_args()

    compat = load_compatibility()
    out_dir = args.out_dir.resolve()
    if args.clean and out_dir.exists():
        shutil.rmtree(out_dir)
    version, manifest, files = collect(compat)
    out_name = f"{MOD_ID}-{version}.hmod" if args.versioned else f"{MOD_ID}.hmod"
    out_file = out_dir / out_name
    out_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_file, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("horizon-mod.toml", manifest)
        for name in sorted(files):
            zf.writestr(name, files[name])

    size_kb = out_file.stat().st_size / 1024
    rel = out_file.relative_to(ROOT) if out_file.is_relative_to(ROOT) else out_file
    print(f"\nSuccessfully generated {rel} ({size_kb:.1f} KiB)")
    all_ok = True
    if not args.no_verify:
        try:
            facts = verify_bundle(out_file)
            print(
                f"    [Verified] id={facts['id']}, files={facts['files_count']}, "
                f"mixins={facts['mixins_count']}, modules={facts['modules_count']}, "
                f"uncompressed={facts['total_uncompressed_bytes'] / 1024:.1f} KiB"
            )
            if args.verify_engine and not verify_with_rust_engine(out_file):
                all_ok = False
        except Exception as e:
            print(f"    [VERIFICATION ERROR] {e}", file=sys.stderr)
            all_ok = False
    if not all_ok:
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception as err:
        print(f"Error: {err}", file=sys.stderr)
        sys.exit(1)
