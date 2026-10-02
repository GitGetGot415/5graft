"""Measure an existing distribution; no packaging exclusions are inferred from size."""

import argparse
from collections import defaultdict
from pathlib import Path


def audit(folder):
    files = [path for path in folder.rglob("*") if path.is_file()]
    if not files:
        raise ValueError(f"No packaged files found in {folder}")
    groups = defaultdict(int)
    for path in files:
        relative = path.relative_to(folder)
        group = relative.parts[1] if relative.parts[0] == "_internal" and len(relative.parts) > 2 else relative.parts[0]
        groups[group] += path.stat().st_size
    total = sum(path.stat().st_size for path in files)
    print(f"{folder}: {total:,} bytes ({total / 1024 ** 2:.2f} MiB), {len(files)} files")
    print("\nBy component:")
    for name, size in sorted(groups.items(), key=lambda item: item[1], reverse=True):
        print(f"{size / 1024 ** 2:8.2f} MiB  {name}")
    print("\nLargest files:")
    for path in sorted(files, key=lambda path: path.stat().st_size, reverse=True)[:20]:
        print(f"{path.stat().st_size / 1024 ** 2:8.2f} MiB  {path.relative_to(folder)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("distribution", type=Path)
    audit(parser.parse_args().distribution)
