#!/usr/bin/env python3
"""
Prepares the repository for publishing. Run it after changing or adding an add-on.

For every folder with an addon.xml it
  - builds <id>/<id>-<version>.zip when this version has no package yet,
  - stops when an existing package differs from the source (raise the version),
  - copies addon.xml and its pictures next to the packages if the source is in <id>/<id>/.
Then it regenerates addons.xml, addons.xml.md5, the repository package in the root
and the versions in index.html. Nothing is written when a check fails.
"""
import hashlib
import os
import re
import sys
import zipfile
from io import BytesIO
from xml.etree import ElementTree as ET

BASE = os.path.dirname(os.path.abspath(__file__))
REPOSITORY_ID = 'repository.42polol'
TEXT = ('.py', '.xml', '.po', '.txt', '.md')
SKIP_FILES = ('.zip', '.pyc', '.DS_Store')
SKIP_DIRS = ('__pycache__', '.git', 'tests')


def read(path):
    with open(path, 'rb') as handle:
        return handle.read()


def text_safe(name, data):
    """Line endings differ between Windows and git and do not matter to Kodi."""
    return data.replace(b'\r\n', b'\n') if name.endswith(TEXT) else data


def source_files(source, addon_id):
    """Returns {name in the package: content}."""
    files = {}
    for folder, dirs, names in os.walk(source):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            if name.endswith(SKIP_FILES):
                continue
            path = os.path.join(folder, name)
            relative = os.path.relpath(path, source).replace(os.sep, '/')
            files['%s/%s' % (addon_id, relative)] = text_safe(name, read(path))
    return files


def package_files(data):
    with zipfile.ZipFile(BytesIO(data)) as package:
        return {name: text_safe(name, package.read(name)) for name in package.namelist() if not name.endswith('/')}


def build_package(files):
    """The same content always gives the same package."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as package:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            package.writestr(info, files[name])
    return buffer.getvalue()


def check_addon(folder, output, problems):
    """Adds the files to write to output and returns the root element of addon.xml."""
    outer = os.path.join(BASE, folder)
    nested = os.path.join(outer, folder)
    source = nested if os.path.exists(os.path.join(nested, 'addon.xml')) else outer
    files = source_files(source, folder)
    root = ET.fromstring(files[folder + '/addon.xml'])
    addon_id, version = root.get('id'), root.get('version')
    if addon_id != folder:
        problems.append('%s: the id in addon.xml is %s' % (folder, addon_id))
        return root

    needed = [e.get('library') for e in root.findall('extension') if e.get('library')]
    assets = [e.text.strip() for e in root.findall('.//assets/*') if e.text and e.text.strip()]
    for name in needed + assets:
        if '%s/%s' % (folder, name) not in files:
            problems.append('%s: %s from addon.xml does not exist' % (folder, name))
    if source == nested:
        for name in ['addon.xml'] + assets:
            output[os.path.join(outer, name)] = files.get('%s/%s' % (folder, name), b'')

    path = os.path.join(outer, '%s-%s.zip' % (addon_id, version))
    if not os.path.exists(path):
        output[path] = build_package(files)
    else:
        packed = package_files(read(path))
        if packed != files:
            changed = sorted(n for n in set(packed) | set(files) if packed.get(n) != files.get(n))
            problems.append('%s %s: the package differs from the source, raise the version (%s)' % (
                folder, version, ', '.join(changed[:5])))
    if addon_id == REPOSITORY_ID:
        output[os.path.join(BASE, os.path.basename(path))] = output.get(path) or read(path)
    return root


def update_index(html, versions, problems):
    for addon_id, version in versions.items():
        if addon_id == REPOSITORY_ID:
            html = re.sub(re.escape(REPOSITORY_ID) + r'-[\d.]+\.zip', '%s-%s.zip' % (addon_id, version), html)
            continue
        card = re.compile(
            r'(<span class="addon-version">v)[^<]*(</span>\s*</div>\s*<div class="addon-id">%s</div>)' % re.escape(addon_id))
        html, count = card.subn(lambda m: m.group(1) + version + m.group(2), html)
        if count != 1:
            problems.append('index.html: %s has %d cards instead of one' % (addon_id, count))
    return html


def main():
    problems, output, versions = [], {}, {}
    content = '<?xml version="1.0" encoding="UTF-8"?>\n<addons>\n'
    for folder in sorted(os.listdir(BASE)):
        if not os.path.exists(os.path.join(BASE, folder, 'addon.xml')):
            continue
        root = check_addon(folder, output, problems)
        versions[folder] = root.get('version')
        ET.indent(root, space='    ')
        for line in ET.tostring(root, encoding='unicode').splitlines():
            content += '    %s\n' % line
    content += '</addons>\n'

    # Binary mode: Windows would change the line endings and break the MD5
    data = content.encode('utf-8')
    output[os.path.join(BASE, 'addons.xml')] = data
    output[os.path.join(BASE, 'addons.xml.md5')] = hashlib.md5(data).hexdigest().encode('ascii')
    index = os.path.join(BASE, 'index.html')
    output[index] = update_index(read(index).decode('utf-8'), versions, problems).encode('utf-8')

    if problems:
        print('Nothing was written:\n  ' + '\n  '.join(problems))
        return 1
    for path, new in sorted(output.items()):
        if not os.path.exists(path) or read(path) != new:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as handle:
                handle.write(new)
            print('  written ' + os.path.relpath(path, BASE))
    print('%d add-ons are ready' % len(versions))
    return 0


if __name__ == '__main__':
    sys.exit(main())
