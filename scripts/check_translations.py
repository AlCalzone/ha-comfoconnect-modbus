"""Check that translations/en.json matches the translation keys the code uses.

hassfest checks the structure of en.json. This script checks its content
against the code, in both directions: every key the code uses has a string,
and every string belongs to a key the code uses. It also checks that every
other translation has exactly the keys of en.json, with the same placeholders
in each string. Run it from the repository root with Home Assistant installed:

    python scripts/check_translations.py
"""

import ast
from collections.abc import Iterator
import importlib
import inspect
import json
from pathlib import Path
import pkgutil
import string
import sys
from types import ModuleType
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigFlow
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.selector import SelectSelector

ROOT = Path(__file__).resolve().parent.parent
DOMAIN = "comfoconnect_modbus"
PACKAGE = f"custom_components.{DOMAIN}"
INTEGRATION = ROOT / "custom_components" / DOMAIN
TRANSLATIONS = INTEGRATION / "translations"
EN_JSON = TRANSLATIONS / "en.json"

# The scanned categories. A key under one of them that the code does not use
# is reported as unused.
CHECKED_CATEGORIES = ("config", "device", "entity", "exceptions", "selector")
# `DISCOVERY_STEPS` lists the config flow steps that discovery starts
DISCOVERY_STEPS = {"bluetooth", "dhcp", "mqtt", "ssdp", "usb", "zeroconf"}

# Make custom_components importable as a namespace package
sys.path.insert(0, str(ROOT))


class Checker:
    """Collect the used keys and the problems found."""

    def __init__(self, strings: dict[str, Any]) -> None:
        """Initialize the checker with the parsed en.json."""
        self.strings = strings
        self.used: set[str] = set()
        self.errors: list[str] = []

    def lookup(self, key: str) -> Any:
        """Return the value at the dotted ``key``, or None."""
        node: Any = self.strings
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                return None
            node = node[part]
        return node

    def require(
        self, key: str, placeholders: set[str] | None = None, *, where: str
    ) -> None:
        """Mark ``key`` as used and report it if it has no string."""
        self.used.add(key)
        value = self.lookup(key)
        if not isinstance(value, str):
            self.errors.append(f"{where}: no string for {key}")
            return
        if placeholders is not None and (found := _placeholders(value)) != placeholders:
            self.errors.append(
                f"{where}: {key} has placeholders {sorted(found)},"
                f" the code passes {sorted(placeholders)}"
            )

    def require_group(self, key: str, names: set[str], *, where: str) -> None:
        """Require a string for each of ``names`` under ``key``, and no others."""
        group = self.lookup(key)
        present = set(group) if isinstance(group, dict) else set()
        for name in sorted(names - present):
            self.errors.append(f"{where}: no string for {key}.{name}")
        for name in sorted(present - names):
            self.errors.append(f"{where}: {key}.{name} is not used")
        # Mark the extra names too, so report_unused skips them
        self.used.update(f"{key}.{name}" for name in names | present)

    def report_unused(self) -> None:
        """Report every string under the checked categories that is not used."""
        for key in _strings(self.strings):
            if not key.startswith(CHECKED_CATEGORIES):
                continue
            if not any(key == used or key.startswith(f"{used}.") for used in self.used):
                self.errors.append(f"en.json: {key} is not used")


def _placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def _strings(node: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Map each dotted leaf key of ``node`` to its value."""
    leaves: dict[str, Any] = {}
    for name, value in node.items():
        key = f"{prefix}{name}"
        if isinstance(value, dict):
            leaves.update(_strings(value, f"{key}."))
        else:
            leaves[key] = value
    return leaves


def _structure_errors(node: dict[str, Any], where: str, prefix: str = "") -> list[str]:
    """Report keys with a dot and empty objects, which flattening would hide."""
    errors: list[str] = []
    for name, value in node.items():
        key = f"{prefix}{name}"
        if "." in name:
            errors.append(f"{where}: {key} must be nested, not a dotted key")
        if isinstance(value, dict):
            if not value:
                errors.append(f"{where}: {key} is an empty object")
            errors.extend(_structure_errors(value, where, f"{key}."))
    return errors


def check_other_languages(english: dict[str, Any]) -> list[str]:
    """Check that each other translation matches the keys and placeholders of en.json."""
    errors: list[str] = []
    expected = _strings(english)
    for path in sorted(TRANSLATIONS.glob("*.json")):
        if path == EN_JSON:
            continue
        where = path.name
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as err:
            errors.append(f"{where}: invalid JSON: {err}")
            continue
        if not isinstance(data, dict):
            errors.append(f"{where}: must be a JSON object")
            continue
        if structure_errors := _structure_errors(data, where):
            errors.extend(structure_errors)
            continue
        found = _strings(data)
        errors.extend(
            f"{where}: no string for {key}"
            for key in sorted(expected.keys() - found.keys())
        )
        errors.extend(
            f"{where}: {key} is not in en.json"
            for key in sorted(found.keys() - expected.keys())
        )
        for key in sorted(expected.keys() & found.keys()):
            value = found[key]
            if not isinstance(value, str) or not value:
                errors.append(f"{where}: {key} must be a non-empty string")
                continue
            try:
                placeholders = _placeholders(value)
            except ValueError:
                errors.append(f"{where}: {key} has unbalanced braces")
                continue
            if placeholders != (wanted := _placeholders(expected[key])):
                errors.append(
                    f"{where}: {key} has placeholders {sorted(placeholders)},"
                    f" en.json has {sorted(wanted)}"
                )
    return errors


def _modules() -> Iterator[ModuleType]:
    package = importlib.import_module(PACKAGE)
    yield package
    for info in pkgutil.iter_modules(package.__path__):
        yield importlib.import_module(f"{PACKAGE}.{info.name}")


def _descriptions(module: ModuleType) -> Iterator[EntityDescription]:
    for value in vars(module).values():
        if isinstance(value, EntityDescription):
            yield value
        elif isinstance(value, (tuple, list)):
            yield from (item for item in value if isinstance(item, EntityDescription))


def check_entities(checker: Checker, module: ModuleType) -> None:
    """Check the entity descriptions defined in a platform module."""
    platform = module.__name__.rpartition(".")[2]
    for description in _descriptions(module):
        where = f"{platform} {description.key}"
        if description.translation_key is None:
            if getattr(description, "device_class", None) is None:
                checker.errors.append(f"{where}: no translation key or device class")
            continue
        key = f"entity.{platform}.{description.translation_key}"
        # An entity with `name=None` takes the device name, so it has no
        # name string
        if description.name is not None:
            checker.require(
                f"{key}.name",
                set(description.translation_placeholders or {}),
                where=where,
            )
        options = getattr(description, "options", None)
        if (
            platform == "select"
            or getattr(description, "device_class", None) is SensorDeviceClass.ENUM
        ):
            checker.require_group(f"{key}.state", set(options or ()), where=where)
        if preset_modes := getattr(module, "PRESET_MODES", None):
            checker.require_group(
                f"{key}.state_attributes.preset_mode.state",
                set(preset_modes),
                where=where,
            )


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((kw.value for kw in call.keywords if kw.arg == name), None)


def _string(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _literal_keys(node: ast.expr | None) -> set[str]:
    if not isinstance(node, ast.Dict):
        return set()
    return {
        key.value
        for key in node.keys
        if isinstance(key, ast.Constant) and isinstance(key.value, str)
    }


def _call_name(call: ast.Call) -> str:
    func = call.func
    if isinstance(func, ast.Attribute):
        return func.attr
    return func.id if isinstance(func, ast.Name) else ""


def check_source(checker: Checker, path: Path) -> None:
    """Check device, exception and config flow keys written as literals."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    where = path.name
    # The config flow returns each error together with its placeholders,
    # as in `return {"base": "no_ventilation_unit"}, {"state": ...}`
    error_placeholders: dict[int, set[str]] = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Tuple)
            and len(node.elts) == 2
            and isinstance(error_dict := node.elts[0], ast.Dict)
            and isinstance(placeholder_dict := node.elts[1], ast.Dict)
        ):
            error_placeholders[id(error_dict)] = _literal_keys(placeholder_dict)
    for node in ast.walk(tree):
        # `self.context["title_placeholders"] = {...}` fills the flow title
        if (
            isinstance(node, ast.Assign)
            and isinstance(target := node.targets[0], ast.Subscript)
            and _string(target.slice) == "title_placeholders"
        ):
            checker.require("config.flow_title", _literal_keys(node.value), where=where)
        if isinstance(node, ast.Dict) and path.name == "config_flow.py":
            for key, value in zip(node.keys, node.values, strict=True):
                if _string(key) == "base" and (error := _string(value)):
                    checker.require(
                        f"config.error.{error}",
                        error_placeholders.get(id(node)),
                        where=where,
                    )
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node)
        if name in {"_async_abort_entries_match", "_abort_if_unique_id_configured"}:
            checker.require("config.abort.already_configured", where=where)
        if name == "async_update_reload_and_abort":
            # Without `reason`, a reconfigure flow aborts with reconfigure_successful
            done_reason = _string(_keyword(node, "reason")) or "reconfigure_successful"
            checker.require(f"config.abort.{done_reason}", where=where)
        if name == "_abort_if_unique_id_mismatch":
            mismatch = _string(_keyword(node, "reason")) or "unique_id_mismatch"
            checker.require(f"config.abort.{mismatch}", where=where)
        if name == "AbortFlow" and node.args and (reason := _string(node.args[0])):
            checker.require(f"config.abort.{reason}", where=where)
        if name == "async_abort" and (reason := _string(_keyword(node, "reason"))):
            checker.require(f"config.abort.{reason}", where=where)
        if not (translation_key := _string(_keyword(node, "translation_key"))):
            continue
        placeholders = _literal_keys(_keyword(node, "translation_placeholders"))
        if name.endswith("DeviceInfo"):
            checker.require(f"device.{translation_key}.name", placeholders, where=where)
        elif _keyword(node, "translation_domain") is not None:
            checker.require(
                f"exceptions.{translation_key}.message",
                placeholders,
                where=where,
            )


def check_config_flow(checker: Checker, module: ModuleType) -> None:
    """Check the config flow steps, their fields, menus and selectors."""
    flows = [
        value
        for value in vars(module).values()
        if inspect.isclass(value)
        and issubclass(value, ConfigFlow)
        and value is not ConfigFlow
    ]
    for flow in flows:
        steps = {
            name.removeprefix("async_step_")
            for name in dir(flow)
            if name.startswith("async_step_") and name in vars(flow)
        }
        # A discovery step only hands over to a step with its own strings
        for step in steps - DISCOVERY_STEPS:
            # A reconfigure step reuses the schema of the setup step it mirrors
            schema_step = step.removeprefix("reconfigure_")
            schema = getattr(module, f"STEP_{schema_step.upper()}_DATA_SCHEMA", None)
            key = f"config.step.{step}"
            if checker.lookup(key) is None:
                checker.errors.append(f"config flow: no strings for {key}")
                continue
            checker.used.update({f"{key}.title", f"{key}.description"})
            if (menu := checker.lookup(f"{key}.menu_options")) is not None:
                checker.require_group(
                    f"{key}.menu_options", set(menu) & steps, where="config flow"
                )
            if schema is None:
                continue
            fields = {str(marker) for marker in schema.schema}
            for group in ("data", "data_description"):
                checker.require_group(f"{key}.{group}", fields, where="config flow")
            for validator in schema.schema.values():
                check_selector(checker, validator)


def check_selector(checker: Checker, validator: Any) -> None:
    """Check the options of a translated select selector inside ``validator``."""
    validators = getattr(validator, "validators", None)
    if validators is not None:
        for inner in validators:
            check_selector(checker, inner)
        return
    if not isinstance(validator, SelectSelector):
        return
    if (translation_key := validator.config.get("translation_key")) is None:
        return
    options = {
        option if isinstance(option, str) else option["value"]
        for option in validator.config["options"]
    }
    checker.require_group(
        f"selector.{translation_key}.options", options, where="selector"
    )


def main() -> int:
    """Run every check and print the problems."""
    text = EN_JSON.read_text(encoding="utf-8")
    checker = Checker(json.loads(text))
    if "[%key:" in text:
        checker.errors.append("en.json: holds a [%key:...%] reference")
    for module in _modules():
        check_entities(checker, module)
        if module.__name__.endswith(".config_flow"):
            check_config_flow(checker, module)
    for path in sorted(INTEGRATION.glob("*.py")):
        check_source(checker, path)
    checker.report_unused()
    checker.errors += check_other_languages(checker.strings)
    for error in checker.errors:
        print(error)
    if checker.errors:
        return 1
    print(f"en.json matches the code: {len(checker.used)} keys used")
    if others := sorted(p.name for p in TRANSLATIONS.glob("*.json") if p != EN_JSON):
        print(f"{', '.join(others)} match en.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
