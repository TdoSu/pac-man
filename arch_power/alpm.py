"""Small read-only ctypes adapter. No transactions, refreshes, or package scripts."""
import ctypes as C
from ctypes.util import find_library


class ListNode(C.Structure):
    pass


ListNode._fields_ = [("data", C.c_void_p), ("prev", C.POINTER(ListNode)),
                     ("next", C.POINTER(ListNode))]


def library():
    path = find_library("alpm")
    if not path:
        raise RuntimeError("libalpm unavailable; collect/analyze on Arch Linux (no lexical version fallback)")
    lib = C.CDLL(path)
    signatures = {
        "alpm_initialize": ([C.c_char_p, C.c_char_p, C.POINTER(C.c_int)], C.c_void_p),
        "alpm_release": ([C.c_void_p], C.c_int),
        "alpm_get_localdb": ([C.c_void_p], C.c_void_p),
        "alpm_db_get_pkgcache": ([C.c_void_p], C.POINTER(ListNode)),
        "alpm_pkg_get_name": ([C.c_void_p], C.c_char_p),
        "alpm_pkg_get_version": ([C.c_void_p], C.c_char_p),
        "alpm_find_satisfier": ([C.POINTER(ListNode), C.c_char_p], C.c_void_p),
        "alpm_pkg_vercmp": ([C.c_char_p, C.c_char_p], C.c_int),
    }
    for name, (args, result) in signatures.items():
        fn = getattr(lib, name)
        fn.argtypes, fn.restype = args, result
    return lib


class NativeMatcher:
    """Single-candidate lists expose ALL satisfiers, rather than arbitrarily taking one."""
    def __init__(self, dbpath, packages):
        self.lib = library()
        error = C.c_int()
        self.handle = self.lib.alpm_initialize(b"/", str(dbpath).encode(), C.byref(error))
        if not self.handle:
            raise RuntimeError(f"libalpm initialization failed: {error.value}")
        try:
            self.pointers = {}
            node = self.lib.alpm_db_get_pkgcache(self.lib.alpm_get_localdb(self.handle))
            while node:
                pointer = node.contents.data
                name = self.lib.alpm_pkg_get_name(pointer).decode()
                version = self.lib.alpm_pkg_get_version(pointer).decode()
                self.pointers[name] = (pointer, version)
                node = node.contents.next
            if {p.name: p.version for p in packages} != {n: v for n, (_, v) in self.pointers.items()}:
                raise RuntimeError("local database changed while collecting; retry")
        except Exception:
            self.close()
            raise

    def matches(self, package, dependency):
        pointer, _ = self.pointers[package.name]
        node = ListNode(pointer, None, None)
        return bool(self.lib.alpm_find_satisfier(C.pointer(node), dependency.encode()))

    def close(self):
        if self.handle:
            self.lib.alpm_release(self.handle)
            self.handle = None


class StoredMatcher:
    """Offline snapshots: ALPM version comparison and declared versioned provides."""
    def __init__(self):
        self.lib = library()

    def matches(self, package, dependency):
        from .dependencies import parse_dependency
        name, op, version = parse_dependency(dependency)
        offers = [(package.name, package.version)]
        for item in package.provides:
            pn, po, pv = parse_dependency(item)
            offers.append((pn, pv if po == "=" else None))
        for offered_name, offered_version in offers:
            if name != offered_name:
                continue
            if not op:
                return True
            if offered_version is None:
                continue
            cmp = self.lib.alpm_pkg_vercmp(offered_version.encode(), version.encode())
            if {"=": cmp == 0, ">=": cmp >= 0, "<=": cmp <= 0,
                ">": cmp > 0, "<": cmp < 0}[op]:
                return True
        return False
