"""Hash the actual independently evaluated samples using only the standard library."""

from collections.abc import Mapping, Set
from hashlib import sha256


_FRAME_DOMAIN = b"ispopt/sample-frame/v1\x00"
_SAMPLE_DOMAIN = b"ispopt/sample/v1\x00"
_SET_DOMAIN = b"ispopt/sample-set/v1\x00"


def _records(value, label):
    if isinstance(value, (str, bytes, bytearray, memoryview, Mapping, Set)):
        raise TypeError(f"{label} must be an iterable of records")
    try:
        return iter(value)
    except TypeError:
        raise TypeError(f"{label} must be an iterable of records") from None


def sample_set_hash(samples):
    """Return lowercase SHA-256 for a nonempty stream of nonempty samples.

    Each sample is an ordered iterable of nonempty bytes, one entry per frame.
    Supply canonical frame bytes including any metadata needed to distinguish
    dimensions, layout, pixel format, or other interpretation of the payload.
    Sample order is ignored, but frame order and sample multiplicity are kept.
    Only fixed-size sample digests are retained for sorting.
    """
    digests = []
    for sample in _records(samples, "samples"):
        sample_digest = sha256(_SAMPLE_DOMAIN)
        frame_count = 0
        for frame in _records(sample, "sample"):
            if not isinstance(frame, bytes):
                raise TypeError("frames must be bytes")
            if not frame:
                raise ValueError("frames must be nonempty")
            frame_digest = sha256(_FRAME_DOMAIN)
            frame_digest.update(frame)
            sample_digest.update(frame_digest.digest())
            frame_count += 1
        if not frame_count:
            raise ValueError("samples must have at least one frame")
        digests.append(sample_digest.digest())
    if not digests:
        raise ValueError("sample set must be nonempty")
    digests.sort()
    collection = sha256(_SET_DOMAIN)
    for digest in digests:
        collection.update(digest)
    return collection.hexdigest()
