// Arbitrary-precision signed integers for the native tiers (peer review
// fix 8). docs/native-spec.md section 1.1 promises "int | arbitrary-
// precision integer | Overflow is an error, never silent wrap", but the
// engine represented integers as f64 and saturated at i64 on conversion.
// This module provides the value type the engine now uses for Value::Int.
//
// Representation: sign-magnitude, little-endian u32 limbs. Zero is the
// empty magnitude. The arithmetic is intentionally simple (schoolbook
// multiply, bitwise long division) - bruh programs are small and the cost
// is O(bits * limbs), which is fine at that scale.
//
// Semantics follow the Python host tier:
//   - division truncates toward zero, remainder keeps the dividend's sign
//   - "%" is Python floor-mod (result takes the divisor's sign)
// There is no floordiv operator in the language (the lexer has no "//"),
// so only floor_mod is needed.

use std::cmp::Ordering;
use std::fmt;
use std::fmt::Write as _;

#[derive(Clone, PartialEq, Eq, Debug)]
pub struct Big {
    neg: bool,
    mag: Vec<u32>,
}

impl Big {
    /// Zero. The canonical zero has an empty magnitude.
    pub fn zero() -> Self {
        Big { neg: false, mag: Vec::new() }
    }

    pub fn is_zero(&self) -> bool {
        self.mag.is_empty()
    }

    /// Build a normalized value from parts: trailing zero limbs are
    /// stripped, and zero is always non-negative.
    fn mk(neg: bool, mut mag: Vec<u32>) -> Self {
        while mag.last() == Some(&0) {
            mag.pop();
        }
        if mag.is_empty() {
            Big { neg: false, mag: Vec::new() }
        } else {
            Big { neg, mag }
        }
    }

    pub fn from_i64(v: i64) -> Self {
        let neg = v < 0;
        // unsigned_abs so i64::MIN maps cleanly (magnitude 2^63).
        let u = (v as i128).unsigned_abs();
        let mut mag = Vec::new();
        let mut u = u;
        while u != 0 {
            mag.push((u & 0xFFFF_FFFF) as u32);
            u >>= 32;
        }
        Big::mk(neg, mag)
    }

    /// Parse an optionally-signed run of ASCII digits. Rejects empty
    /// input, sign-only input, whitespace, underscores, and anything
    /// non-ASCII-digit.
    pub fn from_str(s: &str) -> Option<Big> {
        let bytes = s.as_bytes();
        let (neg, digits) = if bytes.first() == Some(&b'-') {
            (true, &bytes[1..])
        } else if bytes.first() == Some(&b'+') {
            (false, &bytes[1..])
        } else {
            (false, bytes)
        };
        if digits.is_empty() {
            return None;
        }
        let mut mag: Vec<u32> = Vec::new();
        for &b in digits {
            if !b.is_ascii_digit() {
                return None;
            }
            let d = (b - b'0') as u64;
            // mag is little-endian; multiply-by-ten-add-digit with u64
            // carries. (mag limb * 10) + carry always fits u64 because a
            // limb is < 2^32 and the carry stays bounded during the pass.
            let mut carry = d;
            for limb in mag.iter_mut() {
                let cur = (*limb as u64) * 10 + carry;
                *limb = cur as u32;
                carry = cur >> 32;
            }
            while carry != 0 {
                mag.push(carry as u32);
                carry >>= 32;
            }
        }
        Some(Big::mk(neg, mag))
    }

    /// Exact conversion to i64, or None when out of range.
    pub fn to_i64(&self) -> Option<i64> {
        match self.mag.len() {
            0 => Some(0),
            1 => {
                let u = self.mag[0] as u64;
                if self.neg {
                    if u <= (1u64 << 31) {
                        Some(-(u as i64))
                    } else {
                        None
                    }
                } else if u <= i64::MAX as u64 {
                    Some(u as i64)
                } else {
                    None
                }
            }
            2 => {
                let lo = self.mag[0] as u64;
                let hi = self.mag[1] as u64;
                let u = (hi << 32) | lo;
                if self.neg {
                    // -2^63 (i64::MIN) is representable when hi == 2^31
                    // and lo == 0.
                    if hi == (1u64 << 31) && lo == 0 {
                        Some(i64::MIN)
                    } else if u <= 1u64 << 63 {
                        Some(-((u as i128) as i64))
                    } else {
                        None
                    }
                } else if u <= i64::MAX as u64 {
                    Some(u as i64)
                } else {
                    None
                }
            }
            _ => None,
        }
    }

    /// Nearest f64 approximation (rounding direction is whatever f64
    /// gives; used for cross-type comparisons and float interop).
    pub fn to_f64(&self) -> f64 {
        let mut acc: f64 = 0.0;
        for &limb in self.mag.iter().rev() {
            acc = acc * 4294967296.0 + limb as f64;
        }
        if self.neg {
            -acc
        } else {
            acc
        }
    }

    pub fn neg(&self) -> Self {
        if self.is_zero() {
            Big::zero()
        } else {
            Big { neg: !self.neg, mag: self.mag.clone() }
        }
    }

    fn cmp_mag(a: &[u32], b: &[u32]) -> Ordering {
        // Normalized magnitudes: compare length, then limbs MSB-first.
        if a.len() != b.len() {
            return a.len().cmp(&b.len());
        }
        for i in (0..a.len()).rev() {
            match a[i].cmp(&b[i]) {
                Ordering::Equal => continue,
                other => return other,
            }
        }
        Ordering::Equal
    }

    /// Signed compare. Zero compares equal to zero regardless of sign.
    pub fn cmp(&self, other: &Big) -> Ordering {
        match (self.is_zero(), other.is_zero()) {
            (true, true) => Ordering::Equal,
            (true, false) => Ordering::Less,
            // A non-zero self compares against zero by its sign.
            (false, true) => {
                if self.neg {
                    Ordering::Less
                } else {
                    Ordering::Greater
                }
            }
            (false, false) => {
                let m = Self::cmp_mag(&self.mag, &other.mag);
                match (self.neg, other.neg) {
                    (false, false) => m,
                    (true, true) => m.reverse(),
                    (false, true) => Ordering::Greater,
                    (true, false) => Ordering::Less,
                }
            }
        }
    }

    fn add_mag(a: &[u32], b: &[u32]) -> Vec<u32> {
        let n = a.len().max(b.len());
        let mut out = Vec::with_capacity(n + 1);
        let mut carry = 0u64;
        for i in 0..n {
            let av = if i < a.len() { a[i] as u64 } else { 0 };
            let bv = if i < b.len() { b[i] as u64 } else { 0 };
            let cur = av + bv + carry;
            out.push(cur as u32);
            carry = cur >> 32;
        }
        if carry != 0 {
            out.push(carry as u32);
        }
        out
    }

    /// a >= b required (both normalized, unsigned).
    fn sub_mag(a: &[u32], b: &[u32]) -> Vec<u32> {
        let mut out = Vec::with_capacity(a.len());
        let mut borrow = 0i64;
        for i in 0..a.len() {
            let bv = if i < b.len() { b[i] as i64 } else { 0 };
            let mut cur = a[i] as i64 - bv - borrow;
            if cur < 0 {
                cur += 1i64 << 32;
                borrow = 1;
            } else {
                borrow = 0;
            }
            out.push(cur as u32);
        }
        out
    }

    pub fn add(&self, other: &Big) -> Self {
        if self.neg == other.neg {
            let mag = Self::add_mag(&self.mag, &other.mag);
            Big::mk(self.neg, mag)
        } else {
            match Self::cmp_mag(&self.mag, &other.mag) {
                Ordering::Equal => Big::zero(),
                Ordering::Greater => Big::mk(self.neg, Self::sub_mag(&self.mag, &other.mag)),
                Ordering::Less => Big::mk(other.neg, Self::sub_mag(&other.mag, &self.mag)),
            }
        }
    }

    pub fn sub(&self, other: &Big) -> Self {
        self.add(&other.neg())
    }

    pub fn mul(&self, other: &Big) -> Self {
        if self.is_zero() || other.is_zero() {
            return Big::zero();
        }
        let n = self.mag.len() + other.mag.len();
        let mut out = vec![0u64; n];
        for i in 0..self.mag.len() {
            let av = self.mag[i] as u64;
            let mut carry = 0u64;
            for j in 0..other.mag.len() {
                let cur = out[i + j] + av * (other.mag[j] as u64) + carry;
                out[i + j] = cur & 0xFFFF_FFFF;
                carry = cur >> 32;
            }
            let mut k = i + other.mag.len();
            while carry != 0 {
                let cur = out[k] + carry;
                out[k] = cur & 0xFFFF_FFFF;
                carry = cur >> 32;
                k += 1;
            }
        }
        // (2^32 - 1)^2 + 0xFFFF_FFFF + carry < 2^64 holds throughout, so
        // the u64 accumulators cannot overflow.
        let mag: Vec<u32> = out.into_iter().map(|v| v as u32).collect();
        Big::mk(self.neg != other.neg, mag)
    }

    /// Unsigned long division: quotient and remainder of a / b, b != 0.
    /// Bitwise shift-subtract, MSB of a first.
    fn divrem_mag(a: &[u32], b: &[u32]) -> Option<(Vec<u32>, Vec<u32>)> {
        if b.iter().all(|&l| l == 0) {
            return None;
        }
        if Self::cmp_mag(a, b) == Ordering::Less {
            return Some((Vec::new(), a.to_vec()));
        }
        let mut q = vec![0u32; a.len()];
        let mut r: Vec<u32> = Vec::new();
        for i in (0..a.len()).rev() {
            for j in (0..32).rev() {
                // r = (r << 1) | bit, feeding a's bits MSB-first.
                let mut carry = (a[i] >> j) & 1;
                for limb in r.iter_mut() {
                    let top = *limb >> 31;
                    *limb = (*limb << 1) | carry;
                    carry = top;
                }
                if carry != 0 {
                    r.push(carry);
                }
                while r.len() > 1 && *r.last().unwrap() == 0 {
                    r.pop();
                }
                if Self::cmp_mag(&r, b) != Ordering::Less {
                    r = Self::sub_mag(&r, b);
                    let qi = i * 32 + j;
                    q[qi / 32] |= 1u32 << (qi % 32);
                }
            }
        }
        Some((q, r))
    }

    /// Truncating division toward zero. None when the divisor is zero.
    pub fn divrem(&self, other: &Big) -> Option<(Big, Big)> {
        if other.is_zero() {
            return None;
        }
        let (q, r) = Self::divrem_mag(&self.mag, &other.mag)?;
        let q_neg = self.neg != other.neg && !q.iter().all(|&l| l == 0);
        let r_neg = self.neg && !r.iter().all(|&l| l == 0);
        Some((Big::mk(q_neg, q), Big::mk(r_neg, r)))
    }

    /// Python floor-mod: the result takes the divisor's sign.
    pub fn floor_mod(&self, other: &Big) -> Big {
        let (_, r) = self.divrem(other).expect("floor_mod called with zero divisor");
        if !r.is_zero() && r.neg != other.neg {
            r.add(other)
        } else {
            r
        }
    }
}

impl fmt::Display for Big {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if self.is_zero() {
            return f.write_str("0");
        }
        let mut digits: Vec<u8> = Vec::new();
        let mut cur = self.mag.clone();
        let ten = vec![10u32];
        while !cur.iter().all(|&l| l == 0) {
            let (q, r) = Big::divrem_mag(&cur, &ten).expect("ten is nonzero");
            digits.push(b'0' + if r.is_empty() { 0 } else { r[0] } as u8);
            cur = q;
        }
        if self.neg {
            f.write_str("-")?;
        }
        for &d in digits.iter().rev() {
            f.write_char(d as char)?;
        }
        Ok(())
    }
}