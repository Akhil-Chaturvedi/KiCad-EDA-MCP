"""
Subcircuit template data — embedded as Python constants so they ship with
the pip package and are accessible to the LLM via the kicad://subcircuit-templates
MCP resource.

Each template defines a common circuit topology with overridable default values,
component list, and net connections. The LLM reads these via the MCP resource
and instantiates them using kicad_schematic_edit operations.
"""

from __future__ import annotations

SUBCIRCUIT_TEMPLATES: dict[str, dict] = {
    "voltage_divider": {
        "name": "voltage_divider",
        "description": "Two-resistor voltage divider. Vout = Vin * R2/(R1+R2).",
        "category": "passive",
        "components": [
            {"ref": "R1", "lib_id": "Device:R", "value": "10k", "footprint": "Resistor_SMD:R_0805_2012Metric"},
            {"ref": "R2", "lib_id": "Device:R", "value": "10k", "footprint": "Resistor_SMD:R_0805_2012Metric"},
        ],
        "nets": {
            "VIN": [["R1", "1"]],
            "VOUT": [["R1", "2"], ["R2", "1"]],
            "GND": [["R2", "2"]],
        },
        "parameters": {
            "vin": "Input voltage (default: 5V)",
            "vout": "Output voltage (default: 2.5V)",
            "r1": "Top resistor (default: 10k)",
            "r2": "Bottom resistor (default: 10k)",
        },
        "formula": "Vout = Vin * R2 / (R1 + R2)",
    },
    "rc_lowpass": {
        "name": "rc_lowpass",
        "description": "Single-pole RC low-pass filter. Cutoff freq = 1/(2*pi*R*C).",
        "category": "filter",
        "components": [
            {"ref": "R1", "lib_id": "Device:R", "value": "1k", "footprint": "Resistor_SMD:R_0805_2012Metric"},
            {"ref": "C1", "lib_id": "Device:C", "value": "100nF", "footprint": "Capacitor_SMD:C_0805_2012Metric"},
        ],
        "nets": {
            "VIN": [["R1", "1"]],
            "VOUT": [["R1", "2"], ["C1", "1"]],
            "GND": [["C1", "2"]],
        },
        "parameters": {
            "r": "Resistance (default: 1k)",
            "c": "Capacitance (default: 100nF)",
            "fc": "Cutoff frequency (default: 1.59 kHz)",
        },
        "formula": "fc = 1 / (2 * pi * R * C)",
    },
    "rc_highpass": {
        "name": "rc_highpass",
        "description": "Single-pole RC high-pass filter. Cutoff freq = 1/(2*pi*R*C).",
        "category": "filter",
        "components": [
            {"ref": "C1", "lib_id": "Device:C", "value": "100nF", "footprint": "Capacitor_SMD:C_0805_2012Metric"},
            {"ref": "R1", "lib_id": "Device:R", "value": "1k", "footprint": "Resistor_SMD:R_0805_2012Metric"},
        ],
        "nets": {
            "VIN": [["C1", "1"]],
            "VOUT": [["C1", "2"], ["R1", "1"]],
            "GND": [["R1", "2"]],
        },
        "parameters": {
            "c": "Capacitance (default: 100nF)",
            "r": "Resistance (default: 1k)",
            "fc": "Cutoff frequency (default: 1.59 kHz)",
        },
        "formula": "fc = 1 / (2 * pi * R * C)",
    },
    "led_resistor": {
        "name": "led_resistor",
        "description": "LED with current-limiting resistor. R = (Vsupply - Vf) / If.",
        "category": "basic",
        "components": [
            {"ref": "R1", "lib_id": "Device:R", "value": "330", "footprint": "Resistor_SMD:R_0805_2012Metric"},
            {"ref": "D1", "lib_id": "Device:LED", "value": "Red", "footprint": "LED_SMD:LED_0805_2012Metric"},
        ],
        "nets": {
            "VCC": [["R1", "1"]],
            "N1": [["R1", "2"], ["D1", "A"]],
            "GND": [["D1", "K"]],
        },
        "parameters": {
            "vsupply": "Supply voltage (default: 5V)",
            "vf": "LED forward voltage (default: 2V)",
            "if": "LED forward current (default: 10mA)",
            "r": "Resistor value (default: 330 ohm)",
        },
        "formula": "R = (Vsupply - Vf) / If",
    },
    "mcu_decoupling": {
        "name": "mcu_decoupling",
        "description": "MCU power decoupling: 100nF ceramic + 10uF bulk capacitor on VCC.",
        "category": "power",
        "components": [
            {"ref": "C1", "lib_id": "Device:C", "value": "100nF", "footprint": "Capacitor_SMD:C_0805_2012Metric"},
            {"ref": "C2", "lib_id": "Device:CP", "value": "10uF", "footprint": "Capacitor_SMD:CP_Elec_4x5.4"},
        ],
        "nets": {
            "VCC": [["C1", "1"], ["C2", "1"]],
            "GND": [["C1", "2"], ["C2", "2"]],
        },
        "parameters": {
            "c_hf": "High-frequency decoupling cap (default: 100nF, place closest to IC)",
            "c_bulk": "Bulk decoupling cap (default: 10uF)",
        },
        "notes": "Place C1 (100nF) as close to the MCU VCC pin as possible.",
    },
    "pullup_resistor": {
        "name": "pullup_resistor",
        "description": "Single pull-up resistor for open-drain outputs, I2C lines, or button inputs.",
        "category": "basic",
        "components": [
            {"ref": "R1", "lib_id": "Device:R", "value": "10k", "footprint": "Resistor_SMD:R_0805_2012Metric"},
        ],
        "nets": {
            "VCC": [["R1", "1"]],
            "SIGNAL": [["R1", "2"]],
        },
        "parameters": {
            "r": "Pull-up resistance (default: 10k). Use 4.7k for I2C, 10k for general purpose.",
        },
    },
    "pulldown_resistor": {
        "name": "pulldown_resistor",
        "description": "Single pull-down resistor for ensuring a defined LOW state on floating inputs.",
        "category": "basic",
        "components": [
            {"ref": "R1", "lib_id": "Device:R", "value": "10k", "footprint": "Resistor_SMD:R_0805_2012Metric"},
        ],
        "nets": {
            "SIGNAL": [["R1", "1"]],
            "GND": [["R1", "2"]],
        },
        "parameters": {
            "r": "Pull-down resistance (default: 10k). Use 10k for general purpose.",
        },
    },
}
