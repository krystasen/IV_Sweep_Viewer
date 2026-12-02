"""ctypes bridge: contiguous float64 buffers, checked lengths, versioned C ABI."""
from pathlib import Path
import ctypes as ct
import numpy as np

PATH = Path(__file__).resolve().parent / 'native' / 'iv_math.dll'
DLL = ct.CDLL(str(PATH)) if PATH.exists() else None
BACKEND = 'Rust' if DLL else 'Python'
PTR = ct.POINTER(ct.c_double)
if DLL:
    DLL.iv_abi_version.restype = ct.c_uint32
    if DLL.iv_abi_version() != 1:
        raise RuntimeError('Rust DLL ABI 不匹配，请重新构建。')
    for name in ('iv_fit', 'iv_legacy'):
        fn = getattr(DLL, name)
        fn.argtypes = [PTR, PTR, ct.c_size_t, PTR]
        fn.restype = ct.c_int


def call(name, x, y, size):
    x, y = np.ascontiguousarray(x, dtype=np.float64), np.ascontiguousarray(y, dtype=np.float64)
    if x.ndim != 1 or y.ndim != 1 or len(x) != len(y):
        raise ValueError('Rust 输入必须是一维等长数组。')
    if DLL is None:
        raise RuntimeError('Rust DLL 未安装。')
    out = np.full(size, np.nan)
    code = getattr(DLL, name)(x.ctypes.data_as(PTR), y.ctypes.data_as(PTR), len(x), out.ctypes.data_as(PTR))
    if code < 0:
        raise ValueError('Rust 检测到无效或非有限输入。')
    return code, out


def decode_fit(values, points):
    if not np.isfinite(values[0]):
        return None
    return dict(slope=float(values[0]), intercept=float(values[1]), points=points,
                r2=float(values[2]) if np.isfinite(values[2]) else None,
                log10_slope=float(values[3]) if np.isfinite(values[3]) else None)


def fit(x, y):
    code, out = call('iv_fit', x, y, 4)
    return decode_fit(out, len(x)) if code else None


def legacy(x, y):
    code, out = call('iv_legacy', x, y, 12)
    result = dict(fits={'up': None, 'down': None}, pz_up=None, pz_down=None,
                  difference=None, algorithm_good=None, supported=bool(code))
    if not code:
        return result
    for i, (direction, start, stop) in enumerate([('up', 10000, 40000), ('down', 50000, 80000)]):
        item = decode_fit(out[i*4:i*4+4], stop-start)
        if item:
            item.update(start=start, stop_exclusive=stop)
        result['fits'][direction] = item
        if np.isfinite(out[8+i]):
            result['pz_'+direction] = int(out[8+i])
    if np.isfinite(out[10]):
        result.update(difference=int(out[10]), algorithm_good=bool(out[11]))
    return result
