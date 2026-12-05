import importlib.machinery
import importlib.util
from pathlib import Path
import sys
from types import ModuleType


def load_script(path: Path) -> ModuleType:
    """Import a script from the chezmoi source without leaving bytecode in it."""
    name = path.stem.replace("-", "_").replace(".", "_")
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_file_location(name, path, loader=loader)
    if spec is None or spec.loader is None:
        raise AssertionError(f"cannot load script: {path}")
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    # @dataclass with deferred annotations looks its module up in sys.modules.
    shadowed = sys.modules.get(name)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
        if shadowed is None:
            del sys.modules[name]
        else:
            sys.modules[name] = shadowed
    return module
