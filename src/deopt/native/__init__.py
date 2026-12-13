"""Native code: removal of bogus control flow (opaque predicates in the
style of O-LLVM) from ARM64 and x86-64 ELF files. Needs angr
(pip install 'deoptfuscator[native]'); see bcf.py. Without it, each
function raises NativeError with that advice: the modules that do the
work import angr when they are loaded."""

from .errors import NEEDS_ANGR, NativeError

try:
    import angr  # noqa: F401
except ImportError:
    def _needs_angr(*_args, **_kwargs):
        raise NativeError(NEEDS_ANGR)

    analyse = check_block = check_branch = deobfuscate_so = prepare = (
        _needs_angr)
    __all__ = ["NativeError", "analyse", "check_block", "check_branch",
               "deobfuscate_so", "prepare"]
else:
    from .bcf import ASSUMPTIONS, deobfuscate_so
    from .query import analyse, check_block, check_branch, prepare

    __all__ = ["ASSUMPTIONS", "NativeError", "analyse", "check_block",
               "check_branch", "deobfuscate_so", "prepare"]
