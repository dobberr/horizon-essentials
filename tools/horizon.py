#!/usr/bin/env python3
"""Export pinned sources, apply horizon-essentials and build or test the Horizon server.

  stage   materialize the pinned Horizon with our mixins into target/mixins/modded
  check   compile the staged game as a check
  build   the SDK set: target/horizon-cargo/engine (template exe + shared libraries)
  test    run our L2 tests inside the staged game crate

Adapted from horizon-native-mod-template's tools/horizon.py (MIT). Shared checkouts default to the
folder that holds this repository's main checkout (~/Projects/horizon-mods), so every git worktree
of the repository finds the same `horizon` and `horizon-mixins` clones."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
COMPAT = json.loads((ROOT / "compatibility.json").read_text())
PIN = COMPAT["horizon_revision"]
# The main checkout's parent, also from a linked worktree (.worktrees/<name>).
SHARED = Path(subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute",
                                       "--git-common-dir"], text=True).strip()).parent.parent
MIXINS = Path(os.environ.get("HORIZON_MIXINS", SHARED / "horizon-mixins")).resolve()
# Every injected module is `crate::game::ess_*`: one filter runs all of their unit tests in the game.
TEST_FILTER = "game::ess_"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _first_comment(source, prefix):
    for line in source.splitlines():
        if line.strip().startswith(prefix):
            return line.strip()[len(prefix):].strip()
    return None


def _game_modules_declarations(game_dir, base_dir):
    """Replicates horizon-game-discovery::declarations (flat game modules), with paths
    relative to base_dir, as horizon-mod-api-gen's materialize_game_modules does."""
    decls = {}
    for entry in sorted(game_dir.iterdir()):
        if not entry.is_dir() or not (entry / ".game-area").is_file():
            continue
        roots = [(p.stem, p) for p in sorted(entry.glob("*.rs")) if p.stem != "mod"]
        roots += [(c.name, c / "mod.rs") for c in sorted(entry.iterdir())
                  if c.is_dir() and (c / "mod.rs").is_file()]
        for name, file in roots:
            source = file.read_text()
            vis = _first_comment(source, "// game-module-visibility:") or ""
            if vis not in ("", "pub", "pub(crate)"):
                raise ValueError(f"invalid game module visibility in {file}: {vis}")
            cond = _first_comment(source, "// game-module-cfg:")
            if cond == "always":
                cfg = ""
            elif cond:
                cfg = f"#[cfg({cond})]\n"
            elif name.endswith("_tests"):
                cfg = "#[cfg(test)]\n"
            else:
                cfg = ""
            decl_name = _first_comment(source, "// game-module-name:") or name
            rel = file.relative_to(base_dir).as_posix()
            decl = f'{cfg}#[path = "{rel}"]\n{vis + " " if vis else ""}mod {decl_name};\n'
            if name in decls:
                raise ValueError(f"duplicate game module {name}")
            decls[name] = decl
    return "".join(decls[name] for name in sorted(decls))


def _native_hook_declarations(hooks_dir):
    decls = []
    for p in sorted(hooks_dir.glob("*.rs")):
        if p.stem in ("mod", "shared", "fire"):
            continue
        decls.append(f'#[path = "{p.name}"]\nmod {p.stem};\n')
    return "".join(decls)


def _lan_action_declarations(actions_dir):
    order = {}
    names = [p.stem for p in actions_dir.glob("*.rs") if p.stem != "mod"]
    for name in names:
        value = _first_comment((actions_dir / f"{name}.rs").read_text(), "// catalog-order:")
        if value:
            order[name] = int(value)
    names.sort(key=lambda n: (n != "base", order.get(n, 1 << 62), n))
    # shared.rs is include!d directly by lan_actions/mod.rs, as upstream does.
    return "".join(f'#[path = "{n}.rs"]\nmod {n};\n' for n in names if n != "shared")


def _patch_upstream_test_compile(root):
    """At the pinned revision, two upstream test constructions of FallingBlock omit the
    size_answer field added to the struct, so the library's test target does not compile
    (staging/check/build are unaffected). Add the field in the staged copy only."""
    file = root / "crates/horizon-client/src/game/blocks/nether_portal.rs"
    if not file.exists():
        return
    text = file.read_text()
    old = "game.falling.push(crate::game::FallingBlock {\n                on_ground: false,\n                attachment_lifetime: Default::default(),"
    if old in text:
        file.write_text(text.replace(old, old + "\n                size_answer: None,"))


def _patch_game_main(root):
    """Point horizon_game::main's main_with call at the ess_native_load support
    module (injected into horizon-mod-host's native_libraries) so checked native
    libraries beside the executable load in full-source builds too, exactly as
    the template entry loads them. Also re-export that module at the crate root
    (its parent module is private)."""
    lib = root / "crates/horizon-game/src/lib.rs"
    if lib.exists():
        text = lib.read_text()
        old = "horizon_mod_host::main_with(Vec::new(), &[], &[], startup);"
        new = ("{ let (entries, slots, built) = horizon_mod_host::ess_native_load::load_for_game(); "
               "horizon_mod_host::main_with(entries, &slots, Box::leak(built.into_boxed_slice()), startup); }")
        if old in text:
            lib.write_text(text.replace(old, new))
    host = root / "crates/horizon-mod-host/src/lib.rs"
    if host.exists():
        text = host.read_text()
        old = "pub use native_libraries::{GAME_BUILD_ID, RUSTC_VERSION, main};"
        if old in text and "ess_native_load" not in text:
            host.write_text(text.replace(old, old + "\npub use native_libraries::ess_native_load;"))


def _patch_prebuilt_for_modded_tree(root):
    """Make the SDK builder usable on the staged tree, which is a copy without .git: the
    build identity comes from the pin instead of `git rev-parse`, and the staging pass reads
    the working tree instead of `git archive <commit>` (the staged tree already holds the
    commit's files with our modules in them). Staged copy only."""
    file = root / "tools/prebuilt_game.py"
    if not file.exists():
        return
    text = file.read_text()
    old_head = '''def head() -> str:\n    return run(["git", "rev-parse", "HEAD"], cwd=ROOT).strip()'''
    new_head = '''def head() -> str:\n    return os.environ.get("HORIZON_GAME_BUILD_ID") or "''' + PIN + '''"'''
    if old_head in text:
        text = text.replace(old_head, new_head)
    start = text.find("def tracked_blobs(")
    end = text.find("\n\ndef head()")
    if start != -1 and end != -1 and "git archive" in text[start:end]:
        text = (
            text[:start]
            + '''def tracked_blobs(root: Path, commit: str, paths: tuple[str, ...] = ()):\n    # The staged tree has no .git: walk it instead of `git archive` (its files are the\n    # commit's, with our modules already in them, and LF line endings).\n    for base, dirs, files in os.walk(root):\n        dirs[:] = [d for d in dirs if d not in (".git", "target", "node_modules")]\n        for name in files:\n            full = Path(base) / name\n            if full.is_symlink() or not full.is_file():\n                continue\n            rel = full.relative_to(root).as_posix()\n            if paths and not any(rel == p or rel.startswith(p.rstrip("/") + "/") for p in paths):\n                continue\n            yield rel, full.read_bytes()'''
            + text[end:]
        )
    file.write_text(text)


def materialize_game_modules(root):
    """Expand the generated module-list includes in a disposable staged copy so tools that
    traverse source (horizon-mixins) can resolve the modules. Mirrors
    horizon-mod-api-gen::materialize_game_modules for the three directory-derived lists;
    the host generated-forwarders include is left for the build script."""
    src = root / "crates/horizon-client/src"
    game_rs = src / "game.rs"
    text = game_rs.read_text()
    marker = 'include!(concat!(env!("OUT_DIR"), "/game_modules.rs"));'
    if marker in text:
        game_rs.write_text(text.replace(marker, _game_modules_declarations(src / "game", src)))
    hooks_mod = src / "game/native_hooks/mod.rs"
    text = hooks_mod.read_text()
    marker = 'include!(concat!(env!("OUT_DIR"), "/native_hook_modules.rs"));'
    if marker in text:
        hooks_mod.write_text(text.replace(marker, _native_hook_declarations(src / "game/native_hooks")))
    actions_mod = src / "game/network/lan_actions/mod.rs"
    text = actions_mod.read_text()
    marker = 'include!(concat!(env!("OUT_DIR"), "/lan_action_modules.rs"));'
    if marker in text:
        actions_mod.write_text(text.replace(marker, _lan_action_declarations(src / "game/network/lan_actions")))
    # `#[horizon_mod_api_macros::replaceable]` is an identity marker for the SDK
    # stager ("no effect on a plain build"), but horizon-mixins refuses targets
    # carrying unexpanded attribute macros. Strip it in the staged copy.
    for file in src.rglob("*.rs"):
        lines = file.read_text().splitlines(keepends=True)
        kept = [line for line in lines if line.strip() != "#[horizon_mod_api_macros::replaceable]"]
        if len(kept) != len(lines):
            file.write_text("".join(kept))
    # horizon-mixins also refuses #[path] attributes reaching parent directories
    # with `..`. Copy those targets beside the including file (same content, plain
    # relative path) so both the compiler and the indexer resolve them.
    for file in root.glob("crates/*/src/**/*.rs"):
        if file.name == "build.rs":
            continue
        text = file.read_text()
        if '#[path = "..' not in text:
            continue
        def _copy(m):
            rel = m.group(1)
            target = (file.parent / rel).resolve()
            if root.resolve() not in target.parents or not target.is_file():
                return m.group(0)
            dest = file.parent / target.name
            if dest.exists() and dest.resolve() != target and dest.read_bytes() != target.read_bytes():
                dest = file.parent / f"{target.stem}-{digest(rel.encode())[:8]}{target.suffix}"
            if dest.resolve() != target:
                dest.write_bytes(target.read_bytes())
            return f'#[path = "{target.name}"]'
        file.write_text(re.sub(r'#\[path = "(\.\./[^"]+)"\]', _copy, text))


def stage(horizon, stages):
    if not (horizon / ".git").exists():
        raise ValueError("--horizon must be a Git checkout (including a worktree)")
    subprocess.run(["git", "-C", str(horizon), "cat-file", "-e", PIN + "^{commit}"], check=True, capture_output=True)
    inputs = {"revision": PIN.encode(), "export-schema": b"11"}
    signature = digest(b"".join(k.encode() + b"\0" + value for k, value in sorted(inputs.items())))
    stages.mkdir(parents=True, exist_ok=True)
    out = stages / signature[:20]
    if out.exists():
        marker = json.loads((out / ".horizon-mod-template.json").read_text())
        if marker["signature"] != signature:
            raise ValueError(f"stage marker mismatch: {out}")
        for path, expected in marker["files"].items():
            if digest((out / path).read_bytes()) != expected:
                raise ValueError(f"staged source was edited: {path}; remove this generated stage to rebuild it")
        return out, False
    temporary = Path(tempfile.mkdtemp(prefix=".mod-template-stage-", dir=stages))
    try:
        process = subprocess.Popen(["git", "-C", str(horizon), "archive", "--format=tar", PIN], stdout=subprocess.PIPE)
        try:
            with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
                # tarfile's extraction filters arrived in Python 3.12 (and some 3.11 security releases);
                # git archive of our own pinned checkout is trusted input either way.
                safe = hasattr(tarfile, "data_filter")
                for member in archive:
                    if safe:
                        archive.extract(member, temporary, filter="data")
                    else:
                        archive.extract(member, temporary)
        finally:
            process.stdout.close()
            code = process.wait()
        if code:
            raise ValueError(f"git archive exited {code}")
        for path, expected in COMPAT["source_sha256"].items():
            if digest((temporary / path).read_bytes()) != expected:
                raise ValueError(f"pinned source hash mismatch: {path}")
        # Materialize the committed documentation symlink for the mixin CLI's
        # symlink-free source snapshot. No Rust source is edited here.
        for file in temporary.rglob("*"):
            if file.is_symlink():
                content = file.read_bytes()
                file.unlink()
                file.write_bytes(content)
        # Expand generated module lists (game_modules.rs and friends) into plain
        # declarations: horizon-mixins indexes source modules statically and cannot
        # follow the build script's OUT_DIR includes.
        materialize_game_modules(temporary)
        _patch_upstream_test_compile(temporary)
        _patch_game_main(temporary)
        (temporary / ".horizon-revision").write_text(PIN + "\n")
        # The source tree itself is deterministic. Cargo outputs live elsewhere.
        files = {str(p.relative_to(temporary)): digest(p.read_bytes())
                 for p in sorted(temporary.rglob("*")) if p.is_file()}
        (temporary / ".horizon-mod-template.json").write_text(json.dumps(
            {"signature": signature, "horizon_revision": PIN, "files": files}, sort_keys=True, indent=2) + "\n")
        os.rename(temporary, out)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return out, True


def mixin_stage(horizon, stages):
    revision = subprocess.check_output(["git", "-C", str(MIXINS), "rev-parse", "HEAD"], text=True).strip()
    if revision != COMPAT["horizon_mixins_revision"]:
        raise ValueError(f"horizon-mixins must be pinned at {COMPAT['horizon_mixins_revision']}, got {revision}")
    subprocess.run(["git", "-C", str(MIXINS), "diff", "--quiet", "HEAD", "--", "Cargo.toml", "Cargo.lock", "crates"], check=True)
    original, _ = stage(horizon, stages / "original")
    # A stable path to the unmodified pinned export, for tools that build against Horizon's crates (ess-bot).
    pinned = stages / "pinned"
    if pinned.is_symlink() and pinned.resolve() != original.resolve():
        pinned.unlink()
    if not pinned.exists():
        pinned.symlink_to(original.relative_to(stages))
    subprocess.run(["cargo", "build", "--locked", "--offline", "--target-dir", str(MIXINS / "target"), "-p", "horizon-mixins-cli"], cwd=MIXINS, check=True, stdout=sys.stderr)
    cli = MIXINS / "target/debug/horizon-mixins"
    output = stages / "modded"
    plan = stages / "plan.json"
    base = ["--workspace", str(original), "--mods", str(ROOT / "mixins")]
    subprocess.run([str(cli), "plan", *base, "--out", str(plan)], check=True, capture_output=True, text=True)
    applied = subprocess.run([str(cli), "apply", *base, "--out", str(output)], check=True, capture_output=True, text=True)
    report = json.loads(applied.stdout)
    return output, report["stage_changed"]


@contextlib.contextmanager
def lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["stage", "check", "build", "test"])
    parser.add_argument("--horizon", type=Path, default=SHARED / "horizon")
    parser.add_argument("--target-dir", type=Path, default=ROOT / "target/horizon-cargo")
    args = parser.parse_args()
    horizon = args.horizon.resolve()
    target = args.target_dir.resolve()
    if target.is_relative_to(horizon):
        parser.error("Cargo target must be outside the original Horizon checkout")
    started = time.monotonic()
    with lock(ROOT / "target/stage.lock"):
        output, changed = mixin_stage(horizon, ROOT / "target/mixins")
        if target.is_relative_to(output) or output.is_relative_to(target):
            parser.error("Cargo target and generated source stage must be separate")
        report = {"stage": str(output), "stage_changed": changed,
                  "horizon_revision": PIN, "staging_seconds": time.monotonic()-started}
        if args.action != "stage":
            # The executable lives in horizon-game (horizon-client is a library now);
            # our tests are modules of that library.
            if args.action == "test":
                command = ["cargo", "test", "--locked", "--offline", "-p", "horizon-client",
                           "--lib", "--no-default-features", "--target-dir", str(target)]
            elif args.action == "build":
                # The SDK build: the small template executable plus the game as a shared
                # library beside it, the layout the launcher and a dedicated server ship.
                _patch_prebuilt_for_modded_tree(output)
                command = [sys.executable, "tools/prebuilt_game.py", "build",
                           str(target / "engine"), "--server"]
            else:
                command = ["cargo", args.action, "--locked", "--offline", "-p", "horizon-game",
                           "--bin", "horizon-client", "--no-default-features", "--target-dir", str(target)]
            if args.action == "test":
                command.extend([TEST_FILTER, "--", "--nocapture"])
            with lock(target.parent / (target.name + ".mod-template.lock")):
                run_start = time.monotonic()
                env = dict(os.environ, HORIZON_GAME_BUILD_ID=PIN, CARGO_TARGET_DIR=str(target))
                result = subprocess.run(command, cwd=output, capture_output=True, text=True, env=env)
            report.update(cargo_seconds=time.monotonic()-run_start, cargo_command=command,
                          cargo_exit=result.returncode)
            log = ROOT / "target" / f"horizon-{args.action}.log"
            log.write_text(result.stdout + result.stderr)
            report["cargo_log"] = str(log)
            if result.returncode:
                print(result.stderr[-12000:], file=sys.stderr)
                print(json.dumps(report), file=sys.stderr)
                return result.returncode
            if args.action == "build":
                report["engine"] = str(target / "engine")
        print(json.dumps(report, indent=2))
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            print(error.stderr, file=sys.stderr)
        print(f"Native mod: {error}", file=sys.stderr)
        raise SystemExit(1)
