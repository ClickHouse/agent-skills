"""Build the Antigravity release ZIP from a clean checkout."""

import json
import subprocess
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'dist' / 'clickhouse-antigravity.zip'


def main():
    manifest = json.loads((ROOT / 'plugin.json').read_text())
    # Include new skill files during local development, respecting .gitignore.
    files = subprocess.check_output(
        ['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', 'skills/'],
        cwd=ROOT,
    ).decode().split('\0')
    paths = ['plugin.json', manifest['logo'], 'LICENSE', 'NOTICE', 'README.md']
    paths.extend(sorted(filter(None, files)))
    OUTPUT.parent.mkdir(exist_ok=True)
    with ZipFile(OUTPUT, 'w', ZIP_DEFLATED) as archive:
        for name in paths:
            source = ROOT / name
            if source.is_symlink() or not source.resolve().is_relative_to(ROOT):
                raise ValueError(f'Invalid plugin path: {name}')
            archive.write(source, name)
    print(OUTPUT)


if __name__ == '__main__':
    main()
