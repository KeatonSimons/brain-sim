"""Adapter: any JSON file in the brain-sim/1 format (docs/EVENT-FORMAT.md). Validates and strips it to the schema."""
import json

from ..format import FormatError, normalize


def load(path, now=None):
    with open(path, encoding='utf-8-sig') as fh:     # -sig: files saved with a byte-order mark (Windows Notepad) work too
        doc = json.load(fh)
    if not isinstance(doc, dict):
        raise FormatError('the file must hold one JSON object ({"format": "brain-sim/1", "events": [...]}), not a '
                          + type(doc).__name__)
    doc.setdefault('source', 'json')
    return normalize(doc, now=now)
