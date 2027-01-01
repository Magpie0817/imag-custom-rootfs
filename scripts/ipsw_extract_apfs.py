#!/usr/bin/env python3
"""Extract the raw APFS partition image from an iOS IPSW's OS dmg (UDIF).

Usage:
    python ipsw_extract_apfs.py <ipsw> <out.bin> [dmg-entry-name]

The OS dmg inside an IPSW is usually stored uncompressed in the zip, so this
script reads the UDIF metadata (koly + plist) and streams the "Apple_APFS"
blkx partition out as a raw disk image (the same layout that `imag-apfs`
and `imag-dmg rebuild` expect).

Only needs the standard library (zlib/plistlib/zipfile).
"""
import os
import plistlib
import struct
import sys
import time
import zipfile
import zlib


def local_data_offset(ipsw_path, zi):
    """Return the absolute file offset of a zip entry's stored data."""
    with open(ipsw_path, 'rb') as f:
        f.seek(zi.header_offset)
        hdr = f.read(30)
        if hdr[:4] != b'PK\x03\x04':
            raise ValueError('bad local header for %s' % zi.filename)
        nlen, elen = struct.unpack('<HH', hdr[26:30])
        return zi.header_offset + 30 + nlen + elen


def pick_dmg(zf, dmg_name):
    dmgs = [i for i in zf.infolist() if i.filename.lower().endswith('.dmg')]
    if not dmgs:
        raise SystemExit('no .dmg entry in IPSW')
    if dmg_name:
        for i in dmgs:
            if i.filename == dmg_name or os.path.basename(i.filename) == dmg_name:
                return i
        raise SystemExit('dmg entry not found: %s (have: %s)' % (dmg_name, [i.filename for i in dmgs]))
    # The OS/rootfs dmg is the biggest one
    return max(dmgs, key=lambda i: i.file_size)


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    ipsw, out_path = sys.argv[1], sys.argv[2]
    dmg_name = sys.argv[3] if len(sys.argv) > 3 else None

    zf = zipfile.ZipFile(ipsw)
    zi = pick_dmg(zf, dmg_name)
    dmg_size = zi.file_size
    data_off = local_data_offset(ipsw, zi)
    print('dmg entry: %s (%.1f MB, data offset %d)' % (zi.filename, dmg_size / 1048576.0, data_off))

    f = open(ipsw, 'rb')
    f.seek(data_off + dmg_size - 512)
    koly = f.read(512)
    if koly[:4] != b'koly':
        raise SystemExit('not a UDIF dmg (no koly)')
    xml_off, xml_len = struct.unpack('>QQ', koly[216:232])
    f.seek(data_off + xml_off)
    pl = plistlib.loads(f.read(xml_len))
    blkx = pl['resource-fork']['blkx']

    part = None
    for e in blkx:
        if 'Apple_APFS' in (e.get('Name') or ''):
            part = e
            break
    if part is None:
        part = max(blkx, key=lambda e: struct.unpack('>I', e['Data'][200:204])[0])
    d = part['Data']
    n = struct.unpack('>I', d[200:204])[0]
    print('partition: %s, %d chunks' % (part.get('Name'), n))

    t0 = time.time()
    total = 0
    with open(out_path, 'wb') as out:
        pos = 0
        for i in range(n):
            o = 204 + i * 40
            ctype, _misc, sector, count, coff, clen = struct.unpack('>IIQQQQ', d[o:o + 40])
            if ctype == 0xFFFFFFFF:
                break
            raw_len = count * 512
            if raw_len == 0:
                continue
            want = sector * 512
            if want > pos:
                out.write(b'\0' * (want - pos))
                pos = want
            elif want < pos:
                raise SystemExit('overlapping chunk %d at sector %d' % (i, sector))
            if ctype == 2:            # zero fill
                out.write(b'\0' * raw_len)
            elif ctype == 1:          # raw copy
                f.seek(data_off + coff)
                out.write(f.read(raw_len))
            elif ctype == 0x80000005:  # zlib
                f.seek(data_off + coff)
                comp = f.read(clen)
                buf = zlib.decompress(comp)
                if len(buf) > raw_len:
                    buf = buf[:raw_len]
                out.write(buf)
                if len(buf) < raw_len:
                    out.write(b'\0' * (raw_len - len(buf)))
            else:
                raise SystemExit('unsupported chunk type %#x (chunk %d)' % (ctype, i))
            pos += raw_len
            total += raw_len
            if (i & 0xFF) == 0:
                print('\r  %.1f MB  (%.0fs)' % (total / 1048576.0, time.time() - t0), end='', flush=True)
    print('\nwrote %s (%.1f MB) in %.1fs' % (out_path, total / 1048576.0, time.time() - t0))
    return 0


if __name__ == '__main__':
    sys.exit(main())
