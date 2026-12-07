"""Optional array kernels for model inference."""
import numpy as np
cimport cython
from libc.math cimport M_PI, erf, exp, fabs, sqrt


@cython.boundscheck(False)
@cython.wraparound(False)
def erf_array(values):
    array = np.ascontiguousarray(values, dtype=np.float64)
    result = np.empty(array.shape, dtype=np.float64)
    cdef const double[::1] source = array.reshape(-1)
    cdef double[::1] dest = result.reshape(-1)
    cdef Py_ssize_t i, n = source.shape[0]
    with nogil:
        for i in range(n):
            dest[i] = erf(source[i])
    return result


cdef enum:
    _ERF_INTERVALS_PER_UNIT = 128
    _ERF_INTERVALS = 4 * _ERF_INTERVALS_PER_UNIT

cdef double[_ERF_INTERVALS][4] _erf_intervals


cdef void _build_erf_intervals():
    cdef double step = 1.0 / _ERF_INTERVALS_PER_UNIT
    cdef double slope_scale = (2.0 / sqrt(M_PI)) * step
    cdef double x, y, slope, next_y, next_slope, change
    cdef int i
    for i in range(_ERF_INTERVALS):
        x = i * step
        y = erf(x)
        next_y = erf(x + step)
        slope = slope_scale * exp(-x * x)
        next_slope = slope_scale * exp(-(x + step) * (x + step))
        change = next_y - y
        _erf_intervals[i][0] = y
        _erf_intervals[i][1] = slope
        _erf_intervals[i][2] = 3 * change - 2 * slope - next_slope
        _erf_intervals[i][3] = slope + next_slope - 2 * change


_build_erf_intervals()


cdef inline float _rounded_erf(float x) noexcept nogil:
    cdef double scaled = fabs(x) * _ERF_INTERVALS_PER_UNIT
    cdef double frac, value
    cdef const double* coeffs
    cdef int interval
    cdef float lower, upper
    if scaled >= _ERF_INTERVALS:
        # At 4 and beyond, erfc is less than half the float32 ulp below one.
        return -1.0 if x < 0.0 else 1.0
    interval = <int>scaled
    frac = scaled - interval
    coeffs = &_erf_intervals[interval][0]
    value = ((coeffs[3] * frac + coeffs[2]) * frac + coeffs[1]) * frac + coeffs[0]
    # The fourth derivative is below 10 in magnitude. The 2e-10 bound
    # covers the Hermite error 10 / (384 * 128 ** 4) and double rounding.
    # Use libc when the bounds round to different float32 values.
    lower = <float>(value - 2e-10)
    upper = <float>(value + 2e-10)
    if lower != upper:
        return <float>erf(x)
    return -lower if x < 0.0 else lower


@cython.boundscheck(False)
@cython.wraparound(False)
def gelu_float32(values):
    """Fuse the GELU operations with the NumPy float32 rounding order."""
    array = np.asarray(values)
    scaled = array / sqrt(2.0)
    result = np.empty(array.shape, dtype=np.float32)
    cdef const float[::1] src = array.reshape(-1)
    cdef const float[::1] arg = scaled.reshape(-1)
    cdef float[::1] dest = result.reshape(-1)
    cdef Py_ssize_t i, n = src.shape[0]
    cdef float probability, tail, product
    cdef float overflow_bound = 2.0 ** 127
    cdef bint needs_numpy = False
    with nogil:
        for i in range(n):
            # NumPy handles invalid arithmetic and potential overflow through its error policy.
            if not -overflow_bound < src[i] < overflow_bound:
                needs_numpy = True
                break
            probability = _rounded_erf(arg[i])
            tail = 1.0 + probability
            product = src[i] * tail
            dest[i] = product * 0.5
    return None if needs_numpy else result


@cython.boundscheck(False)
@cython.wraparound(False)
def bias_relu_inplace(float[:, ::1] rows not None, const float[::1] bias not None):
    """Add the per-column bias and rectify each contiguous float32 row."""
    cdef Py_ssize_t i, j, height = rows.shape[0], width = rows.shape[1]
    cdef float value, overflow_margin = 2.0 ** 103
    if bias.shape[0] != width:
        raise ValueError("bias width differs from row width")
    # At the top of float32, half an ulp is 2**103. Larger biases can
    # overflow on addition, so let NumPy apply its floating-point error policy.
    for j in range(width):
        if not -overflow_margin < bias[j] < overflow_margin:
            array = np.asarray(rows)
            array += np.asarray(bias)
            np.maximum(array, 0.0, out=array)
            return
    with nogil:
        for i in range(height):
            for j in range(width):
                value = rows[i, j] + bias[j]
                rows[i, j] = 0.0 if value <= 0.0 else value


@cython.boundscheck(False)
@cython.wraparound(False)
def residual_add_bias_inplace(
    float[:, ::1] h not None,
    const float[:, ::1] u not None,
    const float[::1] bias not None,
):
    """Fuse ``h += u; h += bias`` into a single float32 pass."""
    cdef Py_ssize_t i, j, height = h.shape[0], width = h.shape[1]
    if u.shape[0] != height or u.shape[1] != width or bias.shape[0] != width:
        raise ValueError("residual_add_bias dimensions differ")
    with nogil:
        for i in range(height):
            for j in range(width):
                h[i, j] = (h[i, j] + u[i, j]) + bias[j]


@cython.boundscheck(False)
@cython.wraparound(False)
@cython.cdivision(True)
def softmax_expected_value(
    const float[:, ::1] logits not None,
    const float[::1] bias not None,
    const double[::1] support not None,
):
    """Compute ``softmax(logits + bias) @ support`` per row without allocating a float64 matrix."""
    cdef Py_ssize_t i, j, height = logits.shape[0], width = logits.shape[1]
    if bias.shape[0] != width or support.shape[0] != width:
        raise ValueError("softmax_expected_value dimensions differ")
    out_arr = np.empty(height, dtype=np.float64)
    cdef double[::1] out = out_arr
    cdef double row_max, z, e, denom, acc
    with nogil:
        for i in range(height):
            row_max = <double>(logits[i, 0] + bias[0])
            for j in range(1, width):
                z = <double>(logits[i, j] + bias[j])
                if z > row_max:
                    row_max = z
            denom = 0.0
            acc = 0.0
            for j in range(width):
                z = <double>(logits[i, j] + bias[j])
                e = exp(z - row_max)
                denom += e
                acc += e * support[j]
            out[i] = acc / denom
    return out_arr
