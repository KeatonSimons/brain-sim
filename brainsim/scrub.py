"""Privacy scrub: a second wall behind the format.

The format (brainsim/format.py) already has no field for free text. This module is the backstop:
  * find_leaks() scans an output for personal patterns and for any long run copied from a source string. The page-data
    writer (brainsim/__main__.py write_data) runs it on every write, and the tests use it to prove nothing was copied;
  * scrub_text() is a helper for your own adapter, if it ever needs to log a string: it redacts personal patterns.
    The built-in adapters log counts only.
"""
import re

PATTERNS = [
    ('email', re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')),
    ('phone', re.compile(r'(?<![\w.])(?:\+?\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?![\w.])')),
    ('home path', re.compile(r'(?:/Users|/home|C:\\\\Users|C:\\Users)[/\\][^/\\\s"\']+')),
    ('ipv4', re.compile(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])')),
    ('url', re.compile(r'https?://[^\s"\'<>]+')),
    ('secret', re.compile(r'(?i)\b(?:sk|pk|rk|ghp|gho|xox[abp]|AKIA)[-_A-Za-z0-9]{12,}')),
    ('uuid', re.compile(r'\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b', re.I)),
]


def scrub_text(s, extra_terms=()):
    """Return s with personal data replaced by [kind]. extra_terms: exact words to mask (for example a username)."""
    if not isinstance(s, str):
        return s
    for name, rx in PATTERNS:
        s = rx.sub(f'[{name}]', s)
    for term in extra_terms:
        if term and len(term) >= 3:
            s = re.sub(re.escape(term), '[name]', s, flags=re.I)
    return s


def find_leaks(output, sources=(), run=24, extra_terms=(), whole_words=False):
    """Scan output text. Returns a list of (kind, sample) for: personal patterns, local identity words, and any
    run of `run` characters copied verbatim from one of the source strings."""
    hits = []
    for name, rx in PATTERNS:
        if name == 'url':
            continue  # the page credits its licences by URL on purpose; URLs are checked in the repo gate instead
        for m in rx.finditer(output):
            hits.append((name, m.group(0)[:40]))
    low = output.lower()
    for term in extra_terms:
        if not term or len(term) < 3:
            continue
        found = re.search(r'(?<![a-z0-9])' + re.escape(term.lower()) + r'(?![a-z0-9])', low) if whole_words else term.lower() in low
        if found:
            hits.append(('local name', term))
    for src in sources:
        if not isinstance(src, str) or len(src) < run:
            continue
        for i in range(0, len(src) - run + 1, max(1, run // 2)):
            chunk = src[i:i + run]
            if chunk.strip() and len(set(chunk)) > 6 and chunk in output:
                hits.append(('copied text', chunk))
                break
    return hits
