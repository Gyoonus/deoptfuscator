"""Native code: removal of bogus control flow (opaque predicates in the
style of O-LLVM) from ARM64 ELF shared libraries. Needs angr
(pip install 'deoptfuscator[native]'); see bcf.py."""

from .bcf import ASSUMPTIONS, NativeError, deobfuscate_so
from .query import analyse, check_block, check_branch, prepare

__all__ = ["ASSUMPTIONS", "NativeError", "analyse", "check_block",
           "check_branch", "deobfuscate_so", "prepare"]
