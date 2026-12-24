"""Read-only plan inspection. No robot driver imports."""
import math


def inspect_plan(cfg):
    pick = cfg['pen_pick']
    home = cfg['home_tcp']
    lift = cfg['lift_mm']
    for pose in [pick] + ([] if home is None else [home]):
        if len(pose) != 6 or not all(math.isfinite(v) for v in pose):
            raise ValueError('INVALID_POSE')
    if not math.isfinite(lift) or lift <= 0:
        raise ValueError('INVALID_LIFT')
    if home is not None and home[2] <= pick[2]:
        raise ValueError('HOME_NOT_ABOVE_PICK')
    return {
        'approach': [*pick[:2], home[2] if home else None, *pick[3:]],
        'pick': pick,
        'grip_mm': cfg.get('rg2_grip_mm'), 'force_n': cfg.get('rg2_force_n'),
        'lift': [*pick[:2], round(pick[2]+lift, 6), *pick[3:]],
        'missing': [key for key in ('home_tcp', 'rg2_open_mm', 'rg2_grip_mm',
                    'rg2_force_n', 'board_approach_joints_deg', 'board_contact_frame')
                    if cfg.get(key) is None],
    }
