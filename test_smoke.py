"""Run with a built native backend. Generates its own 80,000-point test sweep."""
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
from nptdms import ChannelObject, TdmsWriter
from viewer_core import read_curve, prefilter_record, classify_record, ReviewStore

with TemporaryDirectory() as temp:
    folder = Path(temp)
    path = folder / "sample.tdms"
    bias = np.r_[np.linspace(-.2, .2, 40001), np.linspace(.2, -.2, 40001)[1:-1]]
    with TdmsWriter(path) as writer:
        writer.write_segment([ChannelObject("Sweep", "Bias", bias),
                              ChannelObject("Sweep", "Current", 2*bias + .01)])
    record = prefilter_record(read_curve(path))
    assert classify_record(record) == "pass"
    review = ReviewStore(folder / "test.sqlite3")
    try:
        assert path.name in review.default_keep(folder, {path.name: record})
        review.mark(folder, path, record["sha256"], False)
        assert path.name not in review.default_keep(folder, {path.name: record})
    finally:
        review.close()
print("OK")
