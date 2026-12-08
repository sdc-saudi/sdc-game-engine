"""Pure-Python 3D rigid-body math and orthonormal Z-up <-> glTF Y-up conversions.

All quaternions follow glTF / Godot component ordering: ``(x, y, z, w)``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

Vec3 = tuple[float, float, float]
Quat = tuple[float, float, float, float]

QUAT_IDENTITY: Quat = (0.0, 0.0, 0.0, 1.0)
VEC3_ZERO: Vec3 = (0.0, 0.0, 0.0)


def v_add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def v_sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def v_neg(a: Vec3) -> Vec3:
    return (-a[0], -a[1], -a[2])


def v_scale(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def v_dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def v_cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def v_len(a: Vec3) -> float:
    return math.sqrt(v_dot(a, a))


def v_norm(a: Vec3) -> Vec3:
    length = v_len(a)
    if length < 1e-12:
        raise ValueError(f"Cannot normalize zero-length vector {a!r}")
    return (a[0] / length, a[1] / length, a[2] / length)


def v_dist(a: Vec3, b: Vec3) -> float:
    return v_len(v_sub(a, b))


def zup_to_yup_vec3(v: Vec3) -> Vec3:
    """Exact -90 deg rotation about +X (det = +1): (x, y, z) -> (x, z, -y)."""
    return (v[0], v[2], -v[1])


def yup_to_zup_vec3(v: Vec3) -> Vec3:
    """Exact +90 deg rotation about +X (det = +1): (x, y, z) -> (x, -z, y)."""
    return (v[0], -v[2], v[1])


def zup_to_yup_quat(q: Quat) -> Quat:
    return (q[0], q[2], -q[1], q[3])


def yup_to_zup_quat(q: Quat) -> Quat:
    return (q[0], -q[2], q[1], q[3])


def q_dot(a: Quat, b: Quat) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]


def q_norm(q: Quat) -> Quat:
    n = math.sqrt(q_dot(q, q))
    if n < 1e-12:
        return QUAT_IDENTITY
    return (q[0] / n, q[1] / n, q[2] / n, q[3] / n)


def q_conj(q: Quat) -> Quat:
    return (-q[0], -q[1], -q[2], q[3])


def q_mul(a: Quat, b: Quat) -> Quat:
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    )


def q_rotate_vec3(q: Quat, v: Vec3) -> Vec3:
    qx, qy, qz, qw = q_norm(q)
    vx, vy, vz = v
    # t = 2 * cross(q.xyz, v)
    tx = 2.0 * (qy * vz - qz * vy)
    ty = 2.0 * (qz * vx - qx * vz)
    tz = 2.0 * (qx * vy - qy * vx)
    return (
        vx + qw * tx + (qy * tz - qz * ty),
        vy + qw * ty + (qz * tx - qx * tz),
        vz + qw * tz + (qx * ty - qy * tx),
    )


def q_from_axis_angle(axis: Vec3, angle_rad: float) -> Quat:
    ax, ay, az = v_norm(axis)
    half = 0.5 * angle_rad
    s = math.sin(half)
    return (ax * s, ay * s, az * s, math.cos(half))


def q_from_unit_vecs(a: Vec3, b: Vec3) -> Quat:
    """Shortest-arc rotation quaternion mapping unit vector `a` onto unit vector `b`."""
    ua = v_norm(a)
    ub = v_norm(b)
    d = v_dot(ua, ub)
    if d > 1.0 - 1e-12:
        return QUAT_IDENTITY
    if d < -1.0 + 1e-12:
        ref: Vec3 = (0.0, 1.0, 0.0) if abs(ua[0]) > 0.9 else (1.0, 0.0, 0.0)
        return q_from_axis_angle(v_cross(ua, ref), math.pi)
    cx, cy, cz = v_cross(ua, ub)
    return q_norm((cx, cy, cz, 1.0 + d))


def q_angle_rad(q: Quat) -> float:
    qn = q_norm(q)
    w = min(1.0, abs(qn[3]))
    return 2.0 * math.acos(w)


def q_angle_deg(q: Quat) -> float:
    return math.degrees(q_angle_rad(q))


def q_off_axis_tilt_deg(q: Quat, axis: Vec3) -> float:
    """Return angular deviation (degrees) of rotating `axis` by `q`.

    For a pure rotation around `axis`, this is identically 0.0 degrees.
    """
    a = v_norm(axis)
    rotated = q_rotate_vec3(q, a)
    c = max(-1.0, min(1.0, v_dot(a, rotated)))
    return math.degrees(math.acos(c))


def q_align_hemisphere(prev: Quat | None, cur: Quat) -> Quat:
    qn = q_norm(cur)
    if prev is not None and q_dot(prev, qn) < 0.0:
        return (-qn[0], -qn[1], -qn[2], -qn[3])
    return qn


def mat4_col_major_translation(t: Vec3) -> tuple[float, ...]:
    """Column-major 4x4 pure translation matrix for glTF `inverseBindMatrices`."""
    tx, ty, tz = t
    return (
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        tx, ty, tz, 1.0,
    )


@dataclass(frozen=True)
class RigidXform:
    """Rigid SE(3) transform mapping p -> q_rotate(rot, p) + trans."""

    rot: Quat = QUAT_IDENTITY
    trans: Vec3 = VEC3_ZERO

    def compose(self, other: RigidXform) -> RigidXform:
        return RigidXform(
            rot=q_norm(q_mul(self.rot, other.rot)),
            trans=v_add(q_rotate_vec3(self.rot, other.trans), self.trans),
        )

    def inverse(self) -> RigidXform:
        rc = q_conj(q_norm(self.rot))
        return RigidXform(rot=rc, trans=v_neg(q_rotate_vec3(rc, self.trans)))

    def apply(self, point: Vec3) -> Vec3:
        return v_add(q_rotate_vec3(self.rot, point), self.trans)
