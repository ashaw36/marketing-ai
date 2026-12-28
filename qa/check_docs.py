"""Check the current manuals and their links, then optionally export an offline copy."""
from pathlib import Path
import argparse
import re
import runpy
from urllib.parse import unquote
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
LINK = re.compile(r'(\]\()([^)]+)(\))')
SOURCE = 'https://github.com/ashaw36/marketing-ai/blob/main/'


def manuals(root):
    return sorted([*root.glob('*.md'), *(root/'docs').glob('*.md')])


def local_target(root, page, link):
    if link.startswith(('#', 'https://', 'http://', 'mailto:')):
        return None
    target = (page.parent / unquote(link.split('#')[0])).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise ValueError(f'Broken link in {page.name}: {link}')
    return target


def check_docs(root, package=None):
    root = root.resolve()
    current = 'v' + runpy.run_path(str(root/'release.py'))['VERSION']
    pages = manuals(root)
    included = None if package is None else set(package)
    required = ['README.md', '使用说明.md', '部署与验收.md', '备份与恢复.md', '渠道对接.md',
                'docs/试点部署.md', 'docs/开发进度.md', 'docs/数字人快速上手.md',
                'docs/版本记录.md', f'docs/{current}一次性验收.md']
    for name in required:
        if current not in (root/name).read_text('utf-8-sig')[:500]:
            raise ValueError(f'Check the version at the top of {name}, expected {current}')
    readme = (root/'README.md').read_text('utf-8')
    if '](qa/package.py)' not in readme or f']({current}.sha256)' not in readme:
        raise ValueError('Update the Windows package link')
    graph = {}
    for page in pages:
        if included is not None and page not in included:
            raise ValueError(f'Missing manual in installer: {page.name}')
        text = page.read_text('utf-8-sig')
        if page.name != '版本记录.md':
            for line in text.splitlines():
                if line.startswith('#') or '/releases/download/' in line or '/releases/tag/' in line:
                    for version in re.findall(r'v\d+\.\d+\.\d+', line):
                        historical_name = re.match(r'^(v\d+\.\d+\.\d+)一次性验收\.md$', page.name)
                        historical = bool(historical_name and version == historical_name.group(1) and version != current)
                        if version != current and not historical:
                            raise ValueError(f'Check {page.name} for stale version {version}')
        links = set()
        for _, link, _ in LINK.findall(text):
            if link == f'{current}.sha256':
                continue
            target = local_target(root, page, link)
            if target is None:
                continue
            if included is not None and target not in included:
                raise ValueError(f'{page.name} links to a file missing in the installer: {link}')
            links.add(target)
        graph[page] = links
    seen, pending = set(), [root/'README.md']
    while pending:
        page = pending.pop()
        if page not in seen:
            seen.add(page)
            pending.extend(graph.get(page, ()))
    missing = set(pages) - seen
    if missing:
        raise ValueError('Unlinked manuals: ' + ', '.join(p.name for p in missing))
    print(f'{current} OK: {len(pages)} manuals, {sum(map(len,graph.values()))} local references')
    return current


def export(current):
    """Keep documentation and sample links local. Point code references at GitHub."""
    dest = ROOT/'qa'/f'Jianwei-{current}-docs.zip'
    examples = {ROOT/'示例'/name for name in ('咖啡店试饮.mp4', '示例线索.csv', '工作台.png', '知识库目录.png', '手机知识库.png')}
    pages = manuals(ROOT)
    included = set(pages) | examples
    with ZipFile(dest, 'w', compression=ZIP_DEFLATED) as z:
        for page in pages:
            def rewrite(match):
                link = match[2]
                target = local_target(ROOT, page, link)
                if target is None or target in included:
                    return match[0]
                return match[1] + SOURCE + target.relative_to(ROOT).as_posix() + match[3]
            text = LINK.sub(rewrite, page.read_text('utf-8-sig'))
            z.writestr(page.relative_to(ROOT).as_posix(), text.encode('utf-8'))
        for sample in sorted(examples):
            z.write(sample, sample.relative_to(ROOT).as_posix())
    with ZipFile(dest) as z:
        if z.testzip() is not None:
            raise ValueError('Corrupt docs export')
    print(dest.name, dest.stat().st_size, 'bytes')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', action='store_true', help='Export the checked manuals to qa/')
    args = parser.parse_args()
    version = check_docs(ROOT)
    if args.bundle:
        export(version)
