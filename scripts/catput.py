#!/usr/bin/env python3
"""Put a local file to the device using `cat > remote` over paramiko SSH.

Some minimal dropbear builds (checkra1n ramdisk / iOS 12 jailbreak) don't
provide an SFTP subsystem, so this streams the bytes through an exec channel.

Usage:
    python catput.py <local> <remote-device-path> [port]

Default port is 44 (checkra1n's USB-mux SSH, root/alpine). Requires paramiko
and usbmuxd_lite on 127.0.0.1:27016; uses make_transport() from sshx.py.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sshx import make_transport

if len(sys.argv) < 3:
    print(__doc__)
    sys.exit(1)

local, remote = sys.argv[1], sys.argv[2]
port = int(sys.argv[3]) if len(sys.argv) > 3 else 44
data = open(local, 'rb').read()
t = make_transport(port)
ch = t.open_session()
ch.exec_command('cat > "%s"' % remote)
off = 0
while off < len(data):
    n = ch.send(data[off:off + 32768])
    if n is None:
        raise SystemExit('send failed at %d' % off)
    off += n
ch.shutdown_write()
deadline = time.time() + 20
while time.time() < deadline and not ch.exit_status_ready():
    time.sleep(0.05)
rc = ch.exit_status if ch.exit_status_ready() else None
t.close()
print('OK' if rc == 0 else 'FAIL rc=%s' % rc, len(data), '->', remote)
