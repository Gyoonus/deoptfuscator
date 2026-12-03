"""Minimal stand-in for the `imp` module, which Python 3.12 removed.

Obfuscapk pins Yapsy 1.12.2, whose plugin loader still calls
`imp.load_module()` for plugin source files and packages. This shim covers
exactly that use with importlib. make_fixtures.sh puts this directory on
PYTHONPATH only when Python >= 3.12.
"""

import importlib.util
import os
import sys

PY_SOURCE = 1
PKG_DIRECTORY = 5


def load_module(name, file, pathname, description):
    kind = description[2]
    if kind == PKG_DIRECTORY:
        location = os.path.join(pathname, "__init__.py")
        search = [pathname]
    elif kind == PY_SOURCE:
        location = pathname
        search = None
    else:
        raise ImportError("imp shim: unsupported module kind {0!r}".format(kind))
    spec = importlib.util.spec_from_file_location(
        name, location, submodule_search_locations=search)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
