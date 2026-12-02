"""The optional native loop must preserve stdlib erf and full probabilities."""
import math
import subprocess
import sys

import numpy as np
import pytest

from shengji.ai import cwv_numpy, unified_numpy
from tests.test_cwv_numpy import _weights


def test_fresh_runtime_keeps_pure_fallback_when_extension_is_absent():
    code = """
import sys, math, numpy as np
sys.modules['shengji.ai._cwv_math'] = None
from shengji.ai import cwv_numpy, unified_numpy
assert cwv_numpy._native_erf is None
assert 'torch' not in sys.modules
x = np.array([-3., -0., 0., 2.])
want = (x * (1 + np.vectorize(math.erf, otypes=[np.float64])(x / math.sqrt(2))) * .5).astype(np.float64)
assert cwv_numpy._gelu_exact(x).tobytes() == want.tobytes()
"""
    subprocess.run([sys.executable, '-c', code], check=True, timeout=30)


def test_native_erf_matches_stdlib_bits_and_keeps_input():
    native = pytest.importorskip('shengji.ai._cwv_math')
    values = np.concatenate((np.random.default_rng(12).normal(0, 5, 100000),
                             [0., -0., 1e-300, -1e-300, np.inf, -np.inf]))
    for x in (values, values[::-2], values.astype(np.float32)):
        before = x.tobytes()
        expected = np.vectorize(math.erf, otypes=[np.float64])(x)
        actual = native.erf_array(x)
        assert actual.dtype == np.float64
        assert actual.shape == x.shape
        assert actual.tobytes() == expected.tobytes()
        assert x.tobytes() == before
    assert native.erf_array(np.empty((0, 4))).shape == (0, 4)


def test_first_lead_gelu_keeps_libc_rounding_at_intervals_and_midpoints():
    kernel = unified_numpy._gelu_float32
    if kernel is None:
        pytest.skip("native GELU unavailable")

    y = np.linspace(1.0 / 1024, 1.0, 2048, endpoint=False, dtype=np.float32)
    midpoints = (y.astype(np.float64) + np.nextafter(y, np.float32(np.inf))) / 2
    lo, hi = np.zeros(len(y)), np.full(len(y), 4.0)
    erf = np.vectorize(math.erf, otypes=[np.float64])
    for _ in range(48):
        x = (lo + hi) / 2
        below = erf(x) < midpoints
        lo = np.where(below, x, lo)
        hi = np.where(below, hi, x)

    scaled = np.concatenate((np.arange(513) / 128, (lo + hi) / 2))
    centers = (scaled * math.sqrt(2.0)).astype(np.float32)
    near_zero = np.array([0.0, np.finfo(np.float32).smallest_subnormal,
                          np.finfo(np.float32).smallest_normal], dtype=np.float32)
    values = np.concatenate((centers, np.nextafter(centers, np.float32(-np.inf)),
                             np.nextafter(centers, np.float32(np.inf)), near_zero,
                             np.random.default_rng(23).uniform(0.0, 8.0, 100_000).astype(np.float32)))
    signed = np.stack((values, -values))
    want = unified_numpy._gelu(signed)
    got = kernel(signed)
    np.testing.assert_array_equal(got, want, strict=True)
    assert got.tobytes() == want.tobytes()


def test_fused_scaling_matches_array_division_across_exponents_and_axes():
    kernel = unified_numpy._gelu_float32
    if kernel is None:
        pytest.skip("native GELU unavailable")

    # Sweep every supported exponent with shared edge and randomly chosen
    # significands. This includes both signs, signed zero and subnormals.
    mantissas = np.concatenate((
        np.array([0, 1, 2, (1 << 23) - 2, (1 << 23) - 1], dtype=np.uint32),
        np.random.default_rng(52).integers(0, 1 << 23, size=123, dtype=np.uint32),
    ))
    exponents = np.arange(254, dtype=np.uint32)
    magnitude = (exponents[:, None] << 23) | mantissas
    values = np.stack((magnitude, magnitude | (1 << 31))).view(np.float32)
    for array in (values, values.reshape(-1), np.empty((2, 0, 3), dtype=np.float32)):
        before = array.tobytes()
        expected = unified_numpy._gelu(array)
        actual = kernel(array)
        assert actual.shape == array.shape and actual.dtype == np.float32
        assert actual.tobytes() == expected.tobytes()
        assert array.tobytes() == before


def test_first_lead_gelu_keeps_numpy_error_policy_and_fallback(monkeypatch):
    x = np.array([0.0, -0.0, 1.5, -1.5], dtype=np.float32)
    for values in (x, x.astype(np.float64), x[::-1], np.array(-0.0, dtype=np.float32)):
        want = unified_numpy._gelu(values)
        assert unified_numpy._first_lead_gelu(values).tobytes() == want.tobytes()
    exceptional = np.array([np.nan, np.inf, -np.inf, np.finfo(np.float32).max], dtype=np.float32)
    with np.errstate(invalid="ignore", over="ignore"):
        np.testing.assert_array_equal(unified_numpy._first_lead_gelu(exceptional),
                                      unified_numpy._gelu(exceptional), strict=True)
    with np.errstate(over="raise"):
        with pytest.raises(FloatingPointError):
            unified_numpy._first_lead_gelu(exceptional[-1:])
    with np.errstate(invalid="raise"):
        with pytest.raises(FloatingPointError):
            unified_numpy._first_lead_gelu(exceptional[2:3])
    monkeypatch.setattr(unified_numpy, "_gelu_float32", None)
    assert unified_numpy._first_lead_gelu(x).tobytes() == unified_numpy._gelu(x).tobytes()


@pytest.mark.parametrize('version,width', [(1, 532), (2, 561)])
def test_full_probabilities_exact_with_native_or_fallback(monkeypatch, version, width):
    native = pytest.importorskip('shengji.ai._cwv_math')
    cfg = cwv_numpy.CWVNumpyConfig('mlp', 32, 64, width, version)
    model = cwv_numpy.CWVNumpyMLP(cfg, _weights(cfg))
    rng = np.random.default_rng(17)
    public = rng.normal(size=(128, width)).astype('f4')
    world = rng.normal(size=(128, 5, 54)).astype('f4')
    perspective = np.tile(np.array([[1., 0.]], dtype='f4'), (128, 1))
    monkeypatch.setattr(cwv_numpy, '_native_erf', None)
    expected = model.probabilities(public, world, perspective)
    calls = []

    def counted(x):
        calls.append(x.shape)
        return native.erf_array(x)

    monkeypatch.setattr(cwv_numpy, '_native_erf', counted)
    actual = model.probabilities(public, world, perspective)
    assert calls == [(128, 64), (128, 32)]
    assert actual.tobytes() == expected.tobytes()
