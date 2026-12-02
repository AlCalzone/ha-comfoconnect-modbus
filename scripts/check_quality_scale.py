"""Check quality_scale.yaml of the integration.

hassfest validates this file only for core integrations. This script applies
the same schema, plus checks that a rule marked done has what it needs in the
repository. It also checks that the tier in manifest.json has every rule up to
it done or exempt. Run it from the repository root:

    python scripts/check_quality_scale.py
"""

import json
from pathlib import Path
import re
import sys
from typing import Any

from homeassistant.util.yaml import load_yaml_dict

ROOT = Path(__file__).resolve().parent.parent
INTEGRATION = ROOT / "custom_components" / "comfoconnect_modbus"
QUALITY_SCALE = INTEGRATION / "quality_scale.yaml"

# `TIERS` copies the rules of ALL_RULES from script/hassfest/quality_scale.py
# in Home Assistant core at 2026.11.0, by tier
TIERS: dict[str, tuple[str, ...]] = {
    "bronze": (
        "action-setup",
        "appropriate-polling",
        "brands",
        "common-modules",
        "config-flow",
        "config-flow-test-coverage",
        "dependency-transparency",
        "docs-actions",
        "docs-conditions",
        "docs-high-level-description",
        "docs-installation-instructions",
        "docs-removal-instructions",
        "docs-triggers",
        "entity-event-setup",
        "entity-unique-id",
        "has-entity-name",
        "runtime-data",
        "test-before-configure",
        "test-before-setup",
        "unique-config-entry",
    ),
    "silver": (
        "action-exceptions",
        "config-entry-unloading",
        "docs-configuration-parameters",
        "docs-installation-parameters",
        "entity-unavailable",
        "integration-owner",
        "log-when-unavailable",
        "parallel-updates",
        "reauthentication-flow",
        "test-coverage",
    ),
    "gold": (
        "devices",
        "diagnostics",
        "discovery",
        "discovery-update-info",
        "docs-data-update",
        "docs-examples",
        "docs-known-limitations",
        "docs-supported-devices",
        "docs-supported-functions",
        "docs-troubleshooting",
        "docs-use-cases",
        "dynamic-devices",
        "entity-category",
        "entity-device-class",
        "entity-disabled-by-default",
        "entity-translations",
        "exception-translations",
        "icon-translations",
        "reconfiguration-flow",
        "repair-issues",
        "stale-devices",
    ),
    "platinum": (
        "async-dependency",
        "inject-websession",
        "strict-typing",
    ),
}
RULES = tuple(rule for rules in TIERS.values() for rule in rules)
DISCOVERY_KEYS = ("bluetooth", "dhcp", "mqtt", "ssdp", "usb", "zeroconf")


def _source(name: str) -> str:
    path = INTEGRATION / name
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _status(value: Any) -> tuple[str | None, str | None]:
    """Return the status and comment of a rule entry, or None for a bad entry."""
    if isinstance(value, str):
        return value, None
    if isinstance(value, dict) and set(value) == {"status", "comment"}:
        status, comment = value["status"], value["comment"]
        if isinstance(status, str) and isinstance(comment, str) and comment:
            return status, comment
    return None, None


def check_schema(rules: dict[str, Any]) -> list[str]:
    """Check the rule names, statuses and comments like hassfest does."""
    errors = [f"missing rule {name}" for name in RULES if name not in rules]
    errors += [f"unknown rule {name}" for name in rules if name not in RULES]
    for name, value in rules.items():
        status, comment = _status(value)
        if status not in {"done", "todo", "exempt"}:
            errors.append(f"{name}: status must be done, todo or exempt")
        elif status == "exempt" and comment is None:
            errors.append(f"{name}: exempt needs a comment")
    return errors


def check_done(done: set[str]) -> list[str]:
    """Check that the repository has what each rule marked done needs."""
    manifest = json.loads(_source("manifest.json"))
    config_flow = _source("config_flow.py")
    checks = {
        "brands": (INTEGRATION / "brand" / "icon.png").is_file(),
        "config-flow": manifest.get("config_flow") is True and bool(config_flow),
        "dependency-transparency": all(
            re.fullmatch(r"[A-Za-z0-9_.\[\]-]+==[^=]+", requirement)
            for requirement in manifest.get("requirements", [])
        ),
        "diagnostics": bool(_source("diagnostics.py")),
        "discovery": any(key in manifest for key in DISCOVERY_KEYS),
        "icon-translations": bool(_source("icons.json")),
        "integration-owner": bool(manifest.get("codeowners")),
        "reconfiguration-flow": "async_step_reconfigure" in config_flow,
        "runtime-data": "runtime_data" in _source("__init__.py"),
        "strict-typing": re.search(
            r"^strict = true$",
            (ROOT / "mypy.ini").read_text(encoding="utf-8"),
            re.MULTILINE,
        )
        is not None,
    }
    return [
        f"{name} is done, but the repository does not have what it needs"
        for name, passed in checks.items()
        if name in done and not passed
    ]


def check_tier(rules: dict[str, Any]) -> list[str]:
    """Check that the tier in manifest.json has every rule up to it done or exempt."""
    tier = json.loads(_source("manifest.json")).get("quality_scale")
    if tier is None:
        return []
    if tier not in TIERS:
        return [f"manifest.json claims unknown tier {tier}"]
    names = list(TIERS)
    required = [rule for name in names[: names.index(tier) + 1] for rule in TIERS[name]]
    return [
        f"manifest.json claims {tier}, but {rule} is neither done nor exempt"
        for rule in required
        if rule in rules and _status(rules[rule])[0] not in {"done", "exempt"}
    ]


def main() -> int:
    """Run every check and print the problems."""
    data = load_yaml_dict(QUALITY_SCALE)
    rules = data.get("rules")
    if not isinstance(rules, dict) or set(data) != {"rules"}:
        print("quality_scale.yaml must hold one top-level key, rules")
        return 1
    errors = check_schema(rules)
    done = {name for name, value in rules.items() if _status(value)[0] == "done"}
    errors += check_done(done)
    errors += check_tier(rules)
    for error in errors:
        print(f"quality_scale.yaml: {error}")
    if errors:
        return 1
    print(f"quality_scale.yaml is valid: {len(done)} of {len(RULES)} rules done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
