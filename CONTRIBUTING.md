# Contributing

## Set up

You need [uv](https://docs.astral.sh/uv/).

```shell
uv venv --python 3.14
uv pip install -r requirements_test.txt
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/python -m pytest
```

The tests run in an in-memory Home Assistant. They never talk to a real device.

## Where things are

| File | Role |
|---|---|
| `regulation.py` | Computes the wanted settings. Pure Python, no Home Assistant import. |
| `sender.py` | Translates the settings to what the unit supports, and sends them. |
| `climate.py` | The thermostat: user requests, room sensor, timing, restore. |
| `config_flow.py` | Setup, reconfiguration and options. |

## Rules to keep

- **Never turn a unit on without a user request.** `test_climate.py` covers this.
- Keep commands rare: on infrared units, each one makes a beep.
- Change `regulation.py` with the closed-loop simulations of `test_regulation.py` passing.
- Keep `strings.json` and `translations/en.json` identical, and update `fr.json`.
