"""StrictVersion as in the removed distutils.version, for Yapsy 1.12.2."""

import re
from functools import total_ordering

_VERSION_RE = re.compile(r"^(\d+)\.(\d+)(\.(\d+))?([ab](\d+))?$", re.ASCII)


@total_ordering
class StrictVersion:
    def __init__(self, vstring=None):
        if vstring is not None:
            self.parse(vstring)

    def parse(self, vstring):
        match = _VERSION_RE.match(vstring.strip())
        if not match:
            raise ValueError("invalid version number '{0}'".format(vstring))
        major, minor, patch = match.group(1, 2, 4)
        self.version = (int(major), int(minor), int(patch or 0))
        self.prerelease = (
            (match.group(5)[0], int(match.group(6))) if match.group(5) else None)

    def _key(self):
        # A release sorts after its pre-releases.
        pre = self.prerelease or ("z", 0)
        return self.version, pre

    def __eq__(self, other):
        if isinstance(other, str):
            other = StrictVersion(other)
        return self._key() == other._key()

    def __lt__(self, other):
        if isinstance(other, str):
            other = StrictVersion(other)
        return self._key() < other._key()

    def __str__(self):
        major, minor, patch = self.version
        text = "{0}.{1}".format(major, minor) if patch == 0 else \
            "{0}.{1}.{2}".format(major, minor, patch)
        if self.prerelease:
            text += "{0}{1}".format(*self.prerelease)
        return text

    def __repr__(self):
        return "StrictVersion('{0}')".format(self)
