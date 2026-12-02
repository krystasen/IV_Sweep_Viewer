// No external crates. C ABI takes borrowed f64 arrays; never retains caller pointers.
use std::slice;

fn fit(x: &[f64], y: &[f64]) -> Option<[f64; 4]> {
    if x.len() < 3 { return None; }
    if x.iter().all(|v| *v == x[0]) { return None; }
    if y.iter().all(|v| *v == y[0]) { return Some([0.0, y[0], f64::NAN, f64::NAN]); }
    let n = x.len() as f64;
    let mx = x.iter().sum::<f64>() / n;
    let my = y.iter().sum::<f64>() / n;
    let (mut xx, mut xy, mut yy) = (0.0, 0.0, 0.0);
    for (&a, &b) in x.iter().zip(y) {
        let (dx, dy) = (a - mx, b - my);
        xx += dx * dx; xy += dx * dy; yy += dy * dy;
    }
    if xx == 0.0 { return None; }
    let slope = xy / xx;
    let intercept = my - slope * mx;
    let residual = x.iter().zip(y).map(|(&a, &b)| (b - (slope * a + intercept)).powi(2)).sum::<f64>();
    Some([slope, intercept, if yy > 0.0 { 1.0 - residual / yy } else { f64::NAN },
          if slope > 0.0 { slope.log10() } else { f64::NAN }])
}

#[no_mangle]
pub extern "C" fn iv_abi_version() -> u32 { 1 }

// Returns 1 valid fit, 0 degenerate, -1 invalid input. out has four f64 elements.
#[no_mangle]
pub unsafe extern "C" fn iv_fit(x: *const f64, y: *const f64, n: usize, out: *mut f64) -> i32 {
    if x.is_null() || y.is_null() || out.is_null() || n > isize::MAX as usize / 8 { return -1; }
    let (x, y) = (slice::from_raw_parts(x, n), slice::from_raw_parts(y, n));
    if x.iter().chain(y).any(|v| !v.is_finite()) { return -1; }
    if let Some(values) = fit(x, y) {
        slice::from_raw_parts_mut(out, 4).copy_from_slice(&values); 1
    } else { 0 }
}

// out: two fits (4 each), pz_up/down, difference, good. NaN means undefined.
#[no_mangle]
pub unsafe extern "C" fn iv_legacy(x: *const f64, y: *const f64, n: usize, out: *mut f64) -> i32 {
    if x.is_null() || y.is_null() || out.is_null() { return -1; }
    if n != 80000 { return 0; }
    let (x, y) = (slice::from_raw_parts(x, n), slice::from_raw_parts(y, n));
    if x.iter().chain(y).any(|v| !v.is_finite()) { return -1; }
    if x[..40001].windows(2).any(|w| w[1] < w[0]) || x[40000..].windows(2).any(|w| w[1] > w[0])
        || x[40000] <= x[0] || x[n-1] >= x[40000] { return 0; }
    let output = slice::from_raw_parts_mut(out, 12);
    output.fill(f64::NAN);
    for (i, (start, stop)) in [(10000, 40000), (50000, 80000)].iter().enumerate() {
        if let Some(values) = fit(&x[*start..*stop], &y[*start..*stop]) {
            output[i*4..i*4+4].copy_from_slice(&values);
            if values[3].is_finite() { output[8+i] = ((values[3] + 2.0) / 0.05).floor(); }
        }
    }
    if output[8].is_finite() && output[9].is_finite() {
        output[10] = (output[8] - output[9]).abs();
        output[11] = if output[10] <= 2.0 { 1.0 } else { 0.0 };
    }
    1
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn known_line_and_invalid_input() {
        let r = fit(&[-1.0, 0.0, 1.0], &[-1.9, 0.1, 2.1]).unwrap();
        assert!((r[0]-2.0).abs()<1e-12 && (r[1]-0.1).abs()<1e-12);
        assert!(fit(&[1.0; 3], &[1.0; 3]).is_none());
        assert!(fit(&[0.0, 1.0, 2.0], &[1.0; 3]).unwrap()[2].is_nan());
        assert_eq!(unsafe { iv_fit(std::ptr::null(), std::ptr::null(), 0, std::ptr::null_mut()) }, -1);
    }
    #[test]
    fn windows_and_threshold() {
        let x: Vec<f64> = (0..80000).map(|i| if i <= 40000 { i as f64 / 100000.0 - 0.2 } else { 0.2 - (i-40000) as f64/100000.0 }).collect();
        let y: Vec<f64> = x.iter().map(|v| v*2.0+0.1).collect();
        let mut out = [0.0; 12];
        assert_eq!(unsafe { iv_legacy(x.as_ptr(), y.as_ptr(), x.len(), out.as_mut_ptr()) }, 1);
        assert!((out[0]-2.0).abs()<1e-10 && (out[4]-2.0).abs()<1e-10);
        assert_eq!(out[10], 0.0); assert_eq!(out[11], 1.0);
        assert_eq!(unsafe { iv_legacy(x.as_ptr(), y.as_ptr(), 5, out.as_mut_ptr()) }, 0);
    }
}
