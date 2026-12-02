"""Reusing results: a part of the suite is computed again only if something it depends on has changed.

A result is stored under a key made of everything that can change it:
- the interpreter (implementation and version) and whether the run was a quick one;
- the blob's bytes, the profile (every field) and the platform of the device;
- every source file of this repository that the part's modules import, directly or through others. The list is not kept by hand:
  it is read from the imports in the files, including those inside functions;
- for the parts that run the daemon, every profile file (the daemon chooses its profile among all of them);
- the code that calls the checks (given by the caller).
Not part of the key: the interpreter's standard library and the machine. For a release run everything is computed again (--fresh).

The files hold values computed from device blobs and belong below a git-ignored directory. They are read with pickle: use only a
directory that this suite wrote."""
import ast
import hashlib
import os
import pickle
import platform
import sys
import tempfile

FORMAT = 1                                    # raise when the stored form changes
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOTS = ("scripts", "src", "tests")           # where the suite's imports are found, in the order of its sys.path
# The modules whose checks make up a part; "replay" is AC-R5 judged on the real daemon and needs both sides.
PARTS = {"open": ("safetysim.openloop",), "loop": ("safetysim.plant",), "daemon": ("safetysim.daemonsim",),
         "replay": ("safetysim.openloop", "safetysim.daemonsim")}
RUNS_THE_DAEMON = ("daemon", "replay")


def module_file(name: str, repo: str) -> str | None:
    parts = name.split(".")
    for root in ROOTS:
        base = os.path.join(repo, root, *parts)
        for path in (base + ".py", os.path.join(base, "__init__.py")):
            if os.path.isfile(path):
                return path
    return None


def imports_of(path: str, module: str) -> set[str]:
    """Every module name the file may import: `import a.b`, `from a import b` (b may be a module), relative ones included."""
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read(), path)
    package = module.split(".") if path.endswith("__init__.py") else module.split(".")[:-1]
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[:len(package) - node.level + 1]
                base += node.module.split(".") if node.module else []
            else:
                base = node.module.split(".")
            found.add(".".join(base))
            found.update(".".join(base + [alias.name]) for alias in node.names)
    return found


def closure(modules, repo: str = REPO) -> list[str]:
    """The repository's source files behind these modules, with the __init__.py of every package on the way (paths relative to
    the repository)."""
    todo, seen, files = list(modules), set(), set()
    while todo:
        name = todo.pop()
        if name in seen or not name:
            continue
        seen.add(name)
        todo.append(name.rpartition(".")[0])          # importing a.b.c also runs a and a.b
        path = module_file(name, repo)
        if path is None:
            continue                                   # standard library, or a name that is no module
        files.add(os.path.relpath(path, repo))
        todo.extend(imports_of(path, name))
    return sorted(files)


def _digest(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def profile_files(repo: str = REPO) -> list[str]:
    folder = os.path.join(repo, "src", "surface_power", "profiles")
    return sorted(os.path.relpath(os.path.join(folder, n), repo) for n in os.listdir(folder) if n.endswith(".toml"))


def key(part: str, device, blob_path: str, quick: bool, caller: str, repo: str = REPO,
        interpreter: str | None = None) -> str:
    interpreter = interpreter or f"{platform.python_implementation()} {sys.version}"
    files = closure(PARTS[part], repo) + (profile_files(repo) if part in RUNS_THE_DAEMON else [])
    h = hashlib.sha256()
    for item in (str(FORMAT), part, interpreter, str(quick), _digest(blob_path), os.path.basename(blob_path),
                 repr(device.profile), device.platform, caller, *(f"{p}={_digest(os.path.join(repo, p))}" for p in files)):
        h.update(item.encode())
        h.update(b"\0")
    return h.hexdigest()


class Store:
    """One file per result in `folder`; without a folder nothing is kept. `fresh`: compute everything, still store it."""

    def __init__(self, folder: str | None, fresh: bool = False):
        self.folder, self.fresh = folder, fresh

    def get(self, name: str):
        if self.folder is None or self.fresh:
            return None
        try:
            with open(os.path.join(self.folder, name + ".pickle"), "rb") as f:
                return pickle.load(f)
        except (OSError, EOFError, pickle.UnpicklingError, AttributeError, ImportError):
            return None                                 # absent, half written or of another time: compute it again

    def put(self, name: str, value) -> None:
        if self.folder is None:
            return
        with tempfile.NamedTemporaryFile(dir=self.folder, suffix=".tmp", delete=False) as f:
            pickle.dump(value, f, pickle.HIGHEST_PROTOCOL)
        os.replace(f.name, os.path.join(self.folder, name + ".pickle"))
