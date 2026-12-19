"""构建可安装的 AutoMention ZIP，不修改工作区版本。"""

import argparse
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import yaml

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    '__init__.py', 'main.py', 'requirements.txt', 'logo.png', 'LICENSE',
    'README.md', 'CHANGELOG.md', 'AGENTS.md', 'docs/PRD.md',
    'docs/manual.jpg', 'docs/scheduled.jpg', 'docs/webui.png',
    'assets/NotoSansSC.ttf', 'assets/OFL.txt',
    'assets/twemoji.zip', 'assets/Twemoji-LICENSE-GRAPHICS.txt',
    'pages/manage/index.html', 'pages/manage/style.css', 'pages/manage/app.js',
    'pages/manage/planner.js', 'pages/manage/logo.png',
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dev-version', action='store_true')
    mode.add_argument('--package-version')
    args = parser.parse_args()
    metadata = yaml.safe_load((ROOT / 'metadata.yaml').read_text(encoding='utf-8'))
    name = metadata['name']
    version = args.package_version if args.package_version is not None else metadata['version']
    if not re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+', version):
        parser.error('版本格式应为 vX.Y.Z')
    if args.dev_version:
        now = datetime.now(timezone(timedelta(hours=8)))
        version += f'-test.{now:%Y%m%d.%H%M}'
    metadata['version'] = version
    output = ROOT / 'dist' / f'{name}-{version}.zip'
    output.parent.mkdir(exist_ok=True)
    with ZipFile(output, 'w', compression=ZIP_DEFLATED) as archive:
        archive.writestr(f'{name}/metadata.yaml', yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False))
        for relative in FILES:
            archive.write(ROOT / relative, f'{name}/{relative}')
        for module in sorted((ROOT / 'core').glob('*.py')):
            archive.write(module, f'{name}/core/{module.name}')
    print(output)


if __name__ == '__main__':
    main()
