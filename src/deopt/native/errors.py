"""The error of native support, which callers import without angr."""

NEEDS_ANGR = "native support needs angr: pip install 'deoptfuscator[native]'"


class NativeError(Exception):
    """The file cannot be deobfuscated (message for the user)."""
