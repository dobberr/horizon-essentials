#!/usr/bin/env python3
"""Assemble a deployable engine set from the SDK build and native-mod exports.

  python3 tools/package_engine.py --sdk target/horizon-cargo/engine \\
      --mod /path/to/anti_xray-export --mod /path/to/chat_guard-export \\
      --out dist/engine-set

The SDK build (`python3 tools/horizon.py build`) is the template executable plus the
game as a shared library; the exports of native mods are what `horizon-mod` exports
produce (a `native-mods.json`, the mod's `.so` and `horizon-native-mods/<id>/`). The
out folder holds the flat layout a dedicated server runs:

  horizon-engine          the template executable
  *.so                    every shared library it and the mods need (beside it: $ORIGIN)
  native-mods.json        the mods' library records, merged
  horizon-native-mods/    each mod's package content
  config/                 anti_xray.toml and chat_guard.toml, when the mods ship examples

Copy it over the server's `horizon/` folder (keep its `.bak` copies) and `config/`
for the mod configs, then restart the server.
"""
import argparse
import json
import shutil
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sdk", type=Path, required=True, help="the engine folder horizon.py build reports")
    parser.add_argument("--mod", type=Path, action="append", default=[], help="a native-mod export folder (repeatable)")
    parser.add_argument("--config", type=Path, action="append", default=[],
                        help="a file to put under config/ (repeatable)")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    executable = args.sdk / "bin/horizon-client"
    if not executable.is_file():
        parser.error(f"{executable} is missing: run python3 tools/horizon.py build first")
    out = args.out.resolve()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    shutil.copy2(executable, out / "horizon-engine")
    (out / "horizon-engine").chmod(0o755)
    # Every shared library beside the executable: it has $ORIGIN on its runpath, and the
    # libraries have none of their own (the template executable's link covers them).
    libraries = 0
    for folder in (args.sdk / "deps", args.sdk / "native"):
        for library in sorted(folder.glob("*.so")) if folder.is_dir() else []:
            shutil.copy2(library, out / library.name)
            libraries += 1

    records = []
    for mod in args.mod:
        manifest = mod / "native-mods.json"
        if not manifest.is_file():
            parser.error(f"{manifest} is missing: is {mod} a native-mod export?")
        records.extend(json.loads(manifest.read_text()).get("libraries", []))
        for library in mod.glob("*.so"):
            if library.name.startswith("libhorizon") or library.name.startswith("libmod"):
                continue  # the SDK's own libraries, already copied above
            shutil.copy2(library, out / library.name)
            libraries += 1
        content = mod / "horizon-native-mods"
        if content.is_dir():
            for package in content.iterdir():
                shutil.copytree(package, out / "horizon-native-mods" / package.name, dirs_exist_ok=True)
    (out / "native-mods.json").write_text(json.dumps({"libraries": records}))

    configs = 0
    for file in args.config:
        (out / "config").mkdir(exist_ok=True)
        shutil.copy2(file, out / "config" / file.name)
        configs += 1
    print(json.dumps({"out": str(out), "engine": str(out / "horizon-engine"), "libraries": libraries,
                      "mods": [record.get("mod") for record in records], "configs": configs}, indent=2))


if __name__ == "__main__":
    main()
