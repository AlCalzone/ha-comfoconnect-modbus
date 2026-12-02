# Contributing

Bug reports, fixes and new features are welcome. Open an [issue](../../issues/new/choose) first for anything bigger than a small fix.

The integration lives in `custom_components/comfoconnect_modbus` and its tests in `tests/comfoconnect_modbus`. It talks to the gateway through the [comfoconnect-pro-modbus](https://github.com/AlCalzone/comfoconnect-pro-modbus) library, so fix register handling there.

Changes are held to the review standard of Home Assistant core. Read [docs/review-checklist.md](docs/review-checklist.md) before you open a pull request, and update `custom_components/comfoconnect_modbus/quality_scale.yaml` when a change completes a rule. Mark a rule `done` only once the code and the tests fully cover it.

## Setup

You need Python 3.14. Create a virtual environment and install the requirements:

```bash
python3.14 -m venv .venv
source .venv/bin/activate
scripts/setup
```

The dev container in `.devcontainer.json` runs `scripts/setup` for you.

## Run the tests

```bash
python3 -m pytest --cov=custom_components.comfoconnect_modbus --cov-report=term-missing --cov-fail-under=100
```

CI requires 100 % coverage of the integration. It runs the tests twice:

- against the minimum Home Assistant version in `hacs.json`, with `requirements_test_min.txt`;
- against the latest release, with `requirements_test.txt`.

To try the minimum version locally, install `requirements_test_min.txt` into a second virtual environment.

After a change to an entity or a device, update the snapshots and review the diff:

```bash
python3 -m pytest --snapshot-update
```

## Lint

```bash
scripts/lint
```

It formats and fixes the code with ruff, then runs:

- `mypy custom_components scripts` in strict mode;
- `scripts/check_translations.py`, which checks that `translations/en.json` has a string for every translation key the code uses, and no others;
- `scripts/check_quality_scale.py`, which checks `quality_scale.yaml` against the rules of Home Assistant's quality scale.

There is no `strings.json`. Edit `translations/en.json` directly and write every string in full, because custom integrations can't use `[%key:...%]` references.

## Run Home Assistant

```bash
scripts/develop
```

It starts Home Assistant on port 8123 with a configuration in `config/` and the integration loaded from this repository.

## Pull requests

Keep one feature per pull request, and put a dependency bump in its own pull request. CI runs hassfest, the HACS validation, the tests, ruff, mypy and both check scripts. All of them have to pass.

## License

By contributing, you agree that your contributions are licensed under the [Apache License 2.0](LICENSE).
