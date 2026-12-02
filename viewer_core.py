"""First viewer only: one TDMS, directional OLS, persistent manual Good marks."""
from pathlib import Path
from datetime import datetime
import hashlib
import io
import json
import os
import shutil
import sqlite3
import uuid
import numpy as np
from nptdms import TdmsFile
import rust_backend

CENTER_HALF_V = 0.1
CENTER_BINS = 20


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def list_files(folder):
    # Match the original GUI: 10, 100, 1000, 1001, 1002, 1003 ...
    return sorted((p for p in Path(folder).resolve().iterdir() if p.is_file() and p.suffix.lower() == '.tdms'),
                  key=lambda p: (p.name.casefold(), p.name))


def fit_direction_python(x, y):
    """OLS with intercept, full branch, adapted from the tested prototype fit_trace."""
    if len(x) < 3 or np.ptp(x) == 0:
        return None
    if np.ptp(y) == 0:
        return dict(slope=0.0, intercept=float(y[0]), points=len(x), r2=None, log10_slope=None)
    xc, yc = x - x.mean(), y - y.mean()
    slope = float(np.dot(xc, yc) / np.dot(xc, xc))
    intercept = float(y.mean() - slope * x.mean())
    residual = y - (slope * x + intercept)
    ss = float(np.dot(yc, yc))
    return {'slope': slope, 'intercept': intercept, 'points': len(x),
            'r2': 1 - float(np.dot(residual, residual)) / ss if ss else None,
            'log10_slope': float(np.log10(slope)) if slope > 0 else None}


def legacy_parameters_python(x, y):
    """Recovered sample-index windows; strict 80k triangle guard avoids silent misuse.

    VI DFDS constants: 10000/30000 and 50000/70000 (index/length).
    The second requested slice truncates at the 80000-sample array end.
    PZ code sets x87 rounding downward (0x077f), i.e. floor, not round.
    """
    result = {'fits': {'up': None, 'down': None}, 'pz_up': None, 'pz_down': None,
              'difference': None, 'algorithm_good': None, 'supported': False}
    if len(x) != 80000 or len(y) != 80000 or not (np.all(np.diff(x[:40001]) >= 0) and
            np.all(np.diff(x[40000:]) <= 0) and x[40000] > x[0] and x[-1] < x[40000]):
        return result
    result['supported'] = True
    for direction, start, length in [('up', 10000, 30000), ('down', 50000, 70000)]:
        stop = min(len(x), start + length)
        fit = fit_direction_python(x[start:stop], y[start:stop])
        if fit:
            fit.update({'start': start, 'stop_exclusive': stop})
            if fit['log10_slope'] is not None:
                result['pz_' + direction] = int(np.floor((fit['log10_slope'] + 2) / .05))
        result['fits'][direction] = fit
    if result['pz_up'] is not None and result['pz_down'] is not None:
        result['difference'] = abs(result['pz_up'] - result['pz_down'])
        result['algorithm_good'] = result['difference'] <= 2
    return result


def fit_direction(x, y):
    return rust_backend.fit(x, y) if rust_backend.DLL else fit_direction_python(x, y)


def center_window(x, y):
    mask = np.abs(x) <= CENTER_HALF_V + 1e-12
    xx, yy = x[mask], y[mask]
    if len(xx) < 100 or xx.min(initial=np.inf) > -CENTER_HALF_V + 1e-9 or xx.max(initial=-np.inf) < CENTER_HALF_V - 1e-9:
        return None
    return xx, yy


def center_branch(curve, direction):
    segments = [(a, b) for a, b, d in curve['branches'] if d == direction]
    if len(segments) != 1:
        return None
    a, b = segments[0]
    return center_window(curve['x'][a:b], curve['y'][a:b])


def center_bin_means(x, y):
    if x[0] > x[-1]:
        x, y = x[::-1], y[::-1]
    bins = np.clip(((x + CENTER_HALF_V) / (2 * CENTER_HALF_V) * CENTER_BINS).astype(int), 0, CENTER_BINS - 1)
    counts = np.bincount(bins, minlength=CENTER_BINS)
    if np.any(counts < 5):
        return None
    return np.bincount(bins, weights=y, minlength=CENTER_BINS) / counts


def legacy_parameters(x, y):
    return rust_backend.legacy(x, y) if rust_backend.DLL else legacy_parameters_python(x, y)


def prefilter_record(curve):
    legacy = curve['legacy']
    logs = [(curve['center_fits'][d] or {}).get('log10_slope') for d in ('up', 'down')]
    gap = float(abs(logs[0]-logs[1])) if all(v is not None and np.isfinite(v) for v in logs) else None
    pz = [int(np.floor((v + 2) / .05)) if v is not None and np.isfinite(v) else None for v in logs]
    record = dict(difference=abs(pz[0]-pz[1]) if all(v is not None for v in pz) else None,
                  legacy_difference=legacy['difference'], log10_gap=gap,
                  log10_up=logs[0], log10_down=logs[1], sha256=curve['sha256'],
                  bias_window_V=[-CENTER_HALF_V, CENTER_HALF_V])
    record['center_pz_up'], record['center_pz_down'] = pz
    record['overlap_percent'] = center_overlap(curve)
    record['straightness'] = straightness(curve)
    record['category'] = classify_record(record)
    return record


def straightness(curve):
    """Central-window OLS R2 and max absolute mean residual in 20 equal-Bias bins.

    Residual deviation is normalized by the fitted current span, not noisy extrema.
    ponytail: fixed 20 bins is a screening heuristic, not a statistical curvature test.
    """
    result = {}
    for direction in ('up', 'down'):
        segment = center_branch(curve, direction)
        fit = curve['center_fits'][direction]
        result[direction] = None
        if segment is None or not fit or fit['r2'] is None: continue
        x, y = segment
        span = abs(fit['slope'])*np.ptp(x)
        if len(x)<100 or not np.isfinite(span) or span<=0: continue
        bins = np.clip(((x+CENTER_HALF_V)/(2*CENTER_HALF_V)*CENTER_BINS).astype(int),0,CENTER_BINS-1)
        counts = np.bincount(bins,minlength=CENTER_BINS)
        if np.any(counts<5): continue
        residual = y-(fit['slope']*x+fit['intercept'])
        deviation = float(np.max(np.abs(np.bincount(bins,weights=residual,minlength=CENTER_BINS)/counts))/span*100)
        result[direction] = dict(r2=fit['r2'], bend_percent=deviation)
    return result


def center_overlap(curve):
    segments = [center_branch(curve, d) for d in ('up', 'down')]
    fits = [curve['center_fits'][d] for d in ('up', 'down')]
    if any(segment is None for segment in segments) or any(fit is None for fit in fits):
        return None
    means = [center_bin_means(*segment) for segment in segments]
    span = CENTER_HALF_V * sum(abs(fit['slope']) for fit in fits)
    if any(mean is None for mean in means) or not np.isfinite(span) or span <= 0:
        return None
    return float(100 * np.mean(np.abs(means[0] - means[1])) / span)


def validate_straightness(r2_min, bend_max, overlap_max=10.):
    if not np.isfinite(r2_min) or not 0<=r2_min<=1:
        raise ValueError('R² 下限必须为 0 到 1。')
    if not np.isfinite(bend_max) or bend_max<0:
        raise ValueError('弯曲偏离上限必须为非负百分数。')
    if not np.isfinite(overlap_max) or overlap_max<0:
        raise ValueError('中心重合差上限必须为非负百分数。')


def classify_record(record, enabled=False, r2_min=.95, bend_max=10., overlap_max=10.):
    validate_straightness(r2_min,bend_max,overlap_max)
    diff=record.get('difference')
    if diff is None or not np.isfinite(diff) or diff<0: return 'unknown'
    if diff>3: return 'excluded'
    overlap=record.get('overlap_percent')
    if overlap is None or not np.isfinite(overlap): return 'unknown'
    if overlap>overlap_max: return 'excluded'
    if not enabled: return 'pass'
    metrics=[record.get('straightness',{}).get(d) for d in ('up','down')]
    if any(m is None or not np.isfinite([m['r2'],m['bend_percent']]).all() for m in metrics): return 'unknown'
    return 'pass' if all(m['r2']>=r2_min and m['bend_percent']<=bend_max for m in metrics) else 'excluded'


def scan_prefilter(files, cancel=None, progress=None):
    """Classify, never mark/delete data. Keep only small records, not signal arrays."""
    records = {}
    for i, path in enumerate(files):
        if cancel is not None and cancel.is_set():
            return None
        try:
            curve = read_curve(path)
            records[path.name] = prefilter_record(curve)
        except Exception as exc:
            records[path.name] = dict(category='unknown', difference=None, log10_gap=None, error=str(exc))
        if progress: progress(i + 1, len(files))
    return records


def read_curve(path):
    # Hash and parse the same bytes so a saved mark refers to exactly what was viewed.
    raw = Path(path).read_bytes()
    tdms = TdmsFile.read(io.BytesIO(raw))
    pairs = []
    for group in tdms.groups():
        channels = {c.name.casefold(): c for c in group.channels()}
        if 'bias' in channels and 'current' in channels:
            pairs.append((channels['bias'], channels['current']))
    if len(pairs) != 1:
        raise ValueError('需要唯一同组 Bias / Current 通道；未猜测其他通道或跨组配对。')
    bias, current = pairs[0]
    if bias.dtype.kind not in 'iuf' or current.dtype.kind not in 'iuf':
        raise ValueError('Bias / Current 必须是实数通道。')
    x, y = np.asarray(bias[:], dtype=float), np.asarray(current[:], dtype=float)
    if x.ndim != 1 or y.ndim != 1 or len(x) != len(y) or len(x) < 3:
        raise ValueError('Bias / Current 必须等长且至少三个点。')
    if not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError('数据存在 NaN / Inf，未自动删点。')
    signs = np.sign(np.diff(x))
    active = np.flatnonzero(signs)
    fits = {'up': None, 'down': None}
    center_fits = {'up': None, 'down': None}
    branches = []
    if len(active):
        signs[:active[0]] = signs[active[0]]
        # Native NumPy forward-fill replaces the per-sample Python loop.
        indices = np.maximum.accumulate(np.where(signs != 0, np.arange(len(signs)), 0))
        signs = signs[indices]
        turns = np.flatnonzero(signs[1:] != signs[:-1]) + 1
        bounds = [0, *turns.tolist(), len(x) - 1]
        branches = [(a, b + 1, 'up' if signs[a] > 0 else 'down') for a, b in zip(bounds[:-1], bounds[1:])]
        for direction in fits:
            candidates = [(a, b) for a, b, d in branches if d == direction]
            if len(candidates) == 1:
                a, b = candidates[0]
                fits[direction] = fit_direction(x[a:b], y[a:b])
                center = center_window(x[a:b], y[a:b])
                if center is not None:
                    center_fits[direction] = fit_direction(*center)
    legacy = legacy_parameters(x, y)
    return {'x': x, 'y': y, 'fits': legacy['fits'], 'full_branch_fits': fits, 'center_fits': center_fits,
            'legacy': legacy, 'branches': branches,
            'sha256': hashlib.sha256(raw).hexdigest(),
            'x_channel': bias.path, 'y_channel': current.path,
            'x_unit': 'V', 'y_unit': 'nA',
            'unit_basis': 'User corrected Bias to V on 2026-09-26; Current nA; numeric arrays unchanged',
            'file_units': {'bias': str(bias.properties.get('unit_string', '')),
                           'current': str(current.properties.get('unit_string', ''))}}


class ReviewStore:
    """SQLite transactions avoid partial JSON writes and competing-window lost updates."""
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=10)
        self.db.execute('CREATE TABLE IF NOT EXISTS marks (folder TEXT, name TEXT, sha256 TEXT, updated TEXT, PRIMARY KEY(folder,name))')
        self.db.execute('CREATE TABLE IF NOT EXISTS positions (folder TEXT PRIMARY KEY, name TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS decisions (folder TEXT, name TEXT, sha256 TEXT, good INTEGER, origin TEXT, PRIMARY KEY(folder,name,sha256))')
        self.db.execute("INSERT OR IGNORE INTO decisions SELECT folder,name,sha256,1,'legacy_manual' FROM marks")
        self.db.commit()

    @staticmethod
    def folder_key(folder):
        return os.path.normcase(str(Path(folder).resolve()))

    def marks(self, folder):
        return dict(self.db.execute('SELECT name,sha256 FROM marks WHERE folder=?', (self.folder_key(folder),)))

    def mark(self, folder, path, digest, good):
        if Path(path).resolve().parent != Path(folder).resolve():
            raise ValueError('标记文件不属于当前目录。')
        if good and sha256(path) != digest:
            raise ValueError('源文件在显示后发生变化；请重新加载后再标记。')
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO decisions VALUES (?,?,?,?,?)',
                            (self.folder_key(folder), Path(path).name, digest, int(good), 'manual'))
            if good:
                self.db.execute('INSERT OR REPLACE INTO marks VALUES (?,?,?,?)',
                                (self.folder_key(folder), Path(path).name, digest, datetime.now().astimezone().isoformat()))
            else:
                self.db.execute('DELETE FROM marks WHERE folder=? AND name=?', (self.folder_key(folder), Path(path).name))

    def default_keep(self, folder, records):
        """Initialize passing content once. Manual cancellation survives rescans/restarts."""
        key=self.folder_key(folder)
        with self.db:
            known={(name,digest) for name,digest in self.db.execute('SELECT name,sha256 FROM decisions WHERE folder=?',(key,))}
            for name,record in records.items():
                digest=record.get('sha256')
                if record['category']!='pass' or not digest or (name,digest) in known: continue
                if Path(name).name!=name or sha256(Path(folder)/name)!=digest:
                    raise ValueError('预筛后源文件发生变化，请重新预筛。')
                inserted=self.db.execute('INSERT OR IGNORE INTO decisions VALUES (?,?,?,?,?)',(key,name,digest,1,'prefilter')).rowcount
                if inserted:
                    self.db.execute('INSERT OR REPLACE INTO marks VALUES (?,?,?,?)',
                                    (key,name,digest,datetime.now().astimezone().isoformat()))
        return self.marks(folder)

    def position(self, folder, name=None):
        key = self.folder_key(folder)
        if name is not None:
            with self.db:
                self.db.execute('INSERT OR REPLACE INTO positions VALUES (?,?)', (key, name))
        row = self.db.execute('SELECT name FROM positions WHERE folder=?', (key,)).fetchone()
        return row[0] if row else None

    def valid_marks(self, folder, files):
        saved = self.marks(folder)
        by_name = {p.name: p for p in files}
        valid, stale = {}, []
        # ponytail: rehash only saved Good files on folder open; background IO if this becomes slow.
        for name, digest in saved.items():
            path = by_name.get(name)
            if path and sha256(path) == digest:
                valid[name] = digest
            else:
                stale.append(name)
        return valid, stale

    def close(self):
        self.db.close()


def export_good(folder, marks, destination):
    source, parent = Path(folder).resolve(), Path(destination).resolve()
    if parent == source or source in parent.parents:
        raise ValueError('输出目录不能位于源数据目录内。')
    if not marks:
        raise ValueError('尚无 Good 文件。')
    out = parent / ('Good_' + datetime.now().strftime('%Y%m%d_%H%M%S') + '_' + uuid.uuid4().hex[:6])
    out.mkdir(parents=True, exist_ok=False)
    incomplete = out / 'INCOMPLETE.txt'
    incomplete.write_text('导出未完成，请勿将本目录视为完整筛选结果。', encoding='utf-8')
    records = []
    for name, digest in sorted(marks.items()):
        if Path(name).name != name or Path(name).suffix.lower() != '.tdms':
            raise ValueError('非法源文件名。')
        src, temp = source / name, out / (name + '.partial')
        shutil.copyfile(src, temp)
        if sha256(temp) != digest:
            raise ValueError(f'{name} 与人工标记时的内容不一致，导出已中止。')
        temp.replace(out / name)
        records.append({'file': name, 'source': str(src), 'sha256': digest})
    manifest = {'application': 'IV Sweep-TDMS Viewer_slope (independent rebuild)',
                'selection': 'Good marks: prefilter defaults with persistent manual overrides; not all manually confirmed', 'source_folder': str(source),
                'created_at': datetime.now().astimezone().isoformat(), 'count': len(records), 'files': records,
                'note': 'Unmodified TDMS copies. De-Save later does not delete older export snapshots.'}
    (out / 'selection.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    incomplete.unlink()
    return out
