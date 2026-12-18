"""从 Git 正式版本标签生成 Markdown 更新日志。"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

GROUPS = {
    '✨ 新功能': ('feat',),
    '🐛 Bug 修复': ('fix', 'patch'),
    '🚀 性能优化': ('perf',),
    '🎨 代码重构': ('refactor',),
    '📚 文档': ('docs',),
    '🧩 依赖变更': ('deps', 'build'),
    '🧪 测试': ('test',),
    '⚙️ 持续集成': ('ci',),
    '🧹 日常维护': ('chore', 'style', 'format', 'config'),
    '其他变更': (),
}
TYPES = {kind: title for title, kinds in GROUPS.items() for kind in kinds}
PREFIX = re.compile(r'([a-zA-Z]+)\s*[^\w\s(:]*(?:\(([^)]+)\))?\s*:\s*(.+)')


def git(*args):
    return subprocess.check_output(['git', *args], encoding='utf-8').rstrip('\n')


def section(tag, previous, users):
    ref = f'refs/tags/{tag}' if tag else 'HEAD'
    revision = f'refs/tags/{previous}..{ref}' if previous else ref
    heading = '未发布'
    if tag:
        date = git('show', '-s', '--format=%cs', f'{ref}^{{commit}}')
        heading = f'{tag[1:]} ({date})'
    entries = {title: [] for title in GROUPS}
    records = git('log', '--no-merges', '--format=%s%x00%an%x00%ae', revision, '--')
    for row in records.split('\n') if records else ():
        subject, author, email = row.split('\0')
        username = users.get(author)
        if not username and email.lower().endswith('@users.noreply.github.com'):
            username = re.sub(r'^\d+\+', '', email.split('@')[0])
        category = '其他变更'
        if match := PREFIX.fullmatch(subject):
            kind, scope, subject = match.groups()
            category = TYPES.get(kind.lower(), category)
            if scope:
                subject = f'*({scope})* {subject}'
        credit = f'@{username}' if username else author
        entries[category].append(f'- {subject} {credit}')
    lines = [f'## {heading}']
    for title, changes in entries.items():
        if changes:
            lines.extend(['', f'### {title}', '', *changes])
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--all', action='store_true', help='生成全部版本')
    mode.add_argument('--tag', help='生成指定标签的发布说明')
    parser.add_argument('--output', type=Path, help='输出文件，默认写入标准输出')
    args = parser.parse_args()
    mapping = Path('.vscode/git-nickname-username.json')
    users = json.loads(mapping.read_text(encoding='utf-8')) if mapping.exists() else {}
    tags = [tag for tag in git('tag', '--sort=version:refname').splitlines()
            if re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+', tag)]
    if not args.all and args.tag not in tags:
        parser.error('请指定已存在的 vX.Y.Z 正式标签')
    parts = ['# 更新日志'] if args.all and tags else []
    if not tags:
        parts.append(section(None, None, users))
    for index in reversed(range(len(tags))):
        if args.all or tags[index] == args.tag:
            parts.append(section(tags[index], tags[index - 1] if index else None, users))
    text = '\n\n'.join(parts) + '\n'
    if args.output:
        args.output.write_text(text, encoding='utf-8', newline='\n')
    else:
        sys.stdout.buffer.write(text.encode('utf-8'))


if __name__ == '__main__':
    main()
