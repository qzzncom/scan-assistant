//! Coordinates throughout are fractions of the displayed (rotated) frame.
//! Pointer translations and the 18-point minimum are in preview coordinates.
use serde::{Deserialize, Serialize};

#[repr(C)]
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Rect {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}
impl Default for Rect {
    fn default() -> Self {
        Self {
            x: 0.15,
            y: 0.1,
            w: 0.7,
            h: 0.8,
        }
    }
}
impl Rect {
    pub fn valid(self) -> bool {
        self.x >= 0.
            && self.y >= 0.
            && self.w > 0.
            && self.h > 0.
            && self.x + self.w <= 1.000001
            && self.y + self.h <= 1.000001
    }
    pub fn rotate(self) -> Self {
        Self {
            x: (1. - self.y - self.h).max(0.),
            y: self.x,
            w: self.h,
            h: self.w,
        }
    }
    pub fn fit(self, [sw, sh]: [f64; 2], aspect: f64) -> Self {
        if !self.valid() || sw <= 0. || sh <= 0. || aspect <= 0. {
            return self;
        }
        let w = self.w.min(self.h * sh * aspect / sw);
        let h = w * sw / aspect / sh;
        Self {
            x: self.x + (self.w - w) / 2.,
            y: self.y + (self.h - h) / 2.,
            w,
            h,
        }
    }
    /// Corner 0 moves the box, 1..4 are TL, TR, BL, BR.
    pub fn drag(self, [sw, sh]: [f64; 2], [dx, dy]: [f64; 2], corner: u8, aspect: f64) -> Self {
        if sw <= 0. || sh <= 0. || !self.valid() {
            return self;
        }
        if corner == 0 {
            return Self {
                x: (self.x + dx / sw).clamp(0., (1. - self.w).max(0.)),
                y: (self.y + dy / sh).clamp(0., (1. - self.h).max(0.)),
                ..self
            };
        }
        let (left, top) = (corner == 1 || corner == 3, corner <= 2);
        let (ax, ay) = (
            if left { self.x + self.w } else { self.x },
            if top { self.y + self.h } else { self.y },
        );
        let (mx, my) = (
            if left { ax } else { 1. - ax },
            if top { ay } else { 1. - ay },
        );
        let (dx, dy) = (if left { -dx } else { dx }, if top { -dy } else { dy });
        let (w, h) = if aspect > 0. {
            let slope = 1. / aspect;
            let delta = (dx + dy * slope) / (1. + slope * slope);
            let min = (self.w * sw).min(18f64.max(18. * aspect));
            let max = (mx * sw).min(my * sh * aspect);
            let width = (self.w * sw + delta).max(min).min(max);
            (width / sw, width / aspect / sh)
        } else {
            (
                (self.w + dx / sw).max(self.w.min(18. / sw)).min(mx),
                (self.h + dy / sh).max(self.h.min(18. / sh)).min(my),
            )
        };
        Self {
            x: if left { (ax - w).max(0.) } else { ax },
            y: if top { (ay - h).max(0.) } else { ay },
            w,
            h,
        }
    }
    pub fn as_array(self) -> [f64; 4] {
        [self.x, self.y, self.w, self.h]
    }
}

#[cfg(all(target_os = "macos", feature = "apple-host"))]
#[unsafe(no_mangle)]
pub extern "C" fn scanner_box(
    r: Rect,
    sw: f64,
    sh: f64,
    dx: f64,
    dy: f64,
    corner: i32,
    aspect: f64,
) -> Rect {
    match corner {
        -2 => r.rotate(),
        -1 => r.fit([sw, sh], aspect),
        _ => r.drag([sw, sh], [dx, dy], corner as u8, aspect),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bounded_locked_corners() {
        for size in [[1920., 1080.], [540., 960.]] {
            for aspect in [210. / 297., 297. / 210.] {
                let r = Rect::default().fit(size, aspect);
                for corner in 0..5 {
                    for d in [
                        [-4000., 1000.],
                        [4000., 4000.],
                        [14., -4.],
                        [-4000., -4000.],
                    ] {
                        let next = r.drag(size, d, corner, aspect);
                        assert!(next.valid());
                        assert!((next.w * size[0] / next.h / size[1] - aspect).abs() < 1e-8);
                    }
                }
            }
        }
    }
    #[test]
    fn round_trip() {
        let r = Rect::default();
        let out = (0..4).fold(r, |x, _| x.rotate());
        for (a, b) in r.as_array().into_iter().zip(out.as_array()) {
            assert!((a - b).abs() < 1e-10)
        }
    }
}
