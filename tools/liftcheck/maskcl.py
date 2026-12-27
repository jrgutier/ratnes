"""Small, optional OpenCL 1.2 binding for the untrusted mask search on Linux."""
import ctypes as ct
import sys


PTR = ct.c_void_p
U32 = ct.c_uint32
U64 = ct.c_uint64
SIZE = ct.c_size_t
STATUS = ct.c_int
REF = ct.byref
GPU = 1 << 2
READ_WRITE = 1
COPY_HOST_PTR = 1 << 5
DEVICE_NAME = 0x102B
LITTLE_ENDIAN = 0x1026
BUILD_LOG = 0x1183


def check(rc, action):
    if rc:
        raise RuntimeError("OpenCL %s failed (%d)" % (action, rc))


def api():
    if not sys.platform.startswith("linux") or sys.byteorder != "little":
        raise RuntimeError("GPU search requires little-endian Linux")
    lib = ct.CDLL("libOpenCL.so.1")

    def bind(name, result, *args):
        method = getattr(lib, "cl" + name)
        method.restype = result
        method.argtypes = args

    bind("GetPlatformIDs", STATUS, U32, PTR, PTR)
    bind("GetDeviceIDs", STATUS, PTR, U64, U32, PTR, PTR)
    bind("GetDeviceInfo", STATUS, PTR, U32, SIZE, PTR, PTR)
    bind("CreateContext", PTR, PTR, U32, PTR, PTR, PTR, PTR)
    bind("CreateCommandQueue", PTR, PTR, PTR, U64, PTR)
    bind("CreateProgramWithSource", PTR, PTR, U32, PTR, PTR, PTR)
    bind("BuildProgram", STATUS, PTR, U32, PTR, ct.c_char_p, PTR, PTR)
    bind("GetProgramBuildInfo", STATUS, PTR, PTR, U32, SIZE, PTR, PTR)
    bind("CreateKernel", PTR, PTR, ct.c_char_p, PTR)
    bind("CreateBuffer", PTR, PTR, U64, SIZE, PTR, PTR)
    bind("SetKernelArg", STATUS, PTR, U32, SIZE, PTR)
    bind("EnqueueNDRangeKernel", STATUS, PTR, PTR, U32, PTR, PTR, PTR, U32, PTR, PTR)
    bind("EnqueueReadBuffer", STATUS, PTR, PTR, U32, SIZE, SIZE, PTR, U32, PTR, PTR)
    for name in ("Context", "CommandQueue", "Program", "Kernel", "MemObject"):
        bind("Release" + name, STATUS, PTR)
    return lib


def handles(method, *args):
    count = U32()
    rc = method(*args, 0, None, REF(count))
    if rc == -1 and args:  # CL_DEVICE_NOT_FOUND on a CPU-only platform
        return ()
    check(rc, method.__name__)
    if not count.value:
        return ()
    ids = (PTR * count.value)()
    check(method(*args, count, ids, None), method.__name__)
    return ids


def device(lib, name):
    if not name.strip():
        raise ValueError("provide an OpenCL device name")
    matches = []
    for platform in handles(lib.clGetPlatformIDs):
        for dev in handles(lib.clGetDeviceIDs, platform, GPU):
            buf = ct.create_string_buffer(1024)
            check(lib.clGetDeviceInfo(dev, DEVICE_NAME, len(buf), buf, None), "device name")
            if name.casefold() in buf.value.decode("utf8", "replace").casefold():
                matches.append(dev)
    if len(matches) != 1:
        raise RuntimeError("expected one GPU matching %r, found %d" % (name, len(matches)))
    dev = matches[0]
    endian = U32()
    check(lib.clGetDeviceInfo(dev, LITTLE_ENDIAN, 4, REF(endian), None), "byte order")
    if not endian.value:
        raise RuntimeError("GPU must be little-endian")
    return PTR(dev)


def create(stack, kind, lib, method, *args):
    err = STATUS()
    result = method(*args, REF(err))
    check(err.value, method.__name__)
    if not result:
        raise RuntimeError("OpenCL did not return a %s" % kind)
    stack.callback(getattr(lib, "clRelease" + kind), result)
    return result


class Queue:
    """One command queue. Release each handle in reverse allocation order."""

    def __init__(self, stack, name, source, flags):
        lib = self.lib = api()
        dev = device(lib, name)
        ctx = self.ctx = create(stack, "Context", lib, lib.clCreateContext,
                                None, 1, REF(dev), None, None)
        self.queue = create(stack, "CommandQueue", lib, lib.clCreateCommandQueue, ctx, dev, 0)
        if b"\0" in source:
            raise ValueError("unexpected NUL in mask kernel")
        src = ct.c_char_p(source)
        program = create(stack, "Program", lib, lib.clCreateProgramWithSource,
                         ctx, 1, REF(src), None)
        rc = lib.clBuildProgram(program, 1, REF(dev), flags, None, None)
        if rc:
            size = SIZE()
            info = lib.clGetProgramBuildInfo
            check(info(program, dev, BUILD_LOG, 0, None, REF(size)), "build log size")
            log = ct.create_string_buffer(min(size.value, 65536))
            info(program, dev, BUILD_LOG, len(log), log, None)
            raise RuntimeError("OpenCL build failed (%d) %s" % (rc, log.value.decode(errors="replace")))
        self.kernels = {k: create(stack, "Kernel", lib, lib.clCreateKernel, program, k.encode())
                        for k in ("propagate", "scan", "collect", "totals")}

    def buffer(self, stack, size, data=None):
        if size < 1 or data is not None and (not isinstance(data, bytes) or len(data) != size):
            raise ValueError("bad OpenCL buffer size or contents")
        flags = READ_WRITE if data is None else READ_WRITE | COPY_HOST_PTR
        return create(stack, "MemObject", self.lib, self.lib.clCreateBuffer,
                      self.ctx, flags, size, data)

    def launch(self, name, size, group, *args):
        kernel = self.kernels[name]
        for i, arg in enumerate(args):
            value = arg if isinstance(arg, U32) else PTR(arg)
            check(self.lib.clSetKernelArg(kernel, i, ct.sizeof(value), REF(value)), name)
        local = REF(SIZE(group)) if group else None
        check(self.lib.clEnqueueNDRangeKernel(self.queue, kernel, 1, None,
                                              REF(SIZE(size)), local, 0, None, None), name)

    def read(self, buffer, size):
        data = (ct.c_ubyte * size)()
        check(self.lib.clEnqueueReadBuffer(self.queue, buffer, 1, 0, size, data, 0, None, None),
              "read scores")
        return data
