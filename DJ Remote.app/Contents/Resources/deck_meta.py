"""Opt-in local OCR for the calibrated rekordbox Performance layout."""
import math
import re
import sys
import unicodedata

# Top-left normalized coordinates for horizontal 4 decks with FX shown.
REGIONS = {
    '0/Track Title': (.038, .372, .275, .022),
    '0/Deck BPM': (.345, .515, .044, .026),
    '1/Track Title': (.605, .372, .275, .022),
    '1/Deck BPM': (.617, .515, .045, .026),
}
_BPM = re.compile(r'^([0-9]{2,3})[.,]([0-9]{2})(?:\s*BPM)?$', re.I)
_EMPTY = {'not loaded', 'no track loaded', 'sampler input', 'track title'}


def _jpeg_size(data):
    """Read SOF dimensions without decoding or writing the input JPEG."""
    if not isinstance(data, bytes) or len(data) < 20 or data[:2] != b'\xff\xd8':
        return None
    i = 2
    while i < len(data) - 3 and data[i] == 255:
        while i < len(data) and data[i] == 255:
            i += 1
        if i >= len(data) - 2:
            break
        marker = data[i]
        i += 1
        if marker in (0xDA, 0xD9):
            break
        n = int.from_bytes(data[i:i+2], 'big')
        if n < 2 or i+n > len(data):
            break
        if marker in (0xc0, 0xc1, 0xc2) and n >= 8:
            return (int.from_bytes(data[i+5:i+7], 'big'),
                    int.from_bytes(data[i+3:i+5], 'big'))
        i += n
    return None


def _bpm(text):
    m = _BPM.fullmatch(text.strip())
    if not m:
        return None
    value = int(m[1]) + int(m[2])/100
    return f'{value:.2f}' if 35 <= value <= 330 else None


def _title(text):
    text = ' '.join(unicodedata.normalize('NFC', text).split())
    if (not text or len(text) > 180 or text.casefold().strip('.…') in _EMPTY
            or not any(c.isalpha() for c in text)
            or any(unicodedata.category(c).startswith('C') for c in text)):
        return None
    return text


def _recognize(data, regions):
    """Process only explicit rectangles via Apple's on-device Vision API."""
    import objc
    from Foundation import NSData
    from Quartz import CGRectMake
    import Vision

    with objc.autorelease_pool():
        requests = {}
        for key, (x, y, w, h) in regions.items():
            request = Vision.VNRecognizeTextRequest.alloc().init()
            request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
            request.setUsesLanguageCorrection_(False)
            request.setRegionOfInterest_(CGRectMake(x, 1-y-h, w, h))
            requests[key] = request
        payload = NSData.dataWithBytes_length_(data, len(data))
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(payload, {})
        ok, _error = handler.performRequests_error_(list(requests.values()), None)
        if not ok:
            return {}
        result = {}
        for key, req in requests.items():
            candidates = []
            for entry in req.results() or ():
                for candidate in entry.topCandidates_(1) or ():
                    candidates.append((str(candidate.string()), float(candidate.confidence())))
            result[key] = candidates
        return result


def read_decks(jpeg_bytes, *, regions=None):
    """Return only confidently recognized title/BPM strings, or an empty dict.

    Default layout is calibrated, not autodetected. Pass disjoint, normalized
    top-left ROIs via a dict with a subset of REGIONS keys for another layout.
    Invoke asynchronously and replace rather than merge the last sample.
    """
    if sys.platform != 'darwin' or not isinstance(jpeg_bytes, bytes) or len(jpeg_bytes) > 15_000_000:
        return {}
    size = _jpeg_size(jpeg_bytes)
    if not size or min(size) < 480:
        return {}
    if regions is None:
        if not 1.53 <= size[0] / size[1] <= 1.66:
            return {}
        regions = REGIONS
    if not isinstance(regions, dict) or not regions or not set(regions) <= set(REGIONS):
        return {}
    try:
        cleaned = {}
        for key, (x, y, w, h) in regions.items():
            if (not all(math.isfinite(v) for v in (x,y,w,h)) or min(x,y) < 0
                    or not 0 < w <= .30 or not 0 < h <= .04 or x+w > 1 or y+h > 1):
                return {}
            cleaned[key] = (x,y,w,h)
        raw = _recognize(jpeg_bytes, cleaned)
        result = {}
        for key in cleaned:
            coerce = _bpm if key.endswith('BPM') else _title
            options = set()
            for text, confidence in raw.get(key, ()):
                if not math.isfinite(confidence) or confidence < .80:
                    continue
                value = coerce(text)
                if value:
                    options.add(value)
            if len(options) == 1:
                result[key] = options.pop()
        return result
    except Exception:
        # Optional capture metadata must neither break the bridge nor log OCR data.
        return {}
