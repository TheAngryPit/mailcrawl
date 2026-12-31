import ctypes as C
lib = C.CDLL('/usr/lib/libSystem.B.dylib')
MIB = 1024**2


def normal():
    level = C.c_int()
    size = C.c_size_t(C.sizeof(level))
    return lib.sysctlbyname(b'kern.memorystatus_vm_pressure_level', C.byref(level),
                            C.byref(size), None, 0) == 0 and level.value == 1


def footprint(pid):
    usage = (C.c_uint64 * 32)()
    return usage[9] if lib.proc_pid_rusage(pid, 2, C.byref(usage)) == 0 else 0
