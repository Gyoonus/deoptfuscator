"""Native code: removal of bogus control flow (opaque predicates in the
style of O-LLVM) from ARM64 ELF shared libraries. Needs angr
(pip install 'deoptfuscator[native]'); see bcf.py."""

from .bcf import ASSUMPTIONS, NativeError, deobfuscate_so
from .query import check_branch, prepare

__all__ = ["ASSUMPTIONS", "NativeError", "check_branch", "deobfuscate_so",
           "prepare"]
