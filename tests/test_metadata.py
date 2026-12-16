"""Keep translated action fields and UI selectors consistent with service definitions."""

import json
from pathlib import Path

import yaml
from homeassistant.helpers import selector


def test_metadata_and_action_selectors():
    component = Path(__file__).parents[1] / "custom_components" / "roborock_routines"
    strings = json.loads((component / "strings.json").read_text())
    assert strings == json.loads((component / "translations/en.json").read_text())
    services = yaml.safe_load((component / "services.yaml").read_text())
    assert set(services) == set(strings["services"])
    for name, service in services.items():
        assert set(service["fields"]) == set(strings["services"][name]["fields"])
        for field in service["fields"].values():
            selector.validate_selector(field["selector"])
