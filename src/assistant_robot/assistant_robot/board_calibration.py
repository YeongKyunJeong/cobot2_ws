"""Diagnostics only. No hardware coordinates are sent to a driver."""
import numpy as np


def residual(points):
    p = np.asarray([points[f'p{i}'][:3] for i in range(4)], dtype=float)
    if p.shape != (4, 3) or not np.isfinite(p).all():
        raise ValueError('INVALID_POINTS')
    a, b, c, d = p
    normal = np.cross(c-a, d-a)
    length = np.linalg.norm(normal)
    if length < 1e-6:
        raise ValueError('DEGENERATE_PLANE')
    return abs(float((b-a) @ normal / length))


def board_frame(points):
    """Return origin and unit right/down axes for offline geometry tests."""
    if not points.get('verified') or points.get('tcp') != 'MARKER':
        raise ValueError('UNVERIFIED_TCP')
    if residual(points) > 1.0:
        raise ValueError('NONPLANAR')
    a, b, c = [np.array(points[f'p{i}'][:3], dtype=float) for i in range(3)]
    u = b-a
    v = c-a
    if np.linalg.norm(np.cross(u, v)) < 1e-6:
        raise ValueError('DEGENERATE_PLANE')
    u /= np.linalg.norm(u)
    v -= (v @ u)*u
    return a, u, v/np.linalg.norm(v)
