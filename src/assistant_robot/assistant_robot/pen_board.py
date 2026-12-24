"""Fit boundary samples and inscribe a horizontal writing area in Base XY."""
import numpy as np
from scipy.optimize import linprog


def segment_distance(a, b, point):
    delta = b-a
    t = np.clip((point-a) @ delta / max(delta @ delta, 1e-12), 0, 1)
    return np.linalg.norm(a+t*delta-point)


class Board:
    def __init__(self, corners, cfg):
        xyz = corners[:, :3]
        self.p2 = xyz[2]
        center = xyz.mean(axis=0)
        _, s, vh = np.linalg.svd(xyz-center)
        normal = vh[-1]
        if normal[2] < 0:
            normal = -normal
        self.error = max(abs((xyz-center) @ normal))
        if s[1] < 20 or normal[2] < .95 or self.error > 1:
            raise ValueError('invalid plane or residual > 1 mm')
        self.normal = normal
        self.center = center
        self.radius = float(cfg.get('p2_path_radius_mm', 60))
        margin = float(cfg.get('margin_mm', 40))
        clearance = float(cfg.get('p2_board_clearance_mm', 120))
        if not (20 <= margin <= 100 and 60 <= self.radius <= clearance and 120 <= clearance <= 500):
            raise ValueError('invalid margins or P2 exclusion')
        # Clockwise convex polygon. Inset each edge, then restrict the
        # entire page to the right of P2, including inter-stroke travel.
        poly = xyz[[0, 1, 3, 2], :2]
        edge = np.roll(poly, -1, axis=0)-poly
        length = np.linalg.norm(edge, axis=1)
        if min(length) < 50:
            raise ValueError('short board edge')
        outward = np.column_stack((-edge[:, 1], edge[:, 0]))/length[:, None]
        bounds = (outward*poly).sum(axis=1)
        if np.any(outward @ poly.T > bounds[:, None]+1e-6):
            raise ValueError('invalid corner order')
        self.A = np.vstack((outward, [-1, 0]))
        self.b = np.r_[bounds-margin, -self.p2[0]-clearance]
        # Maximize a 300:240 page, then center it in the remaining room.
        half = np.array([150., 120.])
        ext = abs(self.A) @ half
        matrix = np.column_stack((self.A, ext))
        result = linprog([0, 0, -1], A_ub=matrix, b_ub=self.b,
                         bounds=[(None, None), (None, None), (0, 1)])
        if not result.success or result.x[2] < .35:
            raise ValueError('insufficient inset area')
        self.scale = result.x[2]
        mid = result.x[:2].copy()
        for i in (0, 1):
            coeff = self.A[:, i]
            slack = self.b-ext*self.scale-self.A @ mid
            lo = max(slack[coeff < 0]/coeff[coeff < 0])
            hi = min(slack[coeff > 0]/coeff[coeff > 0])
            mid[i] += (lo+hi)/2
        self.origin = mid + self.scale*np.array([-150., 120.])

    def point(self, xy, lift=0):
        base = self.origin + self.scale*np.array([xy[0], -xy[1]])
        if np.any(self.A @ base > self.b+1e-5):
            raise ValueError('outside page')
        z = self.center[2] - (base-self.center[:2]) @ self.normal[:2]/self.normal[2]
        return np.r_[base, z] + lift*self.normal

    def calibrate(self, contact):
        if np.any(self.A @ contact[:2] > self.b+1e-5):
            raise ValueError('contact outside inset board')
        self.center = contact[:3].copy()

    def guard(self, start, end):
        if segment_distance(start[:3], end[:3], self.p2) <= self.radius+1:
            raise ValueError('segment enters P2 exclusion')
