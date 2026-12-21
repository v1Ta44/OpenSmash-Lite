"""Offline NARENA01 v2 compatibility and real embedded matcher integration.

No game dump, keys, network or running emulator is required. The optional
SSBU_NATIVE_ARENA_REFERENCE checkout supplies the upstream Rust transport and
C matcher. It is read only, and all compiler output goes to a temporary folder.
The fixed upstream golden vectors and Lite-to-Lite scenarios always run.
"""
import ctypes as C
import gc
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import cc

REFERENCE = Path(os.environ.get('SSBU_NATIVE_ARENA_REFERENCE',
    r'C:\Users\haoye\Documents\Codex\2026-12-19\ssbu-1v1-mod-eden0-2-0\work\native-arena'))
U8P = C.POINTER(C.c_ubyte)
NONCE = C.CFUNCTYPE(C.c_uint64, C.c_void_p)
SEND = C.CFUNCTYPE(None, C.c_void_p, C.c_uint32, U8P, C.c_size_t)


class Message(C.Structure):
    _fields_ = [('kind', C.c_uint), ('id', C.c_uint32), ('ip', C.c_uint32),
                ('port', C.c_uint16), ('server_port', C.c_uint16), ('ok', C.c_int),
                ('data', C.c_void_p), ('size', C.c_size_t)]


DELIVER = C.CFUNCTYPE(None, C.c_void_p, C.POINTER(Message))


class Io(C.Structure):
    _fields_ = [('ctx', C.c_void_p), ('nonce', NONCE), ('send', SEND), ('deliver', DELIVER)]


def bind(dll, name, result, *args):
    f = getattr(dll, name)
    f.restype, f.argtypes = result, args
    return f


def build_dll(folder, peer=False):
    runtime = ROOT / 'runtime'
    if peer:
        runtime = folder / 'vendor'
        runtime.mkdir()
        for src in (REFERENCE / 'vendor/opensmash-nex').glob('*'):
            if src.suffix in ('.c', '.h'):
                shutil.copyfile(src, runtime / src.name)
    dll = folder / ('peer.dll' if peer else 'lite.dll')
    cmd = [cc.CLANG, *cc.BASE_CFLAGS, *cc.LINK_FLAGS, '/O1', '/LD', '/I', str(runtime),
           *(['/DNATIVE_ARENA_PEER'] if peer else []),
           str(ROOT / 'tools/dev/nativearenatest.c'), str(runtime / 'net_nex_match.c'),
           str(runtime / 'net_nex_ranked.c'), '/Fe' + str(dll), '/Fo' + str(folder) + os.sep,
           '/link', *cc.LINK_OPTIONS]
    p = subprocess.run(cmd, cwd=folder, text=True, capture_output=True)
    if p.returncode:
        raise AssertionError(p.stdout + p.stderr)
    return C.CDLL(str(dll))


def build_rust(folder):
    """FFI only. Packet validation, CRC and reliable links are upstream Rust."""
    shutil.copyfile(REFERENCE / 'transport/src/lib.rs', folder / 'transport.rs')
    wrapper = folder / 'transport_ffi.rs'
    wrapper.write_text('''
#[path="transport.rs"] mod transport;
use transport::{Link, Packet, Message};
use std::{slice,ptr};
unsafe fn output(items: Vec<Vec<u8>>, out: *mut u8) -> usize {
    let mut n=0;
    for b in items {
        ptr::copy_nonoverlapping((b.len() as u32).to_le_bytes().as_ptr(),out.add(n),4);
        n+=4;
        ptr::copy_nonoverlapping(b.as_ptr(),out.add(n),b.len()); n+=b.len();
    } n
}
#[no_mangle] pub unsafe extern "C" fn rt_wire(b:*const u8,n:usize,out:*mut u8)->usize {
    match Packet::decode(slice::from_raw_parts(b,n)) {
        Ok(p)=>output(vec![p.encode().unwrap()],out),Err(_)=>0
    }
}
#[no_mangle] pub unsafe extern "C" fn rt_message(b:*const u8,n:usize,out:*mut u8)->usize {
    match Message::decode(slice::from_raw_parts(b,n)) {
        Ok(p)=>output(vec![p.encode().unwrap()],out),Err(_)=>0
    }
}
#[no_mangle] pub extern "C" fn rt_new(a:u64,b:u64,e:u64)->*mut Link {
    Box::into_raw(Box::new(Link::new(a,b,e)))
}
#[no_mangle] pub unsafe extern "C" fn rt_free(p:*mut Link) { drop(Box::from_raw(p)); }
#[no_mangle] pub unsafe extern "C" fn rt_enqueue(p:*mut Link,b:*const u8,n:usize)->bool {
    (*p).enqueue(slice::from_raw_parts(b,n).to_vec()).is_ok()
}
#[no_mangle] pub unsafe extern "C" fn rt_receive(p:*mut Link,b:*const u8,n:usize,out:*mut u8)->usize {
    match Packet::decode(slice::from_raw_parts(b,n)) {
        Ok(packet)=>output((*p).receive(&packet),out),Err(_)=>0
    }
}
#[no_mangle] pub unsafe extern "C" fn rt_poll(p:*mut Link,t:u64,out:*mut u8)->usize {
    output((*p).poll(t).unwrap().into_iter().map(|p| p.encode().unwrap()).collect(),out)
}
''', encoding='utf-8')
    env = os.environ.copy()
    libs = []
    for pattern in ('VC/Tools/MSVC/*/lib/x64', 'Windows Kits/10/Lib/*/um/x64', 'Windows Kits/10/Lib/*/ucrt/x64'):
        libs.extend(str(p) for p in (ROOT / 'deps/msvc').glob(pattern))
    env['LIB'] = ';'.join(libs)
    dest = folder / 'rust_transport.dll'
    cmd = ['rustc', '--edition=2021', '--crate-type=cdylib', '-Awarnings', '-C',
           'linker=' + str(ROOT / 'deps/llvm/bin/lld-link.exe'), str(wrapper), '-o', str(dest)]
    p = subprocess.run(cmd, cwd=folder, env=env, text=True, capture_output=True)
    if p.returncode:
        raise AssertionError(p.stdout + p.stderr)
    d = C.CDLL(str(dest))
    for name in ('wire', 'message'):
        bind(d, 'rt_'+name, C.c_size_t, C.c_char_p, C.c_size_t, C.c_void_p)
    bind(d, 'rt_new', C.c_void_p, C.c_uint64, C.c_uint64, C.c_uint64)
    bind(d, 'rt_free', None, C.c_void_p)
    bind(d, 'rt_enqueue', C.c_bool, C.c_void_p, C.c_char_p, C.c_size_t)
    bind(d, 'rt_receive', C.c_size_t, C.c_void_p, C.c_char_p, C.c_size_t, C.c_void_p)
    bind(d, 'rt_poll', C.c_size_t, C.c_void_p, C.c_uint64, C.c_void_p)
    return d


def chunks(out, n):
    r = Reader(out.raw[:n])
    result = []
    while r.p < len(r.b):
        result.append(r.buf())
    return result


STREAM = C.CFUNCTYPE(None, C.c_void_p, C.c_uint32, C.c_uint16, C.c_uint16, U8P, C.c_size_t)
DGRAM = C.CFUNCTYPE(None, C.c_void_p, C.c_uint32, C.c_uint16, C.c_uint32, C.c_uint16, U8P, C.c_size_t)


class ReferencePeer:
    """Stable-room test worker using upstream Rust links and upstream C matcher.

    Python only supplies the room network, clock, channels and beacon loop.
    Timeout/election edge cases are exercised separately against Lite.
    """
    def __init__(self, net, index, priority, rust, matcher):
        self.net, self.rt, self.dll = net, rust, matcher
        self.ip = 0xc0a83200 + index
        self.node = priority << 32 | self.ip
        self.host, self.epoch, self.server = 0, 0, None
        self.alive, self.events, self.peers, self.links, self.channels = True, [], {}, {}, {}
        self.callbacks = (STREAM(self.stream_out), DGRAM(self.datagram_out))
        self.beacon = 500
        net.nodes.append(self)

    def link(self, node):
        if node not in self.links:
            self.links[node] = self.rt.rt_new(self.node, node, self.epoch)
        return self.links[node]

    def tick(self):
        if not self.host and self.net.now >= 2500 and self.node < min(self.peers.keys(), default=2**64):
            self.host, self.epoch = self.node, self.node + 1
            self.server = self.dll.natest_matcher(None, *self.callbacks)
        if self.net.now >= self.beacon:
            self.beacon = self.net.now + 500
            self.net.send(self, 0xffffffff, wire(2 if self.server else 1, self.node,
                          epoch=self.epoch if self.server else 0, payload=BUILD))
        for node, link in list(self.links.items()):
            out = C.create_string_buffer(16000)
            for packet in chunks(out, self.rt.rt_poll(link, self.net.now, out)):
                self.net.send(self, self.peers[node], packet)

    def receive(self, ip, b):
        out = C.create_string_buffer(40000)
        if not self.rt.rt_wire(b, len(b), out):
            return
        f = fields(b)
        kind, node, epoch = f[2], f[4], f[6]
        self.peers[node] = ip
        if kind == 2 and (not self.host or node < self.host):
            self.host, self.epoch = node, epoch
        if kind >= 3 and self.host and epoch == self.epoch:
            for data in chunks(out, self.rt.rt_receive(self.link(node), b, len(b), out)):
                if self.server:
                    self.serve(node, data)
                else:
                    self.deliver(data)

    def enqueue(self, node, data):
        assert self.rt.rt_enqueue(self.link(node), data, len(data))

    def reply(self, node, data):
        if node == self.node:
            self.deliver(data)
        else:
            self.enqueue(node, data)

    def deliver(self, b):
        kind = b[0]
        if kind in (2, 3, 4):
            ident = int.from_bytes(b[1:5], 'little')
            self.events.append((kind, ident, 0, 0, 0, b[5] if kind == 2 else 0, b[5:] if kind == 3 else b''))
        elif kind == 6:
            port, sport, ip = struct.unpack('<HHI', b[1:9])
            self.events.append((kind, 0, ip, port, sport, 0, b[9:]))

    def submit(self, m):
        data = C.string_at(m.data, m.size) if m.size else b''
        if m.kind == 1:
            b = bytes([1])+u32(m.id)+struct.pack('<HH', m.port, m.server_port)
        elif m.kind == 5:
            b = bytes([5])+struct.pack('<HHI', m.port, m.server_port, m.ip)+data
        else:
            b = bytes([m.kind])+u32(m.id)+data
        if self.server:
            self.serve(self.node, b)
        else:
            self.enqueue(self.host, b)
        return 1

    def serve(self, node, b):
        ip = self.ip if node == self.node else self.peers[node]
        kind = b[0]
        ident = int.from_bytes(b[1:5], 'little')
        if kind == 1:
            port, sport = struct.unpack('<HH', b[5:])
            ok = self.dll.natest_open(self.server, ip, port, sport)
            if ok:
                self.channels[node, ident] = (ip, port, sport)
            self.reply(node, b'\2'+u32(ident)+bytes([bool(ok)]))
        elif kind in (3, 4) and (node, ident) in self.channels:
            ip, port, sport = self.channels[node, ident]
            if kind == 3:
                assert self.dll.natest_bytes(self.server, ip, port, sport, b[5:], len(b)-5)
            else:
                self.dll.natest_close(self.server, ip, port, sport)
                del self.channels[node, ident]
        elif kind == 5:
            port, sport, dst = struct.unpack('<HHI', b[1:9])
            self.dll.natest_datagram(self.server, ip, port, sport, dst, b[9:], len(b)-9)

    def stream_out(self, _, ip, port, sport, p, n):
        for (node, ident), channel in self.channels.items():
            if channel == (ip, port, sport):
                data = C.string_at(p, n)
                for i in range(0, len(data), 1135):
                    self.reply(node, b'\3'+u32(ident)+data[i:i+1135])
                return

    def datagram_out(self, _, ip, port, src, sport, p, n):
        node = self.node if ip == self.ip else next(node for node, addr in self.peers.items() if addr == ip)
        self.reply(node, b'\6'+struct.pack('<HHI', port, sport, src)+C.string_at(p, n))

    def close(self):
        if self.server:
            self.dll.natest_matcher_free(self.server)
            self.server = None
        for link in self.links.values():
            self.rt.rt_free(link)
        self.links.clear()


def wire(kind, sender, target=0, epoch=0, seq=0, ack=0, payload=b''):
    b = struct.pack('<8sHBBQQQQQHH', b'NARENA01', 2, kind, 0, sender,
                    target, epoch, seq, ack, len(payload), 0) + payload
    return b + struct.pack('<I', zlib.crc32(b))


def fields(b):
    return struct.unpack('<8sHBBQQQQQHH', b[:56])


def msg(kind, ident=0, port=0, sport=0, ip=0, data=b'', ok=False):
    return Message(kind, ident, ip, port, sport, ok, C.cast(C.c_char_p(data), C.c_void_p), len(data))


BUILD = bytes(range(20))
# Generated by transport/src/lib.rs Packet, Message and Link, upstream v0.1.0.
GOLDEN = '''
4e4152454e413031020001000232a8c040302010000000000000000000000000000000000000000000000000000000000000000014000000000102030405060708090a0b0c0d0e0f1011121320681622
4e4152454e413031020002000232a8c040302010000000000000000088776655443322110000000000000000000000000000000014000000000102030405060708090a0b0c0d0e0f1011121393969e62
4e4152454e413031020003000232a8c0403020100332a8c0ddccbbaa88776655443322110100000000000000000000000000000009000000017856341212a460ea2eb1e5bc
4e4152454e413031020003000232a8c0403020100332a8c0ddccbbaa88776655443322110200000000000000000000000000000006000000020100000001cbdc91a3
4e4152454e413031020003000232a8c0403020100332a8c0ddccbbaa88776655443322110300000000000000000000000000000008000000030200000000ff11a3a2220b
4e4152454e413031020003000232a8c0403020100332a8c0ddccbbaa8877665544332211040000000000000000000000000000000500000004030000000da2a955
4e4152454e413031020003000232a8c0403020100332a8c0ddccbbaa8877665544332211050000000000000000000000000000000d000000053930292701000d0a00000065b5c27769
4e4152454e413031020003000232a8c0403020100332a8c0ddccbbaa8877665544332211060000000000000000000000000000000d0000000639308d27feff0d0a00000066a9a86d02
4e4152454e413031020004000332a8c0ddccbbaa0232a8c04030201088776655443322110000000000000000060000000000000000000000e6b8176a
'''


class Network:
    def __init__(self):
        self.now, self.nodes, self.queue, self.trace = 0, [], [], []
        self.filter = lambda src, dst, b: [b]

    def send(self, src, dst, b):
        self.trace.append((self.now, src.ip, dst, b))
        for n in self.nodes:
            if n is not src and n.alive and (dst == n.ip or dst & 255 == 255):
                for packet in self.filter(src, n, b):
                    self.queue.append((n, src.ip, packet))

    def step(self, ms=10):
        self.now += ms
        for n in self.nodes:
            if n.alive:
                n.tick()
        pending, self.queue = self.queue, []
        for n, src, b in pending:
            if n.alive:
                n.receive(src, b)

    def run(self, ms):
        for _ in range((ms + 9) // 10):
            self.step()

    def close(self):
        for n in self.nodes:
            n.close()


class Lite:
    def __init__(self, net, dll, index, priority=None, build=BUILD):
        self.net, self.dll, self.ip = net, dll, 0xc0a83200 + index
        self.alive, self.events = True, []
        self.serial = (priority if priority is not None else index) << 32
        self.callbacks = (NONCE(self.nonce), SEND(self.send), DELIVER(self.deliver))
        self.io = Io(None, *self.callbacks)
        self.ptr = dll.natest_new(self.io, self.ip, build, net.now)
        assert self.ptr
        net.nodes.append(self)

    def nonce(self, _):
        self.serial += 1
        return self.serial

    def send(self, _, dst, p, n):
        self.net.send(self, dst, C.string_at(p, n))

    def deliver(self, _, p):
        m = p.contents
        self.events.append((m.kind, m.id, m.ip, m.port, m.server_port, m.ok,
                            C.string_at(m.data, m.size) if m.size else b''))

    def state(self, field, node=0):
        return self.dll.natest_state(self.ptr, node, field)

    def tick(self):
        self.dll.natest_tick(self.ptr, self.net.now)

    def receive(self, ip, b):
        self.dll.natest_receive(self.ptr, ip, b, len(b), self.net.now)

    def submit(self, m):
        return self.dll.natest_submit(self.ptr, C.byref(m))

    def close(self):
        if self.ptr:
            self.dll.natest_free(self.ptr)
            self.ptr = None


def u32(n):
    return struct.pack('<I', n)


def u64(n):
    return struct.pack('<Q', n)


def string(s):
    b = s.encode() + b'\0'
    return struct.pack('<H', len(b)) + b


def buffer(b):
    return u32(len(b)) + b


def structure(b):
    return b'\0' + buffer(b)


class Reader:
    def __init__(self, b):
        self.b, self.p = b, 0

    def take(self, n):
        b = self.b[self.p:self.p+n]
        assert len(b) == n, (self.p, n, self.b.hex())
        self.p += n
        return b

    def num(self, n=4):
        return int.from_bytes(self.take(n), 'little')

    def buf(self):
        return self.take(self.num())

    def text(self):
        return self.take(self.num(2))[:-1].decode()

    def st(self):
        self.num(1)
        return Reader(self.buf())


def session(r):
    g = r.st()
    if not g.b:
        g = r.st()
    out = dict(gid=g.num(), owner=g.num(8), host=g.num(8))
    m = r.st()
    m.num()
    for _ in range(m.num()):
        m.num()
    m.num(1), m.num()
    out['app'] = m.buf()
    out['count'], out['progress'], out['key'] = m.num(), m.num(1), m.buf()
    return out


class Client:
    """A game-side PRUDP Lite client, sent through the real arena bridge."""
    def __init__(self, node, ident, sport):
        self.node, self.ident, self.sport = node, ident, sport
        self.seq, self.call, self.pending = 2, 1, b''
        assert node.submit(msg(1, ident, 42000 + ident, sport))
        node.net.run(500)
        assert any(e[0] == 2 and e[1] == ident and e[5] for e in node.events)

    def send(self, kind, payload=b'', seq=0):
        packet = struct.pack('<BBHBBBBHH', 0x80, 0, len(payload), 0, 0x1f, 1, 0, kind | (14 << 4), seq) + payload
        assert self.node.submit(msg(3, self.ident, data=packet))
        self.node.net.run(600)
        out, keep = [], []
        for e in self.node.events:
            if e[0] == 3 and e[1] == self.ident:
                self.pending += e[6]
            else:
                keep.append(e)
        self.node.events = keep
        while len(self.pending) >= 12:
            n = 12 + self.pending[1] + int.from_bytes(self.pending[2:4], 'little')
            if len(self.pending) < n:
                break
            b, self.pending = self.pending[:n], self.pending[n:]
            out.append((int.from_bytes(b[8:10], 'little'), b[12+b[1]:]))
        return out

    def connect(self, payload=b''):
        assert any(k & 15 == 0 and k >> 4 & 1 for k, _ in self.send(0))
        replies = self.send(1, payload, 1)
        return next(b for k, b in replies if k & 15 == 1 and k >> 4 & 1)

    def rpc(self, protocol, method, body=b'', success=True):
        cid = self.call
        self.call += 1
        payload = bytes([protocol | 128]) + u32(cid) + u32(method) + body
        out = self.send(2, buffer(payload), self.seq)
        self.seq += 1
        for kind, b in out:
            if kind & 15 != 2 or kind >> 4 & 1:
                continue
            r = Reader(b)
            assert r.num() == len(b) - 4
            p, ok = r.num(1), r.num(1)
            if p & 128:  # Notification request.
                continue
            if ok:
                call, meth = r.num(), r.num()
                if call == cid:
                    assert success and meth == method | 0x8000
                    return Reader(r.b[r.p:])
            else:
                error, call = r.num(), r.num()
                if call == cid:
                    assert not success, (protocol, method, hex(error))
                    return error
        raise AssertionError(('missing RPC response', protocol, method, out))


def login(node, dll, clone=False):
    auth = Client(node, 1, 60000)
    auth.connect()
    nsa = 0x12345678 if clone else node.ip
    info = structure(b'') + structure(string(f'ssbu-port.1.{nsa:016x}.Player'))
    param = u32(3) + string(str(nsa)) + string('AuthenticationInfo') + u32(len(info)+4) + buffer(info)
    r = auth.rpc(10, 6, structure(param + b'\0' + u32(40603) + u32(0))).st()
    pid, ticket = r.num(8), r.buf()
    r.text(), r.num(8), r.text()
    key = r.text()
    out = C.create_string_buffer(4096)
    n = dll.natest_secure(pid, ticket, len(ticket), key.encode(), out)
    sec = Client(node, 2, 60001)
    assert Reader(sec.connect(out.raw[:n])).buf() == u32(42)
    ip = '.'.join(str(x) for x in node.ip.to_bytes(4, 'big'))
    reg = sec.rpc(11, 1, u32(1) + string(f'prudp:/address={ip};port=12345;type=2'))
    assert reg.num() == 0x10001
    sec.pid = pid
    return sec


def create_param():
    g = u32(0) + u64(0)*2 + struct.pack('<HH', 2, 3) + u32(0)*4 + string('Arena')
    m = u32(3) + u32(6) + u32(1) + u32(0)*5 + b'\1' + u32(0) + buffer(b'positions: fight,fight,spectate')
    m += u32(0) + b'\0' + buffer(b'') + u32(0) + structure(b'') + u64(0) + string('') + u32(0) + b'\0\0' + string('')
    return structure(structure(b'') + structure(g) + structure(m) + u32(0)*3 + string('') + b'\1\0')


def criteria():
    return structure(u32(6) + string('1') + string('')*5 + string('3') + string('')*3 + b'\1\1\0' + u32(0) + b'\1\0')


@unittest.skipUnless(os.name == 'nt', 'clang-cl test adapter requires Windows')
class NativeArenaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='native-arena-')
        cls.folder = Path(cls.temp.name)
        cls.dll = build_dll(cls.folder)
        d = cls.dll
        bind(d, 'natest_new', C.c_void_p, Io, C.c_uint32, C.c_char_p, C.c_uint64)
        bind(d, 'natest_free', None, C.c_void_p)
        bind(d, 'natest_tick', None, C.c_void_p, C.c_uint64)
        bind(d, 'natest_receive', None, C.c_void_p, C.c_uint32, C.c_char_p, C.c_size_t, C.c_uint64)
        bind(d, 'natest_submit', C.c_int, C.c_void_p, C.POINTER(Message))
        bind(d, 'natest_state', C.c_uint64, C.c_void_p, C.c_uint64, C.c_uint)
        for name in ('wire', 'message'):
            bind(d, 'natest_' + name, C.c_size_t, C.c_char_p, C.c_size_t, C.c_void_p)
        bind(d, 'natest_crc', C.c_uint32, C.c_char_p, C.c_size_t)
        bind(d, 'natest_secure', C.c_size_t, C.c_uint64, C.c_char_p, C.c_size_t, C.c_char_p, C.c_void_p)
        cls.rust, cls.matcher = None, None
        if (REFERENCE / 'transport/src/lib.rs').is_file() and shutil.which('rustc'):
            cls.rust = build_rust(cls.folder)
            cls.matcher = m = build_dll(cls.folder, peer=True)
            bind(m, 'natest_matcher', C.c_void_p, C.c_void_p, STREAM, DGRAM)
            bind(m, 'natest_matcher_free', None, C.c_void_p)
            bind(m, 'natest_open', C.c_int, C.c_void_p, C.c_uint32, C.c_uint16, C.c_uint16)
            bind(m, 'natest_bytes', C.c_int, C.c_void_p, C.c_uint32, C.c_uint16, C.c_uint16, C.c_char_p, C.c_size_t)
            bind(m, 'natest_close', None, C.c_void_p, C.c_uint32, C.c_uint16, C.c_uint16)
            bind(m, 'natest_datagram', None, C.c_void_p, C.c_uint32, C.c_uint16, C.c_uint16, C.c_uint32, C.c_char_p, C.c_size_t)

    @classmethod
    def tearDownClass(cls):
        import _ctypes
        for dll in (cls.dll, cls.rust, cls.matcher):
            if dll:
                _ctypes.FreeLibrary(dll._handle)
        cls.dll = None
        cls.rust = cls.matcher = None
        gc.collect()
        cls.temp.cleanup()

    def setUp(self):
        self.net = Network()

    def tearDown(self):
        self.net.close()

    def node(self, index, **kw):
        return Lite(self.net, self.dll, index, **kw)

    def roundtrip(self, codec, b):
        out = C.create_string_buffer(1200)
        n = getattr(self.dll, 'natest_' + codec)(b, len(b), out)
        return out.raw[:n]

    def test_rust_golden_vectors_and_crc(self):
        self.assertEqual(self.dll.natest_crc(b'123456789', 9), 0xcbf43926)
        self.assertEqual(self.dll.natest_crc(b'', 0), 0)
        for text in GOLDEN.split():
            b = bytes.fromhex(text)
            self.assertEqual(self.roundtrip('wire', b), b)
            if b[10] == 3:
                self.assertEqual(self.roundtrip('message', b[56:-4]), b[56:-4])
            self.assertEqual(zlib.crc32(b[:-4]), int.from_bytes(b[-4:], 'little'))

    def test_reject_corruption_truncation_version_and_semantics(self):
        b = bytes.fromhex(GOLDEN.split()[2])
        for n in range(len(b)):
            self.assertEqual(self.roundtrip('wire', b[:n]), b'')
        for i in range(len(b)):
            bad = bytearray(b)
            bad[i] ^= 1
            self.assertEqual(self.roundtrip('wire', bytes(bad)), b'')
        for offset, value in ((8, 1), (10, 5), (11, 1), (54, 1)):
            bad = bytearray(b)
            bad[offset] = value
            bad[-4:] = u32(zlib.crc32(bad[:-4]))
            self.assertEqual(self.roundtrip('wire', bytes(bad)), b'')
        for kind, sender, target, epoch, seq in ((1, 1, 1, 0, 0), (2, 1, 0, 0, 0),
                                                (3, 0, 2, 3, 1), (3, 1, 0, 3, 1),
                                                (3, 1, 2, 0, 1), (3, 1, 2, 3, 0)):
            self.assertFalse(self.roundtrip('wire', wire(kind, sender, target, epoch, seq, payload=BUILD)))
        for payload in (b'', b'\x00'*9, b'\2'+u32(1)+b'\2', b'\3'+u32(1), b'\4'+u32(1)+b'x'):
            self.assertFalse(self.roundtrip('message', payload))
        b = wire(3, 1, 2, 3, 1, payload=b'x'*1140)
        self.assertEqual(self.roundtrip('wire', b), b)
        self.assertFalse(self.roundtrip('wire', wire(3, 1, 2, 3, 1, payload=b'x'*1141)))

    def test_election_sticky_host_timeout_and_epoch(self):
        a, b = self.node(2), self.node(3, build=b'x'*20)
        self.assertFalse(a.submit(msg(1, 1, 40000, 60000)))
        self.net.run(3100)
        self.assertEqual(a.state(1), a.state(0))
        self.assertEqual(b.state(1), a.state(0))
        c = self.node(4, priority=1)
        self.net.run(3100)
        self.assertEqual(c.state(1), a.state(0))  # Established host sticks.
        epoch = b.state(2)
        a.alive = False
        self.net.run(13000)
        self.assertEqual(c.state(1), c.state(0))
        self.assertEqual(b.state(1), c.state(0))
        self.assertNotEqual(b.state(2), epoch)
        before = len(b.events)
        b.receive(c.ip, wire(3, c.state(0), b.state(0), epoch, 1, payload=b'\2'+u32(99)+b'\1'))
        self.assertEqual(len(b.events), before)
        self.assertTrue(any(e[0] == 0 for e in b.events))

    def remote(self):
        a = self.node(3)
        peer, ip, epoch = 0x100000000 | 0xc0a83202, 0xc0a83202, 123
        a.receive(ip, wire(2, peer, epoch=epoch, payload=BUILD))
        return a, peer, ip, epoch

    def test_reliable_reorder_duplicate_ack_retry_and_bounds(self):
        a, peer, ip, epoch = self.remote()
        def incoming(seq, ack=0, ep=epoch, target=None):
            a.receive(ip, wire(3, peer, target or a.state(0), ep, seq, ack, b'\3'+u32(7)+bytes([seq & 255])))
        incoming(2)
        self.assertFalse(a.events)
        incoming(2)
        incoming(34)  # Exactly 32 ahead is outside Rust's receive window.
        incoming(1)
        self.assertEqual([e[6] for e in a.events], [b'\1', b'\2'])
        incoming(1)
        incoming(35)  # Outside the 32-frame receive window.
        incoming(3, ep=epoch+1)
        incoming(3, target=a.state(0)+1)
        self.assertEqual(a.state(3, peer), 2)
        self.net.step()
        self.assertTrue(any(b[10] == 4 and fields(b)[8] == 2 for _, _, _, b in self.net.trace))
        for i in range(40):
            self.assertTrue(a.submit(msg(1, i+1, 41000+i, 60000)))
        self.net.step()
        sent = [b for _, _, _, b in self.net.trace if b[10] == 3]
        self.assertEqual([fields(b)[7] for b in sent], list(range(1, 9)))
        self.net.run(40)
        self.assertEqual(max(fields(b)[7] for _, _, _, b in self.net.trace if b[10] == 3), 32)
        self.net.run(120)
        self.assertGreater(sum(b[10] == 3 and fields(b)[7] == 1 for _, _, _, b in self.net.trace), 1)
        a.receive(ip, wire(4, peer, a.state(0), epoch, ack=999))
        self.assertEqual(a.state(1, peer), 40)
        a.receive(ip, wire(4, peer, a.state(0), epoch, ack=32))
        self.assertEqual(a.state(1, peer), 8)
        for i in range(1100):
            if not a.submit(msg(4, i+50)):
                break
        self.assertLess(i, 1024)
        self.net.run(11000)
        self.assertEqual(a.state(0, peer), 0)
        self.assertEqual(a.state(1, peer), 0)

    def test_same_ip_rebind_closes_nex_and_pia(self):
        a, b = self.node(2), self.node(3)
        self.net.run(3000)
        self.assertTrue(b.submit(msg(1, 1, 42000, 60000)))
        self.assertTrue(b.submit(msg(5, port=12345, sport=33335, ip=0x0a0d0001, data=bytes.fromhex('32ab9864'))))
        self.net.run(300)
        self.assertEqual(a.state(4), 1)
        self.assertEqual(a.state(5), 1)
        old = b.state(0)
        a.receive(b.ip, wire(1, old+(1 << 32), payload=BUILD))
        self.assertEqual(a.state(4), 0)
        self.assertEqual(a.state(5), 0)
        self.assertEqual(a.state(0, old), 0)

    def test_competing_hosts_converge_and_new_epoch_clears_held_data(self):
        a, b = self.node(2), self.node(3)
        self.net.filter = lambda *args: []
        self.net.run(3000)
        self.assertTrue(a.state(3) and b.state(3))
        self.net.filter = lambda src, dst, packet: [packet]
        self.net.run(600)
        self.assertEqual(b.state(1), a.state(0))
        self.assertFalse(b.state(3))
        host, old = a.state(0), b.state(2)
        b.receive(a.ip, wire(3, host, b.state(0), old, 2, payload=b'\3'+u32(7)+b'old'))
        b.receive(a.ip, wire(2, host, epoch=old+1, payload=BUILD))
        b.events.clear()
        b.receive(a.ip, wire(3, host, b.state(0), old+1, 1, payload=b'\3'+u32(7)+b'new'))
        self.assertEqual([e[6] for e in b.events], [b'new'])
        seen = b.state(4, host)
        self.net.now += 100
        b.receive(a.ip, wire(4, host, b.state(0), old, ack=0))
        self.assertEqual(b.state(4, host), seen)

    def test_reliable_byte_backpressure_and_ack_release(self):
        a, peer, ip, epoch = self.remote()
        payload = b'x'*1135
        accepted = 0
        while a.submit(msg(3, 1, data=payload)):
            accepted += 1
        self.assertEqual(accepted, (256*1024)//1140)
        self.assertLessEqual(a.state(2, peer), 256*1024)
        self.net.run(40)
        a.receive(ip, wire(4, peer, a.state(0), epoch, ack=32))
        self.assertTrue(a.submit(msg(3, 1, data=payload)))

    def scenario(self, count, factory=None, lite_host=True, lossy=False):
        a = self.node(2, priority=1 if lite_host else 4)
        b = factory(self.net, 3, 4 if lite_host else 1) if factory else self.node(3, priority=4 if lite_host else 1)
        nodes = [a, b]
        if count == 3:
            nodes.append(self.node(4, priority=6, build=b'v'*20))
        if lossy:
            dropped = set()
            def impair(src, dst, packet):
                if packet[10] == 3:
                    key = (src.ip, dst.ip, fields(packet)[7])
                    if key not in dropped:
                        dropped.add(key)
                        return []
                    return [packet, packet]
                return [packet]
            self.net.filter = impair
        self.net.run(3100)
        clients = [login(n, self.dll, clone=True) for n in nodes]
        self.assertEqual(len({c.pid for c in clients}), count)
        owner, guest = clients[:2]
        arena = session(owner.rpc(109, 38, create_param()))
        gid = arena['gid']
        code = owner.rpc(109, 55, u32(gid)).st().text()
        self.assertEqual(len(code), 5)
        listing = guest.rpc(109, 52, criteria())
        self.assertEqual(listing.num(), 1)
        public = session(listing)
        self.assertEqual(public['gid'], gid)
        self.assertEqual(public['key'], b'')
        self.assertEqual(guest.rpc(109, 56, structure(string(code.lower()) + u64(0))).num(), gid)
        by_id = guest.rpc(109, 48, u32(1) + u32(gid))
        self.assertEqual(by_id.num(), 1)
        self.assertEqual(session(by_id)['gid'], gid)
        duplicate = guest.rpc(109, 48, u32(3)+u32(gid)*2+u32(gid+99))
        self.assertEqual(duplicate.num(), 1)
        self.assertEqual(session(duplicate)['key'], b'')
        self.assertEqual(guest.rpc(109, 48, u32(1)+u32(gid+99)).num(), 0)
        self.assertIsInstance(guest.rpc(109, 48, u32(2)+u32(gid), success=False), int)
        for c in clients[1:]:
            joined = session(c.rpc(109, 39, structure(u32(gid)+u32(0)*3+b'\0'+string('')*3)))
            self.assertEqual(joined['gid'], gid)
            self.assertTrue(joined['key'])
        members = owner.rpc(50, 2, u32(gid)+b'\0')
        self.assertEqual(members.num(), count)
        self.assertEqual({members.num(8) for _ in clients}, {c.pid for c in clients})
        for node in nodes:
            for dest in (0x0a0d0001, 0x0a0dfffe):
                for kind in (101, 102, 103):
                    request = struct.pack('>I', kind) + bytes(12)
                    self.assertTrue(node.submit(msg(5, port=43210, sport=10025, ip=dest, data=request)))
                    self.net.run(600)
                    reply = next(e for e in node.events if e[0] == 6 and e[3] == 43210)
                    self.assertEqual(reply[2], dest)
                    self.assertEqual(reply[4], 10125 if kind == 102 else 10025)
                    self.assertEqual(reply[6], struct.pack('>IHHII', kind, 0, 43210, node.ip, 0))
                    node.events.remove(reply)
        # The game owns ring/spectator layout in app_buffer. Keep all members
        # while advancing progress and migrating the gameplay host after a round.
        layout = b'positions: spectate,fight,fight;round=2'
        owner.rpc(109, 11, u32(gid)+buffer(layout))
        owner.rpc(109, 34, u32(gid)+b'\1')
        guest.rpc(21, 42, u32(gid)+b'\0')
        rotated = session(owner.rpc(109, 41, u32(gid)))
        self.assertEqual((rotated['app'], rotated['progress'], rotated['host'], rotated['count']),
                         (layout, 1, guest.pid, count))
        urls = owner.rpc(21, 41, u32(gid))
        self.assertEqual(urls.num(), 1)
        self.assertIn('port=12345', urls.text())
        self.assertTrue(nodes[1].submit(msg(5, port=45678, sport=33335, ip=0x0a0d0001,
                                           data=bytes.fromhex('32ab9864'))))
        self.net.run(600)
        urls = owner.rpc(21, 41, u32(gid))
        self.assertEqual(urls.num(), 1)
        self.assertIn('port=45678', urls.text())
        # Explicit stream closure releases server slots, including local host.
        for n in nodes:
            n.submit(msg(4, 1))
            n.submit(msg(4, 2))
        self.net.run(600)
        if lite_host:
            self.assertEqual(a.state(4), 0)

    def test_two_players_lite_host(self):
        self.scenario(2)

    def test_three_players_other_host_spectator_rotation(self):
        self.scenario(3, lite_host=False)

    def test_two_players_loss_duplicate_retransmit(self):
        self.scenario(2, lossy=True)

    def reference_peer(self, net, index, priority):
        if not self.rust:
            self.skipTest('upstream checkout or Rust compiler absent')
        return ReferencePeer(net, index, priority, self.rust, self.matcher)

    def test_reference_rust_golden_vectors(self):
        if not self.rust:
            self.skipTest('upstream checkout or Rust compiler absent')
        out = C.create_string_buffer(16000)
        for text in GOLDEN.split():
            b = bytes.fromhex(text)
            self.assertEqual(chunks(out, self.rust.rt_wire(b, len(b), out)), [b])
            if b[10] == 3:
                payload = b[56:-4]
                self.assertEqual(chunks(out, self.rust.rt_message(payload, len(payload), out)), [payload])

    def test_reference_two_players_lite_host(self):
        self.scenario(2, self.reference_peer)

    def test_reference_two_players_peer_host(self):
        self.scenario(2, self.reference_peer, lite_host=False)

    def test_reference_three_players_lite_host_loss(self):
        self.scenario(3, self.reference_peer, lossy=True)

    def test_reference_three_players_peer_host(self):
        self.scenario(3, self.reference_peer, lite_host=False)


if __name__ == '__main__':
    unittest.main()
