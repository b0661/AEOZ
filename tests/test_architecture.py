"""Architecture test: import and state rules between the parts of the code base (ADR 0007).

Parses the imports of ``src/aeoz`` and checks the optimizer boundaries
(ADR 0003 to 0011):

- ``cross-optimizer``: an optimizer never imports another optimizer.
- ``internals``: code outside an optimizer imports only the optimizer's package
  (its ``__init__.py``), never its modules.
- ``shared-config``: the shared device configuration never imports an
  optimizer, not even its package; settings do not build optimization
  parameters (ADR 0004).
- ``world-access``: only the parameter preparation of an optimizer
  (``<name>prepare.py`` or a ``prepare`` subpackage) reads configuration,
  predictions and measurements; no module of an optimizer, the preparation
  included, reads EMS state or the server. The optimizer's settings model
  (``<name>settings.py``) may import ``aeoz.config.configabc`` to define
  ``optimization.<name>``.
- ``preparation``: inside an optimizer only ``<name>optimizer.py``, the
  package ``__init__.py`` and the parameter preparation itself import the
  parameter preparation, so no other module reaches the configuration through
  it. The package and ``<name>optimizer.py`` may re-export the preparation, so
  the other modules import neither; only the package imports
  ``<name>optimizer.py``.
- ``optimizer-pydantic``: only the settings, request, preparation and API
  modules of an optimizer import Pydantic; optimization parameters are
  dataclasses.

It also parses the imports of ``tests`` and checks the rules for the whole code
base:

- ``pydantic-import``: only ``aeoz.core.pydantic`` imports Pydantic and
  its companion packages (``PYDANTIC_PACKAGES``); every other module imports
  their names from there (ADR 0015). ``aeoz.utils.datetimeutil`` is
  exempt, ``core.pydantic`` depends on it.

It parses the functions of AEOZdash and checks:

- ``aeozdash-state``: no function of ``aeoz.applications.aeozdash`` writes module
  state (a ``global`` statement, or an item, attribute or mutating method of a
  module-level name). State of the AEOZ application comes from its snapshot, view
  state from the request or the visitor's view (ADR 0020). ``AEOZDASH_STATE_ALLOWED``
  lists the state that is the same for every visitor, with the reason.

It parses the imports of AEOZdash and checks:

- ``aeozdash-html-import``: only ``aeoz.applications.aeozdash.components.html``
  imports FastHTML and MonsterUI; every other AEOZdash module imports its tags from
  there (ADR 0025).
- ``aeozdash-bokeh-import``: only ``aeoz.applications.aeozdash.components.plot``
  imports Bokeh; every other AEOZdash module builds its plots with it (ADR 0026).
  ``AEOZDASH_WRAPPED_PACKAGES`` lists both.
- ``aeozdash-page-routes``: a page adds its own routes in ``register_routes`` of its
  module, and ``main`` adds only the routes of the shell, ``AEOZDASH_SHELL_ROUTES``
  (ADR 0029). A route below ``/aeozdash/<page>`` of an existing page is in the module of
  that page; other paths (e.g. ``/aeozdash/run-logs``) only in some page module.

It parses the calls of ``src/aeoz`` and checks:

- ``host-timezone``: no function takes the host's time zone, by
  ``to_datetime()`` without input and ``in_timezone`` or ``to_timezone()``
  without offset, location and date-time. The host's zone is only a last resort
  for naive input (``timezones`` skill).

It parses the test functions and checks the limits of the ``testing`` skill:

- ``stacked-parametrize``: a test function has one ``parametrize``; stacked ones
  multiply into the full cartesian product of independent axes.

The number of variants of a test function is checked by ``scripts/check_test_budget.py``.

The output contract and the public request schema partly live in modules these
rules ban; from them the roles in ``CONTRACT_ROLES`` may import the names in
``CONTRACT_NAMES``.

Violations that existed when the test was introduced are listed in
``BASELINE``. The baseline only shrinks: a violation missing from it fails, and
so does an entry that no longer occurs. Remove the entries a change fixes. Add
entries only together with a new rule or a new entry in the lists below, for the
existing uses it reveals (ADR 0007).
"""

import ast
import functools
import os
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping, NamedTuple, Optional

import pytest

PACKAGE = "aeoz"
ROOT_DIR = Path(__file__).parent.parent
SRC_DIR = ROOT_DIR / "src"
TESTS_DIR = ROOT_DIR / "tests"

Optimizers = Mapping[str, tuple[str, ...]]


def _parse(path: Path) -> ast.Module:
    """The syntax tree of a file; each content is parsed once for all rules."""
    return _parse_source(path.read_text(encoding="utf-8"), str(path))


@functools.cache
def _parse_source(source: str, filename: str) -> ast.Module:
    return ast.parse(source, filename=filename)


def _exists_as_named(path: Path, root: Path) -> bool:
    """``path`` exists below ``root`` with exactly this spelling of each of its parts.

    ``Path.exists()`` ignores case on case-insensitive file systems (Windows,
    macOS), where ``GeneticOptimizer`` would match ``geneticoptimizer.py``; the
    directory listing keeps the spelling.
    """
    current = root
    for part in path.relative_to(root).parts:
        if not current.is_dir() or part not in os.listdir(current):
            return False
        current = current / part
    return True


def _is_package(path: Path, root: Path = SRC_DIR) -> bool:
    """A regular or namespace package: a directory holding Python modules."""
    return _exists_as_named(path, root) and path.is_dir() and any(path.rglob("*.py"))


def _is_module(module: str, src_dir: Path = SRC_DIR) -> bool:
    path = src_dir / Path(*module.split("."))
    module_file = path.with_suffix(".py")
    return (_exists_as_named(module_file, src_dir) and module_file.is_file()) or _is_package(
        path, src_dir
    )


def _discover_optimizers(src_dir: Path = SRC_DIR) -> dict[str, tuple[str, ...]]:
    """Optimizer name -> packages that belong to it.

    Every subpackage ``optimization/<name>`` is an optimizer; ``devices/<name>``
    holds its simulation devices, if present. Discovered, so that adding or
    removing an optimizer does not touch this test.
    """
    optimizers: dict[str, tuple[str, ...]] = {}
    for path in sorted((src_dir / PACKAGE / "optimization").iterdir()):
        if not _is_package(path, src_dir):
            continue
        name = path.name
        packages = [f"{PACKAGE}.optimization.{name}"]
        if _is_module(f"{PACKAGE}.devices.{name}", src_dir):
            packages.append(f"{PACKAGE}.devices.{name}")
        optimizers[name] = tuple(packages)
    return optimizers


OPTIMIZERS: dict[str, tuple[str, ...]] = _discover_optimizers()

# Modules an optimizer reads only during parameter preparation: configuration,
# predictions, measurements, EMS state, the server and the applications, and the shared device
# configuration (device settings, profiles, operation-mode enums).
WORLD_MODULES: tuple[str, ...] = (
    "aeoz.config",
    "aeoz.prediction",
    "aeoz.measurement",
    "aeoz.core.ems",
    "aeoz.core.emsettings",
    "aeoz.core.cachesettings",
    "aeoz.core.logsettings",
    "aeoz.core.database",
    "aeoz.core.databaseabc",
    "aeoz.core.dataabc",
    "aeoz.core.cache",
    "aeoz.adapter",
    "aeoz.server",
    "aeoz.applications",
    "aeoz.devices.settings",
    "aeoz.devices.profile",
    "aeoz.devices.devices",
    "aeoz.devices.devicesabc",
)

# Names that give access to configuration, predictions, measurements or EMS state.
WORLD_NAMES: dict[str, frozenset[str]] = {
    "aeoz.core.coreabc": frozenset(
        {
            "ConfigMixin",
            "PredictionMixin",
            "MeasurementMixin",
            "EnergyManagementSystemMixin",
            "get_config",
            "get_prediction",
            "get_measurement",
            "get_ems",
            "StartMixin",
            "DatabaseMixin",
            "get_database",
            "AdapterMixin",
            "get_adapter",
            "get_resource_registry",
            "config_initialized",
            "singletons_init",
        }
    ),
    "aeoz.optimization.optimizationabc": frozenset({"OptimizationBase"}),
}

# Modules that mix the output contract or the public request schema with
# configuration or Pydantic: from them an optimizer imports only the listed
# names (ADR 0004, 0007): the solution, its DataFrame type, the operation-mode
# enums of the plan's instructions, and the time windows and consumer schedule
# enums of a request.
CONTRACT_NAMES: dict[str, frozenset[str]] = {
    "aeoz.optimization.optimization": frozenset({"OptimizationSolution"}),
    "aeoz.core.pydantic": frozenset({"PydanticDateTimeDataFrame"}),
    "aeoz.devices.devicesabc": frozenset(
        {
            "ApplianceOperationMode",
            "BatteryOperationMode",
            "ConsumerDeadlinePolicy",
            "ConsumerScheduleMode",
        }
    ),
    "aeoz.config.configabc": frozenset(
        {
            "TimeWindow",
            "TimeWindowSequence",
            "ValueTimeWindow",
            "ValueTimeWindowSequence",
            "CycleTimeWindowSequence",
        }
    ),
}
# The roles that build the output or define the public schema, the only ones
# that may import the contract names of these modules; the parameters and the
# simulation stay free of Pydantic and configuration types (ADR 0009, 0004).
CONTRACT_ROLES: dict[str, tuple[str, ...]] = {
    "aeoz.core.pydantic": ("request", "convert", "visualize", "api"),
    "aeoz.devices.devicesabc": ("request", "convert", "visualize", "api"),
    "aeoz.config.configabc": ("request", "convert", "visualize", "api"),
}

# EMS state, the server and the applications, banned in parameter preparation too: the
# energy management passes the run start and the warm start as arguments (ADR 0006), and
# the optimizer never imports server code (ADR 0011).
PREPARATION_BANNED_MODULES: tuple[str, ...] = (
    "aeoz.core.ems",
    "aeoz.core.cache",
    "aeoz.server",
    "aeoz.applications",
)
PREPARATION_BANNED_NAMES: dict[str, frozenset[str]] = {
    "aeoz.core.coreabc": frozenset({"EnergyManagementSystemMixin", "StartMixin", "get_ems"}),
}

# The shared device configuration: never imports an optimizer (ADR 0004).
SHARED_CONFIG_MODULES: tuple[str, ...] = (
    "aeoz.devices.settings",
    "aeoz.devices.profile",
    "aeoz.devices.devices",
    "aeoz.devices.devicesabc",
)

# Pydantic, allowed only where external input arrives (ADR 0009, 0010).
PYDANTIC_MODULES: tuple[str, ...] = ("pydantic", "aeoz.core.pydantic")
PYDANTIC_ROLES: tuple[str, ...] = ("settings", "request", "api")

# Pydantic and its companion packages, imported only by the modules in
# PYDANTIC_GATEWAYS; everything else imports their names from core.pydantic
# (ADR 0015). datetimeutil is a gateway because core.pydantic imports it.
PYDANTIC_PACKAGES: tuple[str, ...] = (
    "pydantic",
    "pydantic_core",
    "pydantic_settings",
    "pydantic_extra_types",
    "numpydantic",
)
PYDANTIC_GATEWAYS: tuple[str, ...] = (
    "aeoz.core.pydantic",
    "aeoz.utils.datetimeutil",
)

# What an optimizer's settings model may import beyond the generic rules.
SETTINGS_ALLOWED_MODULES: tuple[str, ...] = ("aeoz.config.configabc",)


class Violation(NamedTuple):
    """One import that breaks an architecture rule."""

    rule: str
    module: str
    imported: str  # the imported module, or for "aeozdash-state" the written name


def _within(module: str, package: str) -> bool:
    return module == package or module.startswith(package + ".")


def _within_any(module: str, packages: Iterable[str]) -> bool:
    return any(_within(module, package) for package in packages)


def _module_name(path: Path, src_dir: Path = SRC_DIR) -> str:
    parts = list(path.relative_to(src_dir).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _optimizer_of(module: str, optimizers: Optimizers) -> Optional[str]:
    for name, packages in optimizers.items():
        if _within_any(module, packages):
            return name
    return None


def _is_preparation(module: str, optimizer: str, src_dir: Path = SRC_DIR) -> bool:
    """``optimization/<name>/<name>prepare.py`` or a package ``optimization/<name>/prepare/``."""
    package = f"aeoz.optimization.{optimizer}"
    subpackage = f"{package}.prepare"
    return (
        module == f"{package}.{optimizer}prepare"
        or module.startswith(subpackage + ".")
        or (module == subpackage and _is_package(src_dir / Path(*subpackage.split(".")), src_dir))
    )


def _has_role(module: str, optimizer: str, role: str) -> bool:
    """Module ``optimization/<name>/<name><role>.py`` (ADR 0010)."""
    return module == f"aeoz.optimization.{optimizer}.{optimizer}{role}"


def _names_hit(names: Mapping[str, frozenset[str]], source: str, name: str) -> bool:
    """``source:name`` is one of ``names``; ``*`` hits every module that has some."""
    listed = names.get(source, frozenset())
    return name in listed or (name == "*" and bool(listed))


def _imports(path: Path, module: str) -> Iterator[str]:
    """Yield every imported module, and ``module:name`` for each imported name.

    A module bound as a whole (``import a.b``, ``from a import b`` for a module
    ``b``, ``from a import *``) also yields ``module:*``: every name in it is
    reachable. Function-level and ``TYPE_CHECKING`` imports count: they are
    dependencies as well. A name listed in ``CONTRACT_NAMES`` yields only
    ``module:name``: importing it is no dependency on the rest of the module.
    """
    tree = _parse(path)
    package = module if path.name == "__init__.py" else module.rsplit(".", 1)[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
                yield f"{alias.name}:*"
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")
                base = base[: len(base) - (node.level - 1)]
                source = ".".join(base + ([node.module] if node.module else []))
            else:
                source = node.module or ""
            for alias in node.names:
                submodule = f"{source}.{alias.name}"
                if _is_module(submodule):
                    # Depends on the submodule, not on everything in ``source``.
                    yield submodule
                    yield f"{submodule}:*"
                else:
                    if alias.name not in CONTRACT_NAMES.get(source, frozenset()):
                        yield source
                    yield f"{source}:{alias.name}"


def _check(module: str, imported: str, optimizers: Optimizers) -> Iterator[Violation]:
    source, _, name = imported.partition(":")
    own = _optimizer_of(module, optimizers)
    if (
        own is not None
        and not name
        and _within_any(source, PYDANTIC_MODULES)
        and not _is_preparation(module, own)
        and not any(_has_role(module, own, role) for role in PYDANTIC_ROLES)
    ):
        yield Violation("optimizer-pydantic", module, source)
    if not _within(source, PACKAGE):
        return
    other = _optimizer_of(source, optimizers)

    if own is None:
        if other is None:
            return
        if _within_any(module, SHARED_CONFIG_MODULES):
            # Settings never build an optimizer's parameters.
            yield Violation("shared-config", module, source)
        elif source not in optimizers[other]:
            # Outside code may import an optimizer's package, not its modules.
            yield Violation("internals", module, source)
        return

    if other is not None and other != own:
        yield Violation("cross-optimizer", module, source)
        return

    if _is_preparation(module, own):
        if _names_hit(PREPARATION_BANNED_NAMES, source, name) or (
            not name and _within_any(source, PREPARATION_BANNED_MODULES)
        ):
            yield Violation("world-access", module, imported if name else source)
        return
    # The preparation and the modules that may re-export it: the package and
    # <name>optimizer.py. Only the package imports the optimizer module.
    package = f"aeoz.optimization.{own}"
    source_is_optimizer = _has_role(source, own, "optimizer")
    if not name and (_is_preparation(source, own) or source == package or source_is_optimizer):
        if module != package and not (
            _has_role(module, own, "optimizer") and not source_is_optimizer
        ):
            yield Violation("preparation", module, source)
        return
    if name:
        # A module listed in WORLD_MODULES or PYDANTIC_MODULES is reported by
        # its bare import, which _imports() yields for every non-contract name;
        # a contract name outside CONTRACT_ROLES gets the same label.
        if (
            source in CONTRACT_ROLES
            and name in CONTRACT_NAMES[source]
            and not any(_has_role(module, own, role) for role in CONTRACT_ROLES[source])
            and not (
                _has_role(module, own, "settings")
                and _within_any(source, SETTINGS_ALLOWED_MODULES + PYDANTIC_MODULES)
            )
        ):
            rule = "optimizer-pydantic" if _within_any(source, PYDANTIC_MODULES) else "world-access"
            yield Violation(rule, module, source)
            return
        if _names_hit(WORLD_NAMES, source, name) or (
            source in CONTRACT_NAMES
            and name not in CONTRACT_NAMES[source]
            and not _within_any(source, WORLD_MODULES + PYDANTIC_MODULES)
        ):
            yield Violation("world-access", module, imported)
        return
    if _within_any(source, WORLD_MODULES):
        if _has_role(module, own, "settings") and _within_any(source, SETTINGS_ALLOWED_MODULES):
            return
        yield Violation("world-access", module, source)


def _check_pydantic_import(module: str, imported: str) -> Iterator[Violation]:
    """Pydantic itself is imported only by the gateways (ADR 0015)."""
    source, _, name = imported.partition(":")
    if not name and _within_any(source, PYDANTIC_PACKAGES) and module not in PYDANTIC_GATEWAYS:
        yield Violation("pydantic-import", module, source)


AEOZDASH_PACKAGE = "aeoz.applications.aeozdash"

# Module state of AEOZdash that functions may write: the same for every visitor.
AEOZDASH_STATE_ALLOWED: Mapping[tuple[str, str], str] = {
    (
        f"{AEOZDASH_PACKAGE}.components.configcard.uihints",
        "LAZY_OPTIONS_SOURCES",
    ): "registry filled on import",
    (
        f"{AEOZDASH_PACKAGE}.components.configcard.uihints",
        "_item_models_resolved",
    ): "item models resolved once",
}

# Methods that change a list, dict, set, deque or OrderedDict in place.
MUTATING_METHODS = frozenset(
    {
        "add",
        "append",
        "appendleft",
        "clear",
        "discard",
        "extend",
        "insert",
        "move_to_end",
        "pop",
        "popitem",
        "remove",
        "reverse",
        "setdefault",
        "sort",
        "update",
    }
)


def _module_level_names(tree: ast.Module) -> set[str]:
    """Names a module binds at its top level by assignment."""
    names: set[str] = set()
    for node in tree.body:
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            targets = [node.target]
        names.update(target.id for target in targets if isinstance(target, ast.Name))
    return names


Function = ast.FunctionDef | ast.AsyncFunctionDef


def _scope_nodes(function: Function) -> Iterator[ast.AST]:
    """The nodes of a function's own scope, without the bodies of the functions it defines."""
    pending: list[ast.AST] = list(ast.iter_child_nodes(function))
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            pending.extend(ast.iter_child_nodes(node))


def _local_names(function: Function) -> set[str]:
    """Names a function binds itself: its parameters and the names it assigns."""
    arguments = function.args
    names = {
        argument.arg
        for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
    }
    names.update(a.arg for a in (arguments.vararg, arguments.kwarg) if a is not None)
    names.update(
        node.id
        for node in _scope_nodes(function)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
    )
    declared = {
        name
        for node in _scope_nodes(function)
        if isinstance(node, ast.Global)
        for name in node.names
    }
    return names - declared


def _written_targets(node: ast.AST) -> Iterator[ast.expr]:
    """The expressions a statement assigns to or deletes."""
    if isinstance(node, (ast.Assign, ast.Delete)):
        yield from node.targets
    elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
        yield node.target


def _module_state_writes(path: Path) -> Iterator[str]:
    """Module-level names the functions of a file write; ``global`` counts as a write."""
    tree = _parse(path)
    module_names = _module_level_names(tree)
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        shared = module_names - _local_names(function)
        for node in _scope_nodes(function):
            if isinstance(node, ast.Global):
                yield from node.names
            for target in _written_targets(node):
                if (
                    isinstance(target, (ast.Subscript, ast.Attribute))
                    and isinstance(target.value, ast.Name)
                    and target.value.id in shared
                ):
                    yield target.value.id
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in MUTATING_METHODS
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in shared
            ):
                yield node.func.value.id


def _check_aeozdash_state(module: str, path: Path) -> Iterator[Violation]:
    """AEOZdash keeps no state of the AEOZ application or of a visitor in modules (ADR 0020)."""
    if not _within(module, AEOZDASH_PACKAGE):
        return
    for name in _module_state_writes(path):
        if (module, name) not in AEOZDASH_STATE_ALLOWED:
            yield Violation("aeozdash-state", module, name)


AEOZDASH_HTML_MODULE = f"{AEOZDASH_PACKAGE}.components.html"
AEOZDASH_PLOT_MODULE = f"{AEOZDASH_PACKAGE}.components.plot"

# Libraries AEOZdash imports only through the one module that wraps them: rule -> (packages,
# module). FastHTML and MonsterUI through the HTML tag module (ADR 0025), Bokeh through the plot
# module (ADR 0026).
AEOZDASH_WRAPPED_PACKAGES: dict[str, tuple[tuple[str, ...], str]] = {
    "aeozdash-html-import": (("fasthtml", "monsterui"), AEOZDASH_HTML_MODULE),
    "aeozdash-bokeh-import": (("bokeh",), AEOZDASH_PLOT_MODULE),
}


def _check_wrapped_import(module: str, imported: str) -> Iterator[Violation]:
    """AEOZdash imports a wrapped library only through the module that wraps it."""
    source, _, name = imported.partition(":")
    if name or not _within(module, AEOZDASH_PACKAGE):
        return
    for rule, (packages, wrapper) in AEOZDASH_WRAPPED_PACKAGES.items():
        if module != wrapper and _within_any(source, packages):
            yield Violation(rule, module, source)


AEOZDASH_MAIN_MODULE = f"{AEOZDASH_PACKAGE}.main"
AEOZDASH_PAGES_PACKAGE = f"{AEOZDASH_PACKAGE}.pages"

# Routes main adds itself: the shell of the dashboard, which belongs to no page (ADR 0029)
AEOZDASH_SHELL_ROUTES = frozenset(
    {
        "/",
        "/favicon.ico",
        "/aeozdash/language",
        "/aeozdash/footer",
        "/aeozdash/health",
        "/aeozdash/assets/{filepath:path}",
    }
)

# Methods of the application that add a route
ROUTE_METHODS = frozenset({"get", "post", "put", "patch", "delete", "route", "add_route"})


def _route_path(node: ast.Call) -> str:
    """The path a route call adds, ``?`` if it is not a literal (also inside ``Route(...)``)."""
    argument = node.args[0] if node.args else None
    if isinstance(argument, ast.Call) and argument.args:
        argument = argument.args[0]
    if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
        return argument.value
    return "?"


def _app_routes(path: Path) -> Iterator[tuple[str, str]]:
    """The routes a file adds to ``app``: the function it does it in, and the path."""
    source = path.read_text(encoding="utf-8")
    if "app." not in source:
        return
    for scope, node in _scoped_nodes(_parse_source(source, str(path))):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ROUTE_METHODS
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "app"
        ):
            yield scope, _route_path(node)


def _page_of_path(path: str, src_dir: Path = SRC_DIR) -> Optional[str]:
    """The page module a path ``/aeozdash/<page>/...`` belongs to, if there is such a page."""
    parts = path.split("/")
    if len(parts) < 3 or parts[1] != "aeozdash":
        return None
    # A page that is a package has its page in ``page``
    for module in (
        f"{AEOZDASH_PAGES_PACKAGE}.{parts[2]}.page",
        f"{AEOZDASH_PAGES_PACKAGE}.{parts[2]}",
    ):
        if _is_module(module, src_dir):
            return module
    return None


def _check_aeozdash_routes(module: str, path: Path, src_dir: Path = SRC_DIR) -> Iterator[Violation]:
    """A page adds its own routes; main only those of the shell (ADR 0029)."""
    if not _within(module, AEOZDASH_PACKAGE):
        return
    for scope, route in _app_routes(path):
        if module == AEOZDASH_MAIN_MODULE:
            if route not in AEOZDASH_SHELL_ROUTES:
                yield Violation("aeozdash-page-routes", module, route)
            continue
        in_register = scope == "register_routes" or scope.startswith("register_routes.")
        page = _page_of_path(route, src_dir)
        if (
            not _within(module, AEOZDASH_PAGES_PACKAGE)
            or not in_register
            or (page is not None and page != module)
        ):
            yield Violation("aeozdash-page-routes", module, route)


HOST_TIMEZONE_EXEMPT = "aeoz.utils.datetimeutil"


def _scoped_nodes(tree: ast.Module) -> Iterator[tuple[str, ast.AST]]:
    """Every node with the qualified name of the function it is in, else ``<module>``.

    A function node itself comes with its own name (``Class.method``).
    """
    pending: list[tuple[ast.AST, str, str]] = [(tree, "<module>", "")]
    while pending:
        node, scope, prefix = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = f"{prefix}{node.name}"
            prefix = f"{scope}."
        elif isinstance(node, ast.ClassDef):
            prefix = f"{prefix}{node.name}."
        yield scope, node
        pending.extend((child, scope, prefix) for child in ast.iter_child_nodes(node))


def _given(node: ast.Call, parameters: tuple[Optional[str], ...]) -> bool:
    """Whether a call passes a value other than ``None`` to one of the named parameters.

    ``parameters`` lists the function's positional parameters in order; ``None``
    marks one that does not count. ``**kwargs`` may pass any of them.
    """

    def value(expr: ast.expr) -> bool:
        return not (isinstance(expr, ast.Constant) and expr.value is None)

    names = {name for name in parameters if name}
    positional = any(
        parameters[index] and value(arg) for index, arg in enumerate(node.args[: len(parameters)])
    )
    return positional or any(
        keyword.arg is None or (keyword.arg in names and value(keyword.value))
        for keyword in node.keywords
    )


def _is_host_timezone_call(node: ast.AST) -> bool:
    """A call of ``to_datetime()`` or ``to_timezone()`` that takes the host's time zone.

    ``to_datetime()`` without input and zone gives the time now in the host's zone;
    ``to_timezone()`` without offset, location and date-time gives the host's zone.
    ``**kwargs`` may pass any of them, so such a call is left out.
    """
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
    if name == "to_datetime":
        return not _given(node, ("date_input", None, "in_timezone"))
    if name == "to_timezone":
        return not _given(node, ("utc_offset", "location", None, "date_time"))
    return False


def _host_timezone_calls(path: Path) -> Iterator[str]:
    """The functions of a file that take the host's time zone; ``<module>`` for module level."""
    source = path.read_text(encoding="utf-8")
    if "to_datetime(" not in source and "to_timezone(" not in source:
        return
    for scope, node in _scoped_nodes(_parse_source(source, str(path))):
        if _is_host_timezone_call(node):
            yield scope


def _check_host_timezone(module: str, path: Path) -> Iterator[Violation]:
    """Source code takes the location's zone, UTC or the data's zone (timezones skill)."""
    if module == HOST_TIMEZONE_EXEMPT:
        return
    for function in _host_timezone_calls(path):
        yield Violation("host-timezone", module, function)


def _parametrize_values(decorator: ast.expr) -> Optional[ast.expr]:
    """The argument values of a ``parametrize`` decorator, or ``None`` for other decorators."""
    if not (
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr == "parametrize"
    ):
        return None
    for keyword in decorator.keywords:
        if keyword.arg == "argvalues":
            return keyword.value
    return decorator.args[1] if len(decorator.args) > 1 else ast.Constant(None)


def _test_functions(body: list[ast.stmt], prefix: str = "") -> Iterator[tuple[str, Function]]:
    """The functions of a module and its classes, where pytest collects tests."""
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield f"{prefix}{node.name}", node
        elif isinstance(node, ast.ClassDef):
            yield from _test_functions(node.body, f"{prefix}{node.name}.")


def _check_test_size(module: str, path: Path) -> Iterator[Violation]:
    """Test functions have one ``parametrize`` (testing skill)."""
    for name, function in _test_functions(_parse(path).body):
        values = [v for d in function.decorator_list if (v := _parametrize_values(d)) is not None]
        if len(values) > 1:
            yield Violation("stacked-parametrize", module, name)


@functools.cache
def collect_violations() -> frozenset[Violation]:
    """All architecture rule violations in the source tree and the tests."""
    violations: set[Violation] = set()
    for path in sorted((SRC_DIR / PACKAGE).rglob("*.py")):
        module = _module_name(path)
        for imported in _imports(path, module):
            violations.update(_check(module, imported, OPTIMIZERS))
            violations.update(_check_pydantic_import(module, imported))
            violations.update(_check_wrapped_import(module, imported))
        violations.update(_check_aeozdash_state(module, path))
        violations.update(_check_aeozdash_routes(module, path))
        violations.update(_check_host_timezone(module, path))
    for path in sorted(TESTS_DIR.rglob("*.py")):
        module = _module_name(path, ROOT_DIR)
        for imported in _imports(path, module):
            violations.update(_check_pydantic_import(module, imported))
        violations.update(_check_test_size(module, path))
    return frozenset(violations)


# Known violations when the test or a rule was introduced. Remove fixed entries; add only
# the existing uses revealed by a new rule or list entry (ADR 0007).
BASELINE: frozenset[Violation] = frozenset(
    {
        Violation("host-timezone", "aeoz.adapter.controllers.sma.smastpediagnostics", "_now"),
        Violation(
            "host-timezone", "aeoz.adapter.homeassistant", "HomeAssistantAdapter._acquire_data"
        ),
        Violation("host-timezone", "aeoz.adapter.nodered", "NodeREDAdapter._update_data"),
        Violation("host-timezone", "aeoz.applications.aeoz.main", "<module>"),
        Violation("host-timezone", "aeoz.applications.aeozdash.pages.admin", "AdminConfig"),
        Violation("host-timezone", "aeoz.applications.aeozdash.pages.control", "format_age"),
        Violation(
            "host-timezone",
            "aeoz.config.config",
            "ConfigEOS.settings_customise_sources.lazy_file_settings",
        ),
        Violation("host-timezone", "aeoz.config.config", "ConfigEOS.to_config_file"),
        Violation("host-timezone", "aeoz.core.cache", "CacheFileStore._search"),
        Violation("host-timezone", "aeoz.core.cache", "CacheFileStore._until_datetime_by_options"),
        Violation("host-timezone", "aeoz.core.cache", "CacheFileStore.clear"),
        Violation("host-timezone", "aeoz.core.cache", "CacheFileStore.delete"),
        Violation("host-timezone", "aeoz.core.cache", "CacheFileStore.set"),
        Violation("host-timezone", "aeoz.core.cache", "_hold_now"),
        Violation("host-timezone", "aeoz.core.cache", "cache_clear"),
        Violation("host-timezone", "aeoz.core.dataabc", "DataSequence.key_to_series"),
        Violation(
            "host-timezone",
            "aeoz.core.databaseabc",
            "DatabaseRecordProtocolMixin._db_init_metadata",
        ),
        Violation(
            "host-timezone", "aeoz.core.databaseabc", "DatabaseRecordProtocolMixin._search_window"
        ),
        Violation("host-timezone", "aeoz.core.emplan", "EnergyManagementPlan._update_time_range"),
        Violation("host-timezone", "aeoz.core.emplan", "EnergyManagementPlan.clear"),
        Violation(
            "host-timezone", "aeoz.core.emplan", "EnergyManagementPlan.get_active_instructions"
        ),
        Violation(
            "host-timezone",
            "aeoz.core.emplan",
            "EnergyManagementPlan.get_applicable_instructions_for_resource",
        ),
        Violation("host-timezone", "aeoz.core.emplan", "EnergyManagementPlan.get_next_instruction"),
        Violation("host-timezone", "aeoz.core.ems", "EnergyManagement._run_stages"),
        Violation("host-timezone", "aeoz.core.ems", "EnergyManagement.set_start_datetime"),
        Violation(
            "host-timezone", "aeoz.core.pydantic", "PydanticDateTimeDataFrame.from_dataframe"
        ),
        Violation("host-timezone", "aeoz.core.pydantic", "PydanticDateTimeSeries.from_series"),
        Violation("host-timezone", "aeoz.devices.devices", "ResourceRegistry.update_status"),
        Violation(
            "host-timezone", "aeoz.devices.settings.batterymeasurement", "measure_operating_point"
        ),
        Violation(
            "host-timezone", "aeoz.devices.settings.invertermeasurement", "measure_operating_point"
        ),
        Violation(
            "host-timezone",
            "aeoz.measurement.measurement",
            "Measurement.cumulative_meter_intervals",
        ),
        Violation("host-timezone", "aeoz.measurement.measurement", "Measurement.db_keep_datetime"),
        Violation(
            "host-timezone", "aeoz.optimization.genetic.geneticconvert", "energy_management_plan"
        ),
        Violation(
            "host-timezone", "aeoz.optimization.genetic.geneticconvert", "optimization_solution"
        ),
        Violation("host-timezone", "aeoz.optimization.genetic0.genetic0api", "fastapi_optimize"),
        Violation(
            "host-timezone", "aeoz.optimization.genetic0.genetic0convert", "energy_management_plan"
        ),
        Violation(
            "host-timezone", "aeoz.optimization.genetic0.genetic0convert", "optimization_solution"
        ),
        Violation(
            "host-timezone",
            "aeoz.optimization.genetic0.genetic0request",
            "Genetic0HomeApplianceRequest.to_parameters",
        ),
        Violation(
            "host-timezone",
            "aeoz.optimization.genetic0.genetic0visualize",
            "genetic0_generate_example_report",
        ),
        Violation("host-timezone", "aeoz.prediction.pvforecastakkudoktor", "main"),
        Violation("host-timezone", "aeoz.thermal.thermalabsences", "AbsenceStore._read"),
        Violation(
            "stacked-parametrize",
            "tests.test_adaptcontrolsmastpediagnostics",
            "TestReadOnly.test_never_writes",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_adaptcontrolsmastpepid",
            "TestClosedLoop.test_grid_power_settles_after_load_steps",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_aeozapierror",
            "test_problem_responses_keep_diagnostics_in_logs",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_aeozdashprofile",
            "TestEfficiencyGlyphs.test_drawn_curve_is_the_lookup_of_eos",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_aeozdashprofile",
            "TestLimitHeatMaps.test_heatmap_shows_the_lookup_of_eos",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_aeozdashrequest",
            "TestSubmittedSecrets.test_not_remembered",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_aeozdashtheme",
            "TestPalette.test_contrast_meets_wcag",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_cache",
            "TestCacheUntilUpdateDecorators.test_methods_with_identical_arguments_keep_separate_results",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_config",
            "TestConfigEOS.test_device_times_without_a_site_are_utc",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_config",
            "TestUnsavedSources.test_a_value_of_the_environment_is_not_saved",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_configabc",
            "TestTimeWindowDST.test_cycle_grid_ends_in_second_fold",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_configabc",
            "TestTimeWindowDST.test_effective_end_uses_later_instant",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_configmigrate",
            "TestDeviceMigration.test_migration_of_legacy_battery_fields",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_configreadiness",
            "TestChecks.test_horizon_prediction_too_short",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_datetimeutil",
            "TestToTime.test_to_time_datetime_strings_use_target_timezone",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_datetimeutil",
            "test_to_datetime_explicit_offset_preserves_instant",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_datetimeutil",
            "test_to_datetime_iso_instant_matches_generic_parser",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_datetimeutil",
            "test_to_datetime_naive_fractional_seconds_are_preserved",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_datetimeutil",
            "test_to_datetime_naive_precision_uses_target_timezone",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_devicesprofilebattery",
            "TestPrecomputedEfficiencyCurve.test_precomputed_lookup_matches_reference",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_devicesprofilecurve",
            "TestPrecomputedCurve.test_lookup_matches_reference",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_devicesprofileinverter",
            "TestDocument.test_rejects_invalid_powers",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_devicessettingsbattery",
            "TestDefaultsAndValidation.test_rejects_non_positive_power_limits",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_frostphysics",
            "TestRule.test_no_defrost_from_five_degrees",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_genetic0battery",
            "test_discharge_preserves_energy_at_or_below_min_soc",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_genetic0runresult",
            "test_conversion_failure_preserves_consistent_previous_results",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_genetic0runresult",
            "test_implicit_genetic_start_uses_site_timezone",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_genetic0runresult",
            "test_optimization_routes_only_selected_algorithm",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_geneticbattery",
            "test_discharge_preserves_energy_at_or_below_min_soc",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_geneticbatteryfullcharge",
            "test_parameters_hold_the_deadline_in_utc",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_geneticcompletedevices",
            "test_request_date_times_are_held_in_utc",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_geneticcompletetail",
            "test_genome_output_and_final_control_state",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_geneticcompletetimegrid",
            "test_snapshot_and_warm_start_preserve_aware_instants",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_geneticconfigoptimizerequest",
            "test_slot_alignment_uses_local_midnight",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_geneticparamsfeedin",
            "test_provider_revenues_survive_preparation_and_simulation",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_genticinverterefficiencycurve",
            "TestBatteryLimitedDischarge.test_constant_efficiency_is_unchanged",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_genticinverterefficiencycurve",
            "TestSolveAcForDcEnergy.test_result_is_consistent_with_the_curve",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_jit",
            "TestCacheIsOptional.test_damaged_files_are_replaced",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42appliancemidnight",
            "TestApplianceMidnight.test_the_day_of_a_run_that_ends_at_midnight",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42appliancemidnight",
            "TestRunsFromTheDayBefore.test_all_searches_use_the_same_starts",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42appliancemidnight",
            "TestRunsFromTheDayBefore.test_it_may_have_ended_exactly_at_midnight",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42appliancereports",
            "TestOnceAcrossMidnight.test_the_order_of_the_start_reports_does_not_matter",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42appliancereports",
            "TestRunInProgressWithoutCount.test_it_is_kept_up_to_twice_its_duration",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42applianceruns",
            "TestWindowsAndDeadlines.test_a_window_boundary_in_the_repeated_hour_is_the_second_one",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42invertercurve",
            "TestCurveInput.test_document_with_an_invalid_curve_is_rejected",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42invertercurve",
            "TestInterpolation.test_points_midpoints_and_clamping",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42invertercurve",
            "TestReferenceEfficiency.test_reference_load",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42invertercurve",
            "TestSolveAcForDcEnergy.test_result_is_consistent_with_the_curve",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42inverterzeropower",
            "TestSimulate.test_no_ac_energy_passes_an_inverter_without_power",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42objectiveunits",
            "TestSimulate.test_two_half_batteries_have_the_value_of_one_whole",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42peakshaving",
            "TestPeakShaving.test_grid_charging_is_cut_to_what_is_left_of_the_limit",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42planningdevices",
            "TestVehicleOptions.test_a_vehicle_above_its_target_charges_only_for_the_value_steps",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42planninggrid",
            "TestDaylightSaving.test_both_occurrences_of_the_repeated_hour_survive_saving",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42planninggrid",
            "TestDeadlineSettings.test_a_saved_moment_stays_the_same_on_another_host",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42planningthermal",
            "TestThermalResolver.test_a_broken_heat_proposal_never_cancels_the_run",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42searchexact",
            "TestVehicleValueSteps.test_vehicle_with_value_steps_and_battery_finds_the_optimum",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42searchexact",
            "TestVehicleValueSteps.test_vehicle_with_value_steps_finds_the_optimum",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42searchguard",
            "TestDeviceSearch.test_fill_the_grid_limit_uses_the_grid_energy_of_the_simulation",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42storage",
            "TestChargeLevels.test_vehicle_finishes_in_the_last_slot_at_its_level",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42storage",
            "TestDischargePower.test_profile_and_installation_limits_reach_the_storage",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42storage",
            "TestFirstSlotFraction.test_only_slot_0_is_shortened_for_charging",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42storage",
            "TestFirstSlotFraction.test_only_slot_0_is_shortened_for_discharging",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42storage",
            "TestSocLimits.test_discharge_preserves_energy_at_or_below_the_minimum",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42tailhorizon",
            "TestDailyAppliancesInTheTail.test_a_run_in_progress_is_the_run_of_its_day",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_ohmrakel42tailhorizon",
            "TestPlanWithTail.test_controls_end_with_the_control_horizon",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_optimizationcompatibility",
            "test_energy_parameter_aliases_preserve_wh_prices",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_optimizationsolutioncolumns",
            "TestSolutionColumns.test_a_planned_export_reaches_every_reader",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_optimizationsolutioncolumns",
            "TestSolutionColumns.test_without_export_the_column_is_zero",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_servermdns",
            "TestLifespanAnnouncement.test_server_runs_and_withdraws",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_serverports",
            "test_scoped_ipv6_port_probe_preserves_interface_id",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_thermaldevice",
            "TestBuildThermalDevice.test_electricity_equals_the_heat_pump_accounting",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_thermaldevice",
            "TestBuildThermalDevice.test_temperatures_equal_the_distribution_step",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_thermaldistribution",
            "TestDistributionAdditionalStateNames.test_integrated_source_building_and_total_heat_balances",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_thermaldistribution",
            "TestThermalDistribution.test_positive_physical_parameters_are_strict",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_thermalmodels",
            "TestTemperatureInterval.test_temperature_rejects_non_numeric_or_non_finite_values",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_thermalmodels",
            "TestThermalPlan.test_revision_requires_a_nonnegative_integer",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_thermalmodels",
            "TestThermalRC2Parameters.test_rc_parameters_require_finite_positive_numbers",
        ),
        Violation(
            "stacked-parametrize",
            "tests.test_thermalsettings",
            "TestThermalSettings.test_durations_are_positive_integer_seconds",
        ),
    }
)

# Made-up optimizers for the rule checks, so no real one is named in them.
SYNTHETIC_OPTIMIZERS: dict[str, tuple[str, ...]] = {
    "alpha": ("aeoz.optimization.alpha", "aeoz.devices.alpha"),
    "beta": ("aeoz.optimization.beta", "aeoz.devices.beta"),
}


def _format(violations: Iterable[Violation]) -> str:
    return "\n".join(f"  {v.rule}: {v.module} -> {v.imported}" for v in sorted(violations))


def _write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestArchitecture:
    """The code base keeps its architecture rules (ADR 0007)."""

    def test_no_new_violations(self) -> None:
        new = collect_violations() - BASELINE
        assert not new, (
            "Imports or module state break architecture rules (see tests/test_architecture.py, "
            "the optimizer-architecture skill, ADR 0003 to 0011, ADR 0015 and ADR 0020). Fix "
            "the code; "
            "do not extend BASELINE for new code:\n" + _format(new)
        )

    def test_baseline_has_no_stale_entries(self) -> None:
        stale = BASELINE - collect_violations()
        assert not stale, (
            "These baseline entries no longer occur. Remove them from BASELINE in "
            "tests/test_architecture.py:\n" + _format(stale)
        )


class TestOptimizerArchitecture:
    """Optimizer boundaries of ADR 0003 to 0011."""

    @pytest.mark.parametrize(
        ("module", "imported", "rule"),
        [
            # An optimizer importing another one.
            (
                "aeoz.optimization.beta.betaparams",
                "aeoz.optimization.alpha.forecast",
                "cross-optimizer",
            ),
            # Outside code importing an optimizer's module.
            (
                "aeoz.core.ems",
                "aeoz.optimization.alpha.alpha",
                "internals",
            ),
            # The shared device configuration importing an optimizer, even its package.
            (
                "aeoz.devices.settings.batterysettings",
                "aeoz.devices.alpha.battery",
                "shared-config",
            ),
            (
                "aeoz.devices.devicesabc",
                "aeoz.optimization.alpha",
                "shared-config",
            ),
            # The simulation reading predictions.
            (
                "aeoz.devices.alpha.inverter",
                "aeoz.prediction.interpolator",
                "world-access",
            ),
            # The solution conversion reading EMS state through a getter.
            (
                "aeoz.optimization.alpha.alphasolution",
                "aeoz.core.coreabc:get_ems",
                "world-access",
            ),
            # A getter reached through the whole module.
            (
                "aeoz.optimization.alpha.alpha",
                "aeoz.core.coreabc:*",
                "world-access",
            ),
            # EMS access through StartMixin.
            (
                "aeoz.devices.alpha.battery",
                "aeoz.core.coreabc:StartMixin",
                "world-access",
            ),
            # The API or visualization reaching configuration through a server helper.
            (
                "aeoz.optimization.alpha.alphaapi",
                "aeoz.applications.aeoz.api.error",
                "world-access",
            ),
            # Configuration settings next to the output contract.
            (
                "aeoz.optimization.alpha.alphaconvert",
                "aeoz.optimization.optimization:OptimizationCommonSettings",
                "world-access",
            ),
            (
                "aeoz.optimization.alpha.alphaconvert",
                "aeoz.optimization.optimization:*",
                "world-access",
            ),
            # A module that only ends in "prepare" is not parameter preparation.
            (
                "aeoz.optimization.alpha.unprepare",
                "aeoz.config.config",
                "world-access",
            ),
            # Neither is a plain module prepare.py.
            (
                "aeoz.optimization.alpha.prepare",
                "aeoz.config.config",
                "world-access",
            ),
            # Parameter preparation does not read EMS state either.
            (
                "aeoz.optimization.alpha.alphaprepare",
                "aeoz.core.coreabc:get_ems",
                "world-access",
            ),
            (
                "aeoz.optimization.alpha.alphaprepare",
                "aeoz.core.ems",
                "world-access",
            ),
            # The EMS run cache, also banned in parameter preparation.
            (
                "aeoz.optimization.alpha.alphaprepare",
                "aeoz.core.cache",
                "world-access",
            ),
            # Configuration reached through the parameter preparation.
            (
                "aeoz.optimization.alpha.alphaconvert",
                "aeoz.optimization.alpha.alphaprepare",
                "preparation",
            ),
            (
                "aeoz.optimization.alpha.alphavisualize",
                "aeoz.optimization.alpha.prepare.alphadevices",
                "preparation",
            ),
            # The parameter preparation reaching the server.
            (
                "aeoz.optimization.alpha.alphaprepare",
                "aeoz.applications.aeoz.api.error",
                "world-access",
            ),
            # The package may re-export the preparation.
            (
                "aeoz.optimization.alpha.alphaconvert",
                "aeoz.optimization.alpha",
                "preparation",
            ),
            # The optimizer module may re-export the preparation.
            (
                "aeoz.optimization.alpha.alphaconvert",
                "aeoz.optimization.alpha.alphaoptimizer",
                "preparation",
            ),
            (
                "aeoz.devices.alpha.battery",
                "aeoz.optimization.alpha.alphaoptimizer",
                "preparation",
            ),
            # Pydantic in the simulation.
            (
                "aeoz.optimization.alpha.devices.alphabattery",
                "pydantic",
                "optimizer-pydantic",
            ),
            (
                "aeoz.optimization.alpha.alphaparameters",
                "aeoz.core.pydantic",
                "optimizer-pydantic",
            ),
            # Only the settings model under optimization/ may import config.configabc.
            (
                "aeoz.devices.alpha.alphasettings",
                "aeoz.config.configabc",
                "world-access",
            ),
        ],
    )
    def test_detects_violation(self, module: str, imported: str, rule: str) -> None:
        assert [v.rule for v in _check(module, imported, SYNTHETIC_OPTIMIZERS)] == [rule]

    @pytest.mark.parametrize(
        ("module", "imported"),
        [
            # Parameter preparation reads the world.
            ("aeoz.optimization.alpha.alphaprepare", "aeoz.config.config"),
            (
                "aeoz.optimization.alpha.prepare.alphadevices",
                "aeoz.config.config",
            ),
            (
                "aeoz.optimization.alpha.alphaprepare",
                "aeoz.core.coreabc:get_prediction",
            ),
            (
                "aeoz.optimization.alpha.alphaprepare",
                "aeoz.optimization.optimization:OptimizationCommonSettings",
            ),
            # The settings model defines optimization.<name>.
            (
                "aeoz.optimization.alpha.alphasettings",
                "aeoz.config.configabc",
            ),
            # The optimizer, the package and the preparation itself use the preparation.
            (
                "aeoz.optimization.alpha.alphaoptimizer",
                "aeoz.optimization.alpha.alphaprepare",
            ),
            (
                "aeoz.optimization.alpha",
                "aeoz.optimization.alpha.alphaprepare",
            ),
            (
                "aeoz.optimization.alpha.prepare.alphadevices",
                "aeoz.optimization.alpha.alphaprepare",
            ),
            (
                "aeoz.optimization.alpha.alphaoptimizer",
                "aeoz.optimization.alpha",
            ),
            ("aeoz.optimization.alpha", "aeoz.optimization.alpha.alphaoptimizer"),
            # Generic utilities and the output contract.
            ("aeoz.devices.alpha.battery", "aeoz.utils.datetimeutil"),
            ("aeoz.optimization.alpha.alphasolution", "aeoz.core.emplan"),
            (
                "aeoz.optimization.alpha.alphaconvert",
                "aeoz.optimization.optimization:OptimizationSolution",
            ),
            # Outside code importing the optimizer's package.
            ("aeoz.core.ems", "aeoz.optimization.alpha"),
            ("aeoz.core.ems", "aeoz.optimization.alpha:AlphaOptimizer"),
            # Pydantic where external input arrives.
            ("aeoz.optimization.alpha.alpharequest", "pydantic"),
            ("aeoz.optimization.alpha.alphasettings", "aeoz.core.pydantic"),
            ("aeoz.optimization.alpha.alphaapi", "pydantic"),
            ("aeoz.optimization.alpha.alphaprepare", "pydantic"),
            # Pydantic outside optimizers.
            ("aeoz.core.emplan", "pydantic"),
            # Harmless names from core.coreabc.
            (
                "aeoz.optimization.alpha.alpha",
                "aeoz.core.coreabc:documentation_mode",
            ),
            # Third-party imports.
            ("aeoz.devices.alpha.battery", "numpy"),
        ],
    )
    def test_allows(self, module: str, imported: str) -> None:
        assert list(_check(module, imported, SYNTHETIC_OPTIMIZERS)) == []

    def test_discovers_optimizers(self, tmp_path: Path) -> None:
        """Packages under ``optimization/`` are optimizers, with ``devices/<name>`` if present."""
        package = tmp_path / PACKAGE
        _write(package / "optimization" / "optimization.py")
        _write(package / "optimization" / "alpha" / "__init__.py")
        _write(package / "optimization" / "beta" / "betaoptimizer.py")
        (package / "optimization" / "empty").mkdir()
        _write(package / "devices" / "alpha" / "battery.py")
        assert _discover_optimizers(tmp_path) == {
            "alpha": ("aeoz.optimization.alpha", "aeoz.devices.alpha"),
            "beta": ("aeoz.optimization.beta",),
        }

    def test_module_names_match_case_exactly(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A name differing only in case is no module, as on Windows and macOS file systems."""
        _write(tmp_path / PACKAGE / "optimization" / "alpha" / "alphaoptimizer.py")
        real_is_file, real_is_dir = Path.is_file, Path.is_dir

        def ignore_case(test: Callable[[Path], bool]) -> Callable[[Path], bool]:
            def lookup(path: Path) -> bool:
                if test(path):
                    return True
                parent = path.parent
                return real_is_dir(parent) and any(
                    entry.lower() == path.name.lower() and test(parent / entry)
                    for entry in os.listdir(parent)
                )

            return lookup

        monkeypatch.setattr(Path, "is_file", ignore_case(real_is_file))
        monkeypatch.setattr(Path, "is_dir", ignore_case(real_is_dir))
        assert (tmp_path / PACKAGE / "optimization" / "alpha" / "AlphaOptimizer.py").is_file()
        assert _is_module(f"{PACKAGE}.optimization.alpha.alphaoptimizer", tmp_path)
        assert not _is_module(f"{PACKAGE}.optimization.alpha.AlphaOptimizer", tmp_path)
        assert not _is_module(f"{PACKAGE}.optimization.Alpha.alphaoptimizer", tmp_path)

    def test_recognises_preparation_package(self, tmp_path: Path) -> None:
        """``prepare/`` counts as parameter preparation only as a package."""
        module = "aeoz.optimization.alpha.prepare"
        assert not _is_preparation(module, "alpha", tmp_path)
        _write(tmp_path / PACKAGE / "optimization" / "alpha" / "prepare" / "__init__.py")
        assert _is_preparation(module, "alpha", tmp_path)

    def test_settings_imports_configabc_as_module(self, tmp_path: Path) -> None:
        """``from aeoz.config import configabc`` depends on configabc only."""
        path = tmp_path / "alphasettings.py"
        _write(path, "from aeoz.config import configabc\n")
        module = "aeoz.optimization.alpha.alphasettings"
        imported = list(_imports(path, module))
        assert "aeoz.config" not in imported
        assert [v for i in imported for v in _check(module, i, SYNTHETIC_OPTIMIZERS)] == []

    def test_resolves_relative_imports(self, tmp_path: Path) -> None:
        """A relative import is checked like the absolute one it stands for."""
        path = tmp_path / "alphaconvert.py"
        _write(path, "from ...config import config\n")
        module = "aeoz.optimization.alpha.alphaconvert"
        imported = list(_imports(path, module))
        assert "aeoz.config.config" in imported
        violations = {v for i in imported for v in _check(module, i, SYNTHETIC_OPTIMIZERS)}
        assert violations == {Violation("world-access", module, "aeoz.config.config")}

    @pytest.mark.parametrize(
        "source",
        [
            "from aeoz.core.pydantic import PydanticDateTimeDataFrame\n",
            "from aeoz.devices.devicesabc import ApplianceOperationMode, BatteryOperationMode\n",
            "from aeoz.config.configabc import TimeWindow, TimeWindowSequence\n",
            "from aeoz.optimization.optimization import OptimizationSolution\n",
        ],
    )
    def test_allows_contract_names(self, tmp_path: Path, source: str) -> None:
        """Contract names may be imported from modules that are otherwise banned."""
        path = tmp_path / "alphaconvert.py"
        _write(path, source)
        module = "aeoz.optimization.alpha.alphaconvert"
        imported = list(_imports(path, module))
        assert [v for i in imported for v in _check(module, i, SYNTHETIC_OPTIMIZERS)] == []

    @pytest.mark.parametrize(
        ("module", "source", "rule"),
        [
            (
                "aeoz.optimization.alpha.alphaparameters",
                "from aeoz.config.configabc import TimeWindowSequence\n",
                "world-access",
            ),
            (
                "aeoz.optimization.alpha.devices.alphabattery",
                "from aeoz.devices.devicesabc import BatteryOperationMode\n",
                "world-access",
            ),
            (
                "aeoz.optimization.alpha.alphasimulation",
                "from aeoz.core.pydantic import PydanticDateTimeDataFrame\n",
                "optimizer-pydantic",
            ),
            (
                "aeoz.optimization.alpha.alphaconvert",
                "from aeoz.config.configabc import *\n",
                "world-access",
            ),
            (
                "aeoz.optimization.alpha.alphaconvert",
                "import aeoz.devices.devicesabc as modes\n",
                "world-access",
            ),
        ],
    )
    def test_contract_names_only_in_contract_roles(
        self, tmp_path: Path, module: str, source: str, rule: str
    ) -> None:
        """Parameters and simulation import no contract names; whole modules stay banned."""
        path = tmp_path / "module.py"
        _write(path, source)
        imported = list(_imports(path, module))
        violations = {v for i in imported for v in _check(module, i, SYNTHETIC_OPTIMIZERS)}
        assert {v.rule for v in violations} == {rule}

    @pytest.mark.parametrize(
        ("source", "expected"),
        [
            (
                "from aeoz.core.pydantic import PydanticBaseModel, PydanticDateTimeDataFrame\n",
                Violation(
                    "optimizer-pydantic",
                    "aeoz.optimization.alpha.alphaconvert",
                    "aeoz.core.pydantic",
                ),
            ),
            (
                "from aeoz.devices.devicesabc import BatteryOperationMode, "
                "validate_efficiency_curve\n",
                Violation(
                    "world-access",
                    "aeoz.optimization.alpha.alphaconvert",
                    "aeoz.devices.devicesabc",
                ),
            ),
            (
                "import aeoz.config.configabc\n",
                Violation(
                    "world-access",
                    "aeoz.optimization.alpha.alphaconvert",
                    "aeoz.config.configabc",
                ),
            ),
        ],
    )
    def test_detects_names_beside_contract_names(
        self, tmp_path: Path, source: str, expected: Violation
    ) -> None:
        """Any other name, or the whole module, from such a module is a violation."""
        path = tmp_path / "alphaconvert.py"
        _write(path, source)
        module = "aeoz.optimization.alpha.alphaconvert"
        imported = list(_imports(path, module))
        violations = {v for i in imported for v in _check(module, i, SYNTHETIC_OPTIMIZERS)}
        assert violations == {expected}


class TestPydanticImport:
    """Pydantic is imported only through core.pydantic (ADR 0015)."""

    @pytest.mark.parametrize(
        ("module", "source"),
        [
            ("aeoz.prediction.pvforecast", "from pydantic import Field\n"),
            (
                "aeoz.applications.aeozdash.components.configcard.carditems",
                "from pydantic_core import PydanticUndefined\n",
            ),
            ("aeoz.config.config", "import pydantic_settings\n"),
            ("aeoz.core.dataabc", "from numpydantic import NDArray\n"),
            (
                "aeoz.applications.aeozdash.pages.configuration",
                "from pydantic.fields import FieldInfo\n",
            ),
            ("aeoz.core.emplan", "from pydantic_extra_types.pendulum_dt import Date\n"),
            ("tests.test_presence", "from pydantic import ValidationError\n"),
            ("aeoz.thermal.thermalmodels", "def f():\n    import pydantic\n"),
        ],
    )
    def test_detects_direct_import(self, tmp_path: Path, module: str, source: str) -> None:
        path = tmp_path / "module.py"
        _write(path, source)
        violations = {v for i in _imports(path, module) for v in _check_pydantic_import(module, i)}
        assert {v.rule for v in violations} == {"pydantic-import"}

    @pytest.mark.parametrize(
        ("module", "source"),
        [
            ("aeoz.prediction.pvforecast", "from aeoz.core.pydantic import Field\n"),
            ("tests.test_presence", "from aeoz.core.pydantic import ValidationError\n"),
            ("aeoz.core.pydantic", "from pydantic import BaseModel\n"),
            ("aeoz.utils.datetimeutil", "from pydantic_core import core_schema\n"),
            # A package whose name only starts with "pydantic".
            ("aeoz.core.cache", "import pydanticx\n"),
        ],
    )
    def test_allows(self, tmp_path: Path, module: str, source: str) -> None:
        path = tmp_path / "module.py"
        _write(path, source)
        assert [v for i in _imports(path, module) for v in _check_pydantic_import(module, i)] == []


class TestAeozdashWrappedImport:
    """AEOZdash imports HTML tags from components.html (ADR 0025), Bokeh from components.plot."""

    @pytest.mark.parametrize(
        ("module", "source", "rules"),
        [
            (f"{AEOZDASH_PACKAGE}.pages.plan", "from fasthtml.common import Form\n", ["html"]),
            (f"{AEOZDASH_PACKAGE}.main", "from monsterui.core import FastHTML\n", ["html"]),
            (f"{AEOZDASH_PACKAGE}.pages.plan", "from bokeh.models import Span\n", ["bokeh"]),
            (AEOZDASH_HTML_MODULE, "import bokeh.embed\n", ["bokeh"]),
            (AEOZDASH_HTML_MODULE, "from monsterui.franken import Card\n", []),
            (AEOZDASH_PLOT_MODULE, "from bokeh.plotting import figure\n", []),
            # Outside AEOZdash, and a package whose name only starts with "bokeh".
            ("tests.test_aeozdashplot", "from bokeh.models import Span\n", []),
            (f"{AEOZDASH_PACKAGE}.main", "import bokehx\n", []),
        ],
    )
    def test_checks_imports(
        self, tmp_path: Path, module: str, source: str, rules: list[str]
    ) -> None:
        path = tmp_path / "module.py"
        _write(path, source)
        found = [v for i in _imports(path, module) for v in _check_wrapped_import(module, i)]
        assert [v.rule for v in found] == [f"aeozdash-{rule}-import" for rule in rules]


class TestAeozdashRoutes:
    """A page adds its own routes, main those of the shell (ADR 0029)."""

    @pytest.mark.parametrize(
        ("module", "source", "found"),
        [
            # main adds the shell, a page route there is a violation
            ("main", '@app.get("/aeozdash/footer")\ndef f(): ...\n', []),
            ("main", '@app.get("/aeozdash/plan")\ndef f(): ...\n', ["/aeozdash/plan"]),
            # a page adds its routes in register_routes, below its own path
            (
                "pages.plan",
                'def register_routes(app, services):\n    @app.post("/aeozdash/plan")\n'
                "    def f(): ...\n",
                [],
            ),
            (
                "pages.adminrunlogs",
                "def register_routes(app, services):\n"
                '    app.add_route(Route("/aeozdash/run-logs", f, methods=["POST"]))\n',
                [],
            ),
            # a page that is a package registers in its page module
            (
                "pages.wizard.page",
                'def register_routes(app, services):\n    @app.get("/aeozdash/wizard")\n'
                "    def f(): ...\n",
                [],
            ),
            ("pages.plan", '@app.get("/aeozdash/plan")\ndef f(): ...\n', ["/aeozdash/plan"]),
            (
                "pages.plan",
                'def register_routes(app, services):\n    @app.get("/aeozdash/wizard")\n'
                "    def f(): ...\n",
                ["/aeozdash/wizard"],
            ),
            # a component adds no route
            ("components.footer", 'app.get("/x")\n', ["/x"]),
        ],
    )
    def test_checks_routes(
        self, tmp_path: Path, module: str, source: str, found: list[str]
    ) -> None:
        path = tmp_path / "module.py"
        _write(path, source)
        violations = _check_aeozdash_routes(f"{AEOZDASH_PACKAGE}.{module}", path)
        assert [v.imported for v in violations] == found


class TestAeozdashState:
    """AEOZdash functions write no module state (ADR 0020)."""

    @pytest.mark.parametrize(
        ("source", "written"),
        [
            # The solution_color cache of plan.py before ADR 0020.
            ("cache = {}\ndef f(col):\n    cache[col] = 'red'\n", ["cache"]),
            ("seen = set()\ndef f(key):\n    seen.discard(key)\n", ["seen"]),
            ("latest = {}\nasync def f(key):\n    latest.update({key: 1})\n", ["latest"]),
            ("state = None\ndef f():\n    global state\n    state = 1\n", ["state"]),
            ("state = None\ndef f():\n    state.value = 1\n", ["state"]),
            ("cache = {}\ndef f(key):\n    del cache[key]\n", ["cache"]),
            ("counts = {}\ndef f(key):\n    counts[key] += 1\n", ["counts"]),
            ("cache = {}\ndef f():\n    def g(key):\n        cache[key] = 1\n", ["cache"]),
        ],
    )
    def test_detects_write(self, tmp_path: Path, source: str, written: list[str]) -> None:
        path = tmp_path / "plan.py"
        _write(path, source)
        assert list(_module_state_writes(path)) == written

    @pytest.mark.parametrize(
        "source",
        [
            "COLORS = {'a': 'red'}\ndef f(key):\n    return COLORS.get(key)\n",
            "cache = {}\ndef f(cache):\n    cache['a'] = 1\n",
            "cache = {}\ndef f():\n    cache = {}\n    cache['a'] = 1\n",
            "def f():\n    values = []\n    values.append(1)\n",
            "items = []\nitems.append(1)\n",
        ],
    )
    def test_allows(self, tmp_path: Path, source: str) -> None:
        """Reads, parameters, locals and writes at import time are no module state."""
        path = tmp_path / "plan.py"
        _write(path, source)
        assert list(_module_state_writes(path)) == []

    def test_other_packages_are_not_checked(self, tmp_path: Path) -> None:
        path = tmp_path / "cache.py"
        _write(path, "cache = {}\ndef f(key):\n    cache[key] = 1\n")
        assert list(_check_aeozdash_state("aeoz.core.cache", path)) == []
        assert [
            v.imported for v in _check_aeozdash_state(f"{AEOZDASH_PACKAGE}.pages.plan", path)
        ] == ["cache"]

    def test_allowed_state_still_occurs(self) -> None:
        """An entry of AEOZDASH_STATE_ALLOWED that no function writes any more is removed."""
        written = {
            (_module_name(path), name)
            for path in sorted((SRC_DIR / PACKAGE / "applications" / "aeozdash").rglob("*.py"))
            for name in _module_state_writes(path)
        }
        assert set(AEOZDASH_STATE_ALLOWED) <= written, set(AEOZDASH_STATE_ALLOWED) - written


class TestHostTimezone:
    """Source code does not take the host's time zone (timezones skill)."""

    @pytest.mark.parametrize(
        ("source", "functions"),
        [
            ("def f():\n    return to_datetime()\n", ["f"]),
            ("def f():\n    return to_datetime(as_string=True)\n", ["f"]),
            ("class A:\n    def f(self):\n        return datetimeutil.to_timezone()\n", ["A.f"]),
            ("STARTED = to_datetime()\n", ["<module>"]),
            (
                "def f():\n    return to_timezone(as_string=True), to_timezone(None, None, True), "
                "to_datetime(None, False), to_datetime(in_timezone=None)\n",
                ["f", "f", "f", "f"],
            ),
            ("def f():\n    def g():\n        return to_datetime()\n", ["f.g"]),
        ],
    )
    def test_detects(self, tmp_path: Path, source: str, functions: list[str]) -> None:
        path = tmp_path / "module.py"
        _write(path, source)
        assert list(_host_timezone_calls(path)) == functions

    @pytest.mark.parametrize(
        "source",
        [
            "def f():\n    return to_datetime(in_timezone='UTC')\n",
            "def f(zone):\n    return to_datetime(as_string=True, in_timezone=zone)\n",
            "def f(value):\n    return to_datetime(value)\n",
            "def f():\n    return to_timezone(location=(48.0, 8.0))\n",
            "def f(options):\n    return to_datetime(**options)\n",
            "def f(sample):\n    return to_timezone(date_time=sample, as_string=True)\n",
        ],
    )
    def test_allows(self, tmp_path: Path, source: str) -> None:
        """A zone, input or keyword arguments the check cannot see choose the zone."""
        path = tmp_path / "module.py"
        _write(path, source)
        assert list(_host_timezone_calls(path)) == []

    def test_datetimeutil_is_exempt(self, tmp_path: Path) -> None:
        path = tmp_path / "datetimeutil.py"
        _write(path, "def now():\n    return to_datetime()\n")
        assert list(_check_host_timezone(HOST_TIMEZONE_EXEMPT, path)) == []
        assert [v.rule for v in _check_host_timezone("aeoz.core.cache", path)] == ["host-timezone"]


class TestTestSize:
    """Test functions have one parametrize (testing skill)."""

    PARAMETRIZE = "@pytest.mark.parametrize"

    def _violations(self, tmp_path: Path, source: str) -> list[tuple[str, str]]:
        path = tmp_path / "test_module.py"
        _write(path, source)
        return [(v.rule, v.imported) for v in _check_test_size("tests.test_module", path)]

    @pytest.mark.parametrize(
        ("source", "expected"),
        [
            (
                f"{PARAMETRIZE}('a', [1, 2])\n{PARAMETRIZE}('b', [1, 2])\ndef test_f(a, b):\n"
                "    pass\n",
                [("stacked-parametrize", "test_f")],
            ),
            (
                f"class TestA:\n    {PARAMETRIZE}('a', list(range(9)))\n"
                f"    {PARAMETRIZE}('b', [1])\n    def test_f(self, a, b):\n        pass\n",
                [("stacked-parametrize", "TestA.test_f")],
            ),
            (
                f"{PARAMETRIZE}(argnames='a', argvalues=tuple('abcdefghi'))\n"
                f"{PARAMETRIZE}('b', [1, 2, 3])\ndef test_f(a, b):\n    pass\n",
                [("stacked-parametrize", "test_f")],
            ),
            (
                f"{PARAMETRIZE}('a', [1, 2, 3])\n{PARAMETRIZE}('b', [1, 2, 3])\n"
                "def test_f(a, b):\n    pass\n",
                [("stacked-parametrize", "test_f")],
            ),
        ],
    )
    def test_detects(self, tmp_path: Path, source: str, expected: list[tuple[str, str]]) -> None:
        assert self._violations(tmp_path, source) == expected

    @pytest.mark.parametrize(
        "source",
        [
            f"{PARAMETRIZE}('a', [1, 2, 3, 4, 5, 6, 7, 8, 9])\ndef test_f(a):\n    pass\n",
            "@pytest.fixture(params=[1, 2, 3, 4, 5, 6, 7, 8, 9])\ndef value(request):\n"
            "    return request.param\n",
        ],
    )
    def test_allows(self, tmp_path: Path, source: str) -> None:
        """One parametrize of any size, fixtures (check_test_budget.py counts the variants)."""
        assert self._violations(tmp_path, source) == []
