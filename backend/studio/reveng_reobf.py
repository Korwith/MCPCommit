"""Reobfuscation for RevEng 1.4 to 1.6 (revengpack14 to 16: the "rgs" generation, Minecraft Alpha 1.1.2), which never had one.

RevEng decompiles with RetroGuard and a script of names (conf/minecraft.rgs), and its readme warns that what it
recompiles "is not compatible with the original jar". This turns the recompiled classes back into the game's names the
way MCP 4.x does it, with MCP 4.3's RetroGuard in its reobfuscation mode ("-notch", driven by an SRG table):

  1. The table comes from the two jars of the decompile: the original jar and RetroGuard's renamed copy of it
     (temp/minecraft_rg.jar). RetroGuard keeps the order of the jar's classes and of each class's fields and methods,
     so pairing them gives every obfuscated name with the name the sources use. The rgs script itself is not enough:
     it lists many fields twice (a name and a searge name) and the decompile used only one of them.
  2. The sources are flat (JAD puts net/minecraft/client/Minecraft in the default package with the rest), so every
     class compiles into the default package. The table maps each back to its obfuscated class.
  3. RetroGuard renames members and classes but doesn't move a class between packages, so a last pass renames the few
     classes that live in a package (Minecraft, MinecraftApplet) in the written classes' constant pools.

The output goes to reobf/<side>/, with temp/<label>_ro.srg, which mods.obf_map reads for the class names.
"""
import os
import re
import shutil
import struct
import subprocess
import zipfile

PROTECTED = ('paulscode/', 'com/jcraft/')


def _read_pool(data):
    """(entries, end offset): entries[i] = (tag, raw bytes after the tag, value) for the constant pool."""
    count = struct.unpack('>H', data[8:10])[0]
    entries = [None] * count
    pos = 10
    i = 1
    while i < count:
        tag = data[pos]
        if tag == 1:
            n = struct.unpack('>H', data[pos + 1:pos + 3])[0]
            raw = data[pos + 1:pos + 3 + n]
            entries[i] = (tag, raw, raw[2:].decode('utf-8', 'surrogatepass'))
            pos += 3 + n
        else:
            size = {3: 4, 4: 4, 5: 8, 6: 8, 7: 2, 8: 2, 9: 4, 10: 4, 11: 4, 12: 4, 15: 3, 16: 2, 18: 4}.get(tag)
            if size is None:
                raise ValueError('constant pool tag %d' % tag)
            raw = data[pos + 1:pos + 1 + size]
            value = struct.unpack('>H', raw[:2])[0] if tag in (7, 8, 16) else None
            entries[i] = (tag, raw, value)
            pos += 1 + size
            if tag in (5, 6):
                i += 1
        i += 1
    return entries, pos


def members(data):
    """([(name, desc)] of the fields, [(name, desc)] of the methods), in the class file's order."""
    cp, pos = _read_pool(data)
    pos += 6
    nif = struct.unpack('>H', data[pos:pos + 2])[0]
    pos += 2 + 2 * nif
    out = []
    for _ in range(2):
        n = struct.unpack('>H', data[pos:pos + 2])[0]
        pos += 2
        lst = []
        for _ in range(n):
            ni, di, na = struct.unpack('>HHH', data[pos + 2:pos + 8])
            pos += 8
            for _ in range(na):
                pos += 6 + struct.unpack('>I', data[pos + 2:pos + 6])[0]
            lst.append((cp[ni][2], cp[di][2]))
        out.append(lst)
    return out[0], out[1]


def read_names(path):
    """The "names" a build renamed the decompiled members with (build_mod.apply_names): {searge name: name}."""
    table = {}
    if os.path.isfile(path):
        with open(path, encoding='utf-8') as fh:
            for line in fh:
                parts = line.split('#', 1)[0].split()
                if len(parts) == 2:
                    table[parts[0]] = parts[1]
    return table


def write_srg(obf_jar, rg_jar, out, names=None):
    """
    Writes the SRG (obfuscated -> source names, as MCP 4's client_ro.srg); returns {obf class: source class}. names:
    the renames applied to the decompiled members (read_names), so the table has the names the sources have.
    """
    names = names or {}
    with zipfile.ZipFile(obf_jar) as obf, zipfile.ZipFile(rg_jar) as rg:
        obf_order = [n[:-6] for n in obf.namelist() if n.endswith('.class')]
        rg_order = [n[:-6] for n in rg.namelist() if n.endswith('.class')]
        if len(obf_order) != len(rg_order):
            raise RuntimeError('%s and %s hold different classes; decompile again' % (obf_jar, rg_jar))
        classes, rg_path = {}, {}
        for o, d in zip(obf_order, rg_order):
            if not o.startswith(PROTECTED):
                classes[o] = d.rsplit('/', 1)[-1]
                rg_path[o] = d

        def src_desc(desc):
            return re.sub(r'L([^;]+);', lambda m: 'L%s;' % classes.get(m.group(1), m.group(1)), desc)

        lines = ['PK: . .'] + ['CL: %s %s' % (o, d) for o, d in sorted(classes.items())]
        for o, d in sorted(classes.items()):
            of, om = members(obf.read(o + '.class'))
            df, dm = members(rg.read(rg_path[o] + '.class'))
            if len(of) != len(df) or len(om) != len(dm):
                raise RuntimeError('%s and its renamed copy %s differ' % (o, rg_path[o]))
            lines += ['FD: %s/%s %s/%s' % (o, on, d, names.get(dn, dn)) for (on, _), (dn, _) in zip(of, df)]
            lines += ['MD: %s/%s %s %s/%s %s' % (o, on, odesc, d, names.get(dn, dn), src_desc(odesc))
                      for (on, odesc), (dn, _) in zip(om, dm) if not on.startswith('<')]
    with open(out, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('\n'.join(lines) + '\n')
    return classes


def repackage(data, renames):
    """
    The class file with the classes of renames ({'Minecraft': 'net/minecraft/client/Minecraft'}) renamed in its
    constant pool: class entries, and descriptors and signatures (L<name>;). A string literal that happens to equal a
    class's name keeps its text: a class entry sharing its text with one gets an entry of its own.
    """
    cp, end = _read_pool(data)
    strings = {e[2] for e in cp if e and e[0] == 8}
    extra = []
    count = len(cp)

    def utf8(text):
        raw = text.encode('utf-8', 'surrogatepass')
        return (1, struct.pack('>H', len(raw)) + raw, text)
    pattern = re.compile(r'L(%s);' % '|'.join(re.escape(k) for k in renames))
    for i, e in enumerate(cp):
        if not e or e[0] != 7:
            continue
        name = cp[e[2]][2]
        new = renames.get(name) or (pattern.sub(lambda m: 'L%s;' % renames[m.group(1)], name) if name.startswith('[') else name)
        if new == name:
            continue
        if e[2] in strings:
            extra.append(utf8(new))
            cp[i] = (7, struct.pack('>H', count + len(extra) - 1), count + len(extra) - 1)
        else:
            cp[e[2]] = utf8(new)
    for i, e in enumerate(cp):
        if e and e[0] == 1 and i not in strings and 'L' in e[2] and ';' in e[2]:
            new = pattern.sub(lambda m: 'L%s;' % renames[m.group(1)], e[2])
            if new != e[2]:
                cp[i] = utf8(new)
    cp += extra
    out = bytearray(data[:8]) + struct.pack('>H', len(cp))
    for e in cp[1:]:
        if e is not None:
            out += bytes([e[0]]) + e[1]
    return bytes(out + data[end:])


def reobfuscate(side, label, retroguard, classpath, log):
    """side: the recipe's side (jar, bin, cls); writes reobf/<side bin name>/. Returns the output folder."""
    obf_jar, bin_dir = side['jar'], side['bin']
    rg_jar = side.get('rgjar') or 'temp/minecraft_rg.jar'
    if not os.path.isfile(rg_jar):
        raise RuntimeError('%s is missing: decompile again' % rg_jar)
    os.makedirs('temp', exist_ok=True)
    srg = os.path.join('temp', '%s_ro.srg' % label)
    classes = write_srg(obf_jar, rg_jar, srg, read_names(os.path.join('conf', '%s_names.txt' % label)))
    log('    %d classes in %s' % (len(classes), srg))

    # A recompiled class named like an obfuscated one it doesn't stand for (RevEng's sound library stand-in eo,
    # MathHelper's obfuscated name) would clash with that class in the output.
    targets = set(classes) - set(classes.values())
    recomp = os.path.join('temp', '%s_recomp.jar' % label)
    reobf_jar = os.path.join('temp', '%s_reobf.jar' % label)
    with zipfile.ZipFile(recomp, 'w', zipfile.ZIP_DEFLATED) as zf:
        for base, _, files in os.walk(bin_dir):
            for f in files:
                rel = os.path.relpath(os.path.join(base, f), bin_dir).replace(os.sep, '/')
                if rel.endswith('.class') and rel[:-6] in targets:
                    continue
                zf.write(os.path.join(base, f), rel)
    with open(os.path.join('temp', 'retroguard_ro.cfg'), 'w') as fh:
        fh.write('.option Application\n.option Applet\n.option Repackage\n.option Annotations\n'
                 '.option MapClassString\n.attribute LineNumberTable\n.attribute EnclosingMethod\n'
                 '.attribute Deprecated\n.attribute SourceFile\n.attribute LocalVariableTable\n'
                 '.option Generic\n.attribute LocalVariableTypeTable\n')
    cfg = os.path.join('temp', '%s_ro.cfg' % label)
    with open(cfg, 'w') as fh:
        for key, value in (('startindex', '0'), ('input', obf_jar), ('output', 'temp/%s_ro_unused.jar' % label),
                           ('reobinput', recomp), ('reoboutput', reobf_jar), ('script', 'temp/retroguard_ro.cfg'),
                           ('log', 'logs/%s_ro.log' % label), ('packages', srg), ('classes', srg), ('fields', srg),
                           ('methods', srg), ('reob', srg), ('nplog', 'logs/%s_deob_ro.log' % label),
                           ('rolog', 'logs/%s_reob.log' % label)) + tuple(
                               ('protectedpackage', p.rstrip('/')) for p in PROTECTED):
            fh.write('%s = %s\n' % (key, value))
    if os.path.isfile(reobf_jar):
        os.remove(reobf_jar)
    os.makedirs('logs', exist_ok=True)
    cmd = ['java', '-cp', os.pathsep.join([retroguard] + classpath), 'RetroGuard', '-notch', cfg]
    log('[cmd]' + ' '.join(cmd))
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    text = proc.stdout.decode('utf-8', 'replace')
    if proc.returncode or 'RetroGuard error' in text or 'Unrecoverable error' in text or not os.path.isfile(reobf_jar):
        raise RuntimeError('RetroGuard failed: %s' % (text.strip().split('\n') or ['?'])[-1])

    renames = {d: o for o, d in classes.items() if '/' in o}
    out_dir = os.path.join('reobf', os.path.basename(bin_dir.rstrip('/')))
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    n = 0
    with zipfile.ZipFile(reobf_jar) as zf:
        for name in zf.namelist():
            if not name.endswith('.class'):
                continue
            data = repackage(zf.read(name), renames) if renames else zf.read(name)
            target = renames.get(name[:-6], name[:-6]) + '.class'
            path = os.path.join(out_dir, target)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as fh:
                fh.write(data)
            n += 1
    log('    %d classes -> %s' % (n, out_dir))
    return out_dir
