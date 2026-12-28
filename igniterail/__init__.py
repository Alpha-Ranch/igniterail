"""IgniteRail engineering workflow tools."""

__version__ = "1.3.0"

# Resolve the package's -m entry point from cli.py, the distributed CLI file.
import sys

if sys.argv[0:1] == ["-m"]:
    from importlib.util import spec_from_file_location
    from pathlib import Path

    class _PackageEntrypoint:
        def find_spec(self, fullname, path=None, target=None):
            if fullname == f"{__name__}.__main__":
                sys.meta_path.remove(self)
                return spec_from_file_location(fullname, Path(__file__).with_name("cli.py"))
            return None

    sys.meta_path.insert(0, _PackageEntrypoint())
