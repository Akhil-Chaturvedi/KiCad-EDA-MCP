"""Geometry helpers — vectors, boxes, angles, distances."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class Point:
    """A 2D point in millimeters."""
    x: float
    y: float

    def distance_to(self, other: "Point") -> float:
        """Euclidean distance to another point."""
        return math.sqrt((self.x - other.x) ** 2 + (self.y - other.y) ** 2)

    def to_nm(self) -> tuple[int, int]:
        """Convert to nanometer tuple."""
        from .units import mm_to_nm
        return mm_to_nm(self.x), mm_to_nm(self.y)


@dataclass
class Box:
    """An axis-aligned bounding box in millimeters."""
    x1: float
    y1: float
    x2: float
    y2: float

    @property
    def width(self) -> float:
        return abs(self.x2 - self.x1)

    @property
    def height(self) -> float:
        return abs(self.y2 - self.y1)

    @property
    def center(self) -> Point:
        return Point((self.x1 + self.x2) / 2, (self.y1 + self.y2) / 2)

    @property
    def area_mm2(self) -> float:
        return self.width * self.height

    def contains(self, pt: Point) -> bool:
        """Check if a point is inside this box."""
        return self.x1 <= pt.x <= self.x2 and self.y1 <= pt.y <= self.y2

    def intersects(self, other: "Box") -> bool:
        """Check if two boxes intersect."""
        return not (
            self.x2 < other.x1 or self.x1 > other.x2 or
            self.y2 < other.y1 or self.y1 > other.y2
        )

    def expand(self, margin_mm: float) -> "Box":
        """Return a new box expanded by margin on all sides."""
        return Box(self.x1 - margin_mm, self.y1 - margin_mm, self.x2 + margin_mm, self.y2 + margin_mm)


def distance(p1: tuple[float, float], p2: tuple[float, float]) -> float:
    """Euclidean distance between two points (mm)."""
    return math.sqrt((p1[0] - p2[0]) ** 2 + (p1[1] - p2[1]) ** 2)


def midpoint(p1: tuple[float, float], p2: tuple[float, float]) -> tuple[float, float]:
    """Midpoint of two points."""
    return ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)


def angle_deg(p1: tuple[float, float], p2: tuple[float, float]) -> float:
    """Angle from p1 to p2 in degrees."""
    return math.degrees(math.atan2(p2[1] - p1[1], p2[0] - p1[0]))


def normalize_angle(angle: float) -> float:
    """Normalize angle to [0, 360)."""
    return angle % 360.0


def boxes_overlap(b1: tuple[float, float, float, float], b2: tuple[float, float, float, float]) -> bool:
    """Check if two bounding boxes (x1,y1,x2,y2) overlap."""
    return not (b1[2] < b2[0] or b1[0] > b2[2] or b1[3] < b2[1] or b1[1] > b2[3])


def box_gap(b1: tuple[float, float, float, float], b2: tuple[float, float, float, float]) -> float:
    """Calculate the minimum gap between two non-overlapping boxes (mm). Returns 0 if overlapping."""
    if boxes_overlap(b1, b2):
        return 0.0
    dx = max(0, max(b2[0] - b1[2], b1[0] - b2[2]))
    dy = max(0, max(b2[1] - b1[3], b1[1] - b2[3]))
    return math.sqrt(dx * dx + dy * dy)
