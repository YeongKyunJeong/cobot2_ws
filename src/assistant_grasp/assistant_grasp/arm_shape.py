"""M0609와 RG2의 모델 파일에서, 부딪힘 계산에 쓸 모양을 만든다. 로봇에는 접근하지 않는다.

- 계획용: 부품마다 겉면을 모두 덮는 공들. 많은 자세를 한 번에 검사하기 쉽다. config/arm_balls.yaml에 저장한다.
- 시뮬용: 부품을 감싸는 볼록 껍질(STL).
다시 만들려면 `python -m assistant_grasp.arm_shape`를 실행한다. 길이는 mm다.
"""
import struct
import xml.etree.ElementTree as ElementTree
from functools import cache
from pathlib import Path

import numpy as np
import yaml
from scipy.spatial import ConvexHull

import assistant_hmi

MESHES = Path(assistant_hmi.__file__).parents[1] / 'meshes'
FILE = Path(__file__).parents[1] / 'config' / 'arm_balls.yaml'
PARTS = (('1_0',), ('2_0', '2_1', '2_2'), ('3_0',), ('4_0', '4_1'), ('5_0',), ('6_0',))     # 관절마다 붙은 부품
OVER, MISS = 10.0, 3.0          # 공이 부품 밖으로 나와도 되는 거리와, 공이 덮지 못해도 되는 거리


def read_dae(path):
    """dae 파일의 꼭짓점들을 부품 기준 mm로 읽는다."""
    root = ElementTree.parse(path).getroot()
    tag = root.tag.split('}')[0] + '}'
    shapes = {shape.get('id'): np.concatenate([np.array(array.text.split(), float).reshape(-1, 3)
                                               for array in shape.iter(tag + 'float_array') if 'position' in array.get('id', '').lower()])
              for shape in root.iter(tag + 'geometry')}
    found = []

    def walk(node, pose):
        """마디를 따라가며 자세를 곱해 꼭짓점을 모은다."""
        for matrix in node.findall(tag + 'matrix'):
            pose = pose @ np.array(matrix.text.split(), float).reshape(4, 4)
        for one in node.findall(tag + 'instance_geometry'):
            found.append(shapes[one.get('url')[1:]] @ pose[:3, :3].T + pose[:3, 3])
        for child in node.findall(tag + 'node'):
            walk(child, pose)
    for scene in root.iter(tag + 'visual_scene'):
        for node in scene.findall(tag + 'node'):
            walk(node, np.eye(4))
    return np.concatenate(found)


def read_stl(path):
    """이진 STL의 꼭짓점들을 mm로 읽는다(파일은 m)."""
    data = path.read_bytes()
    kind = np.dtype([('n', '<3f4'), ('v', '<9f4'), ('a', '<u2')])
    return np.frombuffer(data[84:], kind, struct.unpack('<I', data[80:84])[0])['v'].reshape(-1, 3).astype(float) * 1000


@cache
def points(name):
    """부품 이름('2_1'이나 'base_link')의 꼭짓점들을 반환한다."""
    return read_dae(MESHES / f'm0609/MF0609_{name}.dae') if name[0].isdigit() else read_stl(MESHES / f'rg2/{name}.stl')


def cover(cloud, step=9.0):
    """점들의 볼록 껍질을 덮는 공 [x, y, z, 반지름]들을 욕심쟁이로 고른다. 껍질 겉면의 모든 점이 덮일 때까지 한다."""
    hull = ConvexHull(cloud)
    corner = hull.points[hull.simplices]                              # 겉면을 고르게 덮는 점들
    part = np.random.default_rng(0).dirichlet([1, 1, 1], 4000)
    area = np.linalg.norm(np.cross(corner[:, 1] - corner[:, 0], corner[:, 2] - corner[:, 0]), axis=1)
    pick = np.random.default_rng(1).choice(len(corner), 4000, p=area / area.sum())
    skin = np.concatenate([np.einsum('nk,nkj->nj', part, corner[pick]), hull.points[hull.vertices]])
    lines = [np.arange(low + 4, high, step) for low, high in zip(cloud.min(0), cloud.max(0))]
    grid = np.stack(np.meshgrid(*lines, indexing='ij'), -1).reshape(-1, 3)
    inside = -(grid @ hull.equations[:, :3].T + hull.equations[:, 3]).max(1)
    grid, size = grid[inside > 5], inside[inside > 5] + OVER
    near = np.linalg.norm(grid[:, None] - skin[None], axis=2) <= size[:, None] + MISS
    left, chosen = np.ones(len(skin), bool), []
    while left.any() and (near & left).any():
        best = int((near & left).sum(1).argmax())
        chosen.append([*grid[best], size[best]])
        left &= ~near[best]
    return np.array(chosen)


def hull_file(name, folder):
    """부품의 볼록 껍질을 STL(m)로 저장하고 경로를 반환한다. 이미 있으면 그대로 쓴다."""
    path = Path(folder) / f'{name}.stl'
    if path.exists():
        return path
    cloud = points(name) / 1000
    cloud = np.unique(cloud.round(3), axis=0)                         # 1mm로 뭉쳐 면의 수를 줄인다.
    hull = ConvexHull(cloud)
    rows = np.zeros(len(hull.simplices), np.dtype([('n', '<3f4'), ('v', '<9f4'), ('a', '<u2')]))
    for row, face, plane in zip(rows, hull.simplices, hull.equations):
        corner = cloud[face]
        if np.cross(corner[1] - corner[0], corner[2] - corner[0]) @ plane[:3] < 0:
            corner = corner[::-1]                                     # 면이 바깥을 보게 한다.
        row['n'], row['v'] = plane[:3], corner.ravel()
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_suffix(f'.{np.random.default_rng().integers(1 << 30)}')
    fresh.write_bytes(bytes(80) + struct.pack('<I', len(rows)) + rows.tobytes())
    fresh.replace(path)                                               # 여러 시험이 동시에 만들어도 반쯤 쓴 파일을 읽지 않는다.
    return path


@cache
def balls():
    """[(관절 번호, 공 (N, 4))]를 읽는다. 관절 번호 0은 1번 관절이다."""
    saved = yaml.safe_load(FILE.read_text(encoding='utf-8'))
    return [(number, np.concatenate([np.array(saved[name], float) for name in names])) for number, names in enumerate(PARTS)]


def main():
    """부품마다 덮는 공을 계산해 저장한다."""
    result = {}
    for name in ('0_0', *(name for names in PARTS for name in names)):
        result[name] = cover(points(name)).round(1).tolist()
        print(name, len(result[name]), '개')
    lines = [f"'{name}': [{', '.join(str(one) for one in rows)}]" for name, rows in result.items()]
    FILE.write_text('# M0609 부품을 덮는 공 [x, y, z, 반지름] mm. arm_shape.py가 모델 파일에서 만들었다. 손으로 고치지 않는다.\n'
                    + '\n'.join(lines) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
