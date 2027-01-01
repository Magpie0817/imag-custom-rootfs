#!/usr/bin/env python3
"""Run a command on the device over usbmuxd_lite -> paramiko SSH.

Usage: python sshx.py [--port N] [--put local remote] [--get remote local] -- <command...>
Default device port: 44 (checkra1n jailbreak SSH), user root / alpine.
"""
import os, sys, time, socket, struct, plistlib
import paramiko

MUX_HOST, MUX_PORT = '127.0.0.1', 27016
USER, PASSWORD = 'root', 'alpine'


def recvn(s, n):
    b = b''
    while len(b) < n:
        d = s.recv(n - len(b))
        if not d:
            raise EOFError
        b += d
    return b


def mux_call(req, timeout=5):
    s = socket.create_connection((MUX_HOST, MUX_PORT), timeout=timeout)
    xml = plistlib.dumps(req)
    s.sendall(struct.pack('<IIII', 16 + len(xml), 1, 8, 1) + xml)
    hdr = recvn(s, 16)
    ln, _, _, _ = struct.unpack('<IIII', hdr)
    body = recvn(s, ln - 16)
    s.close()
    return plistlib.loads(body)


def mux_connect(devid, devport, timeout=10):
    s = socket.create_connection((MUX_HOST, MUX_PORT), timeout=timeout)
    s.settimeout(30)
    pnum = struct.unpack('<H', struct.pack('>H', devport))[0]
    xml = plistlib.dumps({'MessageType': 'Connect', 'DeviceID': devid, 'PortNumber': pnum})
    s.sendall(struct.pack('<IIII', 16 + len(xml), 1, 8, 1) + xml)
    hdr = recvn(s, 16)
    ln, _, _, _ = struct.unpack('<IIII', hdr)
    body = recvn(s, ln - 16)
    r = plistlib.loads(body)
    if r.get('Number') != 0:
        s.close()
        return None
    return s


def make_transport(port, retries=6):
    devs = mux_call({'MessageType': 'ListDevices'}).get('DeviceList') or []
    if not devs:
        raise RuntimeError('no usbmux device')
    devid = int(devs[0]['DeviceID'])
    last = None
    for i in range(retries):
        sock = mux_connect(devid, port)
        if sock is None:
            last = 'connect refused'
            time.sleep(1.0)
            continue
        try:
            t = paramiko.Transport(sock)
            t.banner_timeout = 30
            t.handshake_timeout = 40
            t.connect(username=USER, password=PASSWORD)
            return t
        except Exception as e:
            last = e
            try:
                sock.close()
            except Exception:
                pass
            time.sleep(1.0)
    raise RuntimeError('ssh connect failed: %r' % (last,))


def main():
    port = 44
    args = sys.argv[1:]
    put = get = None
    while args and args[0].startswith('--'):
        if args[0] == '--port':
            port = int(args[1]); args = args[2:]
        elif args[0] == '--put':
            put = (args[1], args[2]); args = args[3:]
        elif args[0] == '--get':
            get = (args[1], args[2]); args = args[3:]
        elif args[0] == '--':
            args = args[1:]; break
        else:
            break
    cmd = ' '.join(args)
    t = make_transport(port)
    try:
        if put or get:
            sftp = paramiko.SFTPClient.from_transport(t)
            if put:
                sftp.put(put[0], put[1])
                print('PUT OK', put[0], '->', put[1])
            if get:
                sftp.get(get[0], get[1])
                print('GET OK', get[0], '->', get[1])
            sftp.close()
        if cmd:
            ch = t.open_session()
            ch.settimeout(120)
            ch.exec_command(cmd)
            out = b''
            err = b''
            deadline = time.time() + 120
            while time.time() < deadline:
                if ch.recv_ready():
                    out += ch.recv(65536)
                if ch.recv_stderr_ready():
                    err += ch.recv_stderr(65536)
                if ch.exit_status_ready():
                    break
                if not ch.recv_ready() and not ch.recv_stderr_ready():
                    time.sleep(0.05)
            while ch.recv_ready():
                out += ch.recv(65536)
            while ch.recv_stderr_ready():
                err += ch.recv_stderr(65536)
            rc = ch.exit_status if ch.exit_status_ready() else None
            sys.stdout.write(out.decode('utf-8', 'replace'))
            if err:
                sys.stderr.write(err.decode('utf-8', 'replace'))
            print('\n[rc=%s]' % rc)
    finally:
        t.close()


if __name__ == '__main__':
    main()
