import importlib

import pytest

MODULES = [
    "gagely",
    "gagely.usgs",
    "gagely.usgs.daily",
    "gagely.usgs.continuous",
    "gagely.contrail",
]


@pytest.mark.parametrize("module_path", MODULES)
def test_import_star(module_path):
    mod = importlib.import_module(module_path)
    missing = [n for n in getattr(mod, "__all__", []) if not hasattr(mod, n)]
    assert not missing, f"{module_path}.__all__ lists names not on the module: {missing}"
