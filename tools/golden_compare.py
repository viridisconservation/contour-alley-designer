"""Compare two designer runs of the same site file by file (LO7).

    python3 tools/golden_compare.py RUN_A RUN_B

Run both on the same machine and Python: the last float digit can differ between builds. Every file
must be byte-identical except the three that record the source code itself: manifest.json (compared
without ``source_sha256``), OUTPUT_SHA256.json (compared without the entries for those files) and
land_package.json (compared without the manifest hash and its own seal). Exit status 1 on any difference.
"""
import json
import sys
from pathlib import Path

DERIVED = ('manifest.json', 'OUTPUT_SHA256.json', 'land_package.json')


def _load(run, name):
    return json.loads((Path(run) / name).read_text())


def compare(a, b):
    a, b = Path(a), Path(b)
    names_a, names_b = ({p.name for p in r.iterdir() if p.is_file()} for r in (a, b))
    diffs = [f'only in one run: {n}' for n in sorted(names_a ^ names_b)]
    for n in sorted(names_a & names_b):
        if n in DERIVED:
            continue
        if (a / n).read_bytes() != (b / n).read_bytes():
            diffs.append(f'bytes differ: {n}')
    if 'manifest.json' in names_a & names_b:
        ma, mb = (_load(r, 'manifest.json') for r in (a, b))
        for m in (ma, mb):
            m.pop('source_sha256', None)
        if ma != mb:
            diffs.append('manifest.json differs beyond source_sha256')
    if 'OUTPUT_SHA256.json' in names_a & names_b:
        ha, hb = ({k: v for k, v in _load(r, 'OUTPUT_SHA256.json').items() if k not in DERIVED} for r in (a, b))
        if ha != hb:
            diffs.append('OUTPUT_SHA256.json differs for files that should match')
    if 'land_package.json' in names_a & names_b:
        pa, pb = (_load(r, 'land_package.json') for r in (a, b))
        for p in (pa, pb):
            p.pop('integrity', None)
            p.get('receipt', {}).pop('manifest_sha256', None)
        if pa != pb:
            diffs.append('land_package.json differs beyond the manifest hash and seal')
    return diffs, len(names_a & names_b)


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    diffs, n = compare(sys.argv[1], sys.argv[2])
    for d in diffs:
        print(d)
    print(f'{n} files compared, {len(diffs)} difference(s)')
    raise SystemExit(1 if diffs else 0)


if __name__ == '__main__':
    main()
