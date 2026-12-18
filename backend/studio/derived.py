"""
Packs MCP never released, made from the pack of a version with the same classes.

Minecraft 1.8.9 has no MCP release, but its classes are 1.8.8's but for a few members. derived/<folder>-<pack>.txt
lists what to change in the base pack's conf/ (see the file's header), and make() writes the result where a
downloaded pack would go (cache/packzips/<folder>/<pack>.zip), so the rest of MCPCommit sees an ordinary pack.
"""

import hashlib
import os
import re
import zipfile

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'derived')

# (folder, pack) -> (base folder, base pack)
DERIVED = {
    ('1.8.9', 'mcp918'): ('1.8.8', 'mcp918'),
}


def base_of(folder, pack):
    return DERIVED.get((folder, pack))


def edits_file(folder, pack):
    return os.path.join(HERE, '%s-%s.txt' % (folder, pack))


def edits_hash(folder, pack):
    """A short hash of the edit list: part of the workspace cache key, and how a stale derived zip is noticed."""
    with open(edits_file(folder, pack), 'rb') as fh:
        return hashlib.sha1(fh.read()).hexdigest()[:12]


def is_current(folder, pack, dest):
    marker = dest + '.edits'
    if not os.path.isfile(dest) or not os.path.isfile(marker):
        return False
    with open(marker, encoding='utf-8') as fh:
        return fh.read().strip() == edits_hash(folder, pack)


def _set_cfg(text, key, value):
    pattern = re.compile(r'^(%s[ \t]*=[ \t]*)[^\s]+' % re.escape(key), re.M)
    if not pattern.search(text):
        raise ValueError('no %s key to set' % key)
    return pattern.sub(lambda m: m.group(1) + value, text, count=1)


def make(folder, pack, base_zip, dest):
    """Writes the derived pack to dest from the base pack's zip."""
    cfg, removed, added, csv = [], set(), [], {}
    with open(edits_file(folder, pack), encoding='utf-8') as fh:
        for raw in fh:
            line = raw.rstrip('\r\n')
            if not line or line.startswith('#'):
                continue
            if line.startswith('-'):
                removed.add(line[1:])
            elif line.startswith('+'):
                added.append(line[1:])
            elif line.startswith('cfg '):
                _, name, key, value = line.split(None, 3)
                cfg.append((name, key, value))
            elif line.startswith('csv '):
                _, name, row = line.split(None, 2)
                csv.setdefault(name, []).append(row)
            else:
                raise ValueError('%s: cannot read %r' % (edits_file(folder, pack), line))
    tmp = dest + '.part'
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with zipfile.ZipFile(base_zip) as src, zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as out:
        for info in src.infolist():
            data = src.read(info)
            name = info.filename.replace('\\', '/')
            if name == 'conf/joined.srg':
                text = data.decode('utf-8')
                eol = '\r\n' if '\r\n' in text else '\n'
                lines = text.splitlines()
                missing = removed - set(lines)
                if missing:
                    raise ValueError('joined.srg has no line %r' % sorted(missing)[0])
                lines = [l for l in lines if l not in removed] + added
                data = (eol.join(lines) + eol).encode('utf-8')
            elif name.startswith('conf/') and os.path.basename(name) in csv:
                text = data.decode('utf-8')
                eol = '\r\n' if '\r\n' in text else '\n'
                data = (text.rstrip('\r\n') + eol + eol.join(csv[os.path.basename(name)]) + eol).encode('utf-8')
            for cname, key, value in cfg:
                if name == 'conf/' + cname:
                    data = _set_cfg(data.decode('utf-8'), key, value).encode('utf-8')
            out.writestr(info, data)
    os.replace(tmp, dest)
    with open(dest + '.edits', 'w', encoding='utf-8') as fh:
        fh.write(edits_hash(folder, pack) + '\n')
    return dest
