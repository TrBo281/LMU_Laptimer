from __future__ import annotations

import json

from lmu_bridge.setupio import (
    export_setup_text,
    flatten_json,
    import_setup_file,
    import_setup_text,
)
from lmu_bridge.setups import Setup, parse_values


def test_nested_lmu_json_is_flattened() -> None:
    payload = {
        "VehicleSettings": {
            "Aero": {"RearWing": 3, "FrontWing": 2.5},
            "TyresPressure": [200, 201, 198, 199],
            "Enabled": True,
        }
    }
    data = import_setup_text(
        json.dumps(payload),
        car="Ferrari 499P",
        track="Circuit de la Sarthe",
        filename="low drag.svm",
    )

    assert data.name == "low drag"
    assert data.car == "Ferrari 499P"
    assert data.values["VehicleSettings/Aero/RearWing"] == "3"
    assert data.values["VehicleSettings/Aero/FrontWing"] == "2.5"
    assert data.values["VehicleSettings/TyresPressure"] == "200, 201, 198, 199"
    assert data.values["VehicleSettings/Enabled"] == "true"


def test_flat_values_json_keeps_metadata() -> None:
    raw = json.dumps(
        {
            "name": "Quali",
            "car": "Ferrari 499P",
            "track": "Monza",
            "values": {"Heckflügel": 4, "Sturz VR": -1.8},
        }
    )
    data = import_setup_text(raw)

    assert data.name == "Quali"
    assert data.car == "Ferrari 499P"
    assert data.track == "Monza"
    assert data.values == {"Heckflügel": "4", "Sturz VR": "-1.8"}


def test_text_import_uses_filename_as_fallback_name() -> None:
    data = import_setup_text("Heckflügel=3\nDruck=200\n", filename="Spa Regen.setup")

    assert data.name == "Spa Regen"
    assert data.values == {"Heckflügel": "3", "Druck": "200"}


def test_import_setup_file_handles_bom(tmp_path) -> None:
    path = tmp_path / "rig.svm"
    path.write_text('{"Aero": {"Wing": 2}}', encoding="utf-8-sig")

    data = import_setup_file(path, car="BMW")

    assert data.name == "rig"
    assert data.car == "BMW"
    assert data.values["Aero/Wing"] == "2"


def test_export_roundtrip_is_sorted() -> None:
    setup = Setup(id="x", name="A", values={"b": "2", "A": "1"})
    text = export_setup_text(setup)

    assert text == "A=1\nb=2"
    assert parse_values(text) == setup.values


def test_flatten_json_keeps_empty_prefix_out() -> None:
    assert flatten_json({"a": {"b": 1}}) == {"a/b": "1"}
    assert flatten_json({"a": [{"b": 1}, {"b": 2}]}) == {"a/0/b": "1", "a/1/b": "2"}
