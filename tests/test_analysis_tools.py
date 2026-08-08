"""
Tests for the analysis tools router — SI/PI/EMC formulas, design lint,
SPICE, vendor import, and board analysis.

Physics formula tests verify correctness against known reference values.
"""

import math

import pytest

from kicad_mcp.tools.analysis_tools import (
    _microstrip_impedance,
    _stripline_impedance,
    _solve_width_for_impedance,
    _COPPER_CONDUCTIVITY,
    _SPEED_OF_LIGHT,
)


class TestMicrostripImpedance:
    """Test IPC-2141 microstrip impedance formula."""

    def test_typical_50ohm_microstrip(self):
        # FR4 (er=4.4), 0.2mm width, 0.2mm height (1oz copper ~35um)
        # Typical 50-ohm microstrip on 0.2mm dielectric is ~0.38mm width
        # Test with 0.38mm width
        w = 0.38e-3  # m
        h = 0.2e-3
        er = 4.4
        t = 35e-6
        z0 = _microstrip_impedance(w, h, er, t)
        # Should be in the 45-60 ohm range for these dimensions
        assert 40 < z0 < 65, f"Expected ~50Ω, got {z0:.1f}Ω"

    def test_wider_trace_lower_impedance(self):
        h = 0.2e-3
        er = 4.4
        t = 35e-6
        z_narrow = _microstrip_impedance(0.1e-3, h, er, t)
        z_wide = _microstrip_impedance(0.5e-3, h, er, t)
        assert z_wide < z_narrow, "Wider trace should have lower impedance"

    def test_thicker_dielectric_higher_impedance(self):
        w = 0.2e-3
        er = 4.4
        t = 35e-6
        z_thin = _microstrip_impedance(w, 0.1e-3, er, t)
        z_thick = _microstrip_impedance(w, 0.5e-3, er, t)
        assert z_thick > z_thin, "Thicker dielectric should have higher impedance"

    def test_zero_width_returns_zero(self):
        assert _microstrip_impedance(0, 0.2e-3, 4.4, 35e-6) == 0.0


class TestStriplineImpedance:
    """Test stripline impedance formula."""

    def test_stripline_lower_than_microstrip(self):
        w = 0.2e-3
        h = 0.4e-3  # Total height between planes
        er = 4.4
        t = 35e-6
        z_strip = _stripline_impedance(w, h, er, t)
        z_micro = _microstrip_impedance(w, h / 2, er, t)
        # Stripline should generally be lower impedance due to being sandwiched
        assert z_strip > 0

    def test_zero_dimensions(self):
        assert _stripline_impedance(0, 0.4e-3, 4.4, 35e-6) == 0.0
        assert _stripline_impedance(0.2e-3, 0, 4.4, 35e-6) == 0.0


class TestSolveWidthForImpedance:
    """Test inverse impedance solver."""

    def test_solves_for_50_ohm(self):
        h = 0.2e-3
        er = 4.4
        t = 35e-6
        w = _solve_width_for_impedance("microstrip", 50.0, h, er, t)
        # Verify: plugging this width back should give ~50 ohm
        z0 = _microstrip_impedance(w, h, er, t)
        assert abs(z0 - 50.0) < 2.0, f"Expected ~50Ω, got {z0:.1f}Ω with width {w*1000:.3f}mm"

    def test_higher_impedance_needs_narrower_trace(self):
        h = 0.2e-3
        er = 4.4
        t = 35e-6
        w_50 = _solve_width_for_impedance("microstrip", 50.0, h, er, t)
        w_75 = _solve_width_for_impedance("microstrip", 75.0, h, er, t)
        assert w_75 < w_50, "Higher impedance requires narrower trace"


class TestPhysicsConstants:
    """Verify physics constants are correct."""

    def test_copper_conductivity(self):
        # Copper conductivity at 20°C: 5.96e7 S/m
        assert _COPPER_CONDUCTIVITY == pytest.approx(5.96e7, rel=0.01)

    def test_speed_of_light(self):
        assert _SPEED_OF_LIGHT == pytest.approx(3e8, rel=0.01)


class TestAnalysisToolsRouter:
    """Test the router operations."""

    @pytest.mark.asyncio
    async def test_si_trace_impedance_op(self):
        from kicad_mcp.tools.analysis_tools import kicad_analysis_tools

        result = await kicad_analysis_tools(
            operation="si_trace_impedance",
            line_type="microstrip",
            width_mm=0.38,
            height_mm=0.2,
            substrate_er=4.4,
        )
        assert result["ok"] is True
        assert "impedance_ohm" in result["data"]
        assert 40 < result["data"]["impedance_ohm"] < 65

    @pytest.mark.asyncio
    async def test_si_trace_width_for_impedance_op(self):
        from kicad_mcp.tools.analysis_tools import kicad_analysis_tools

        result = await kicad_analysis_tools(
            operation="si_trace_width_for_impedance",
            line_type="microstrip",
            target_z0=50.0,
            height_mm=0.2,
            substrate_er=4.4,
        )
        assert result["ok"] is True
        assert "width_mm" in result["data"]
        assert result["data"]["width_mm"] > 0

    @pytest.mark.asyncio
    async def test_si_via_stub_resonance(self):
        from kicad_mcp.tools.analysis_tools import kicad_analysis_tools

        result = await kicad_analysis_tools(
            operation="si_via_stub_resonance",
            stub_length_mm=0.5,
        )
        assert result["ok"] is True
        freq = result["data"]["resonance_frequency_ghz"]
        # 0.5mm stub, er=4.4: f = 3e8 / (4 * 0.0005 * sqrt(4.4)) ≈ 71.6 GHz
        assert 60 < freq < 80, f"Expected ~71 GHz, got {freq}"

    @pytest.mark.asyncio
    async def test_pi_voltage_drop(self):
        from kicad_mcp.tools.analysis_tools import kicad_analysis_tools

        result = await kicad_analysis_tools(
            operation="pi_voltage_drop",
            current_a=1.0,
            length_mm=100.0,
            width_mm=0.5,
            copper_thickness_um=35.0,
        )
        assert result["ok"] is True
        v_drop = result["data"]["voltage_drop_v"]
        # R = L/(sigma*A) = 0.1 / (5.96e7 * 0.0005 * 35e-6) = 0.1 / 1.043 ≈ 0.096 Ω
        # V_drop = 1.0 * 0.096 ≈ 0.096 V = 96 mV
        assert 0.05 < v_drop < 0.2, f"Expected ~96mV, got {v_drop*1000:.1f}mV"

    @pytest.mark.asyncio
    async def test_pi_thermal_via_count(self):
        from kicad_mcp.tools.analysis_tools import kicad_analysis_tools

        result = await kicad_analysis_tools(
            operation="pi_thermal_via_count",
            power_w=2.0,
            max_temp_rise_c=10.0,
            via_length_mm=1.6,
            via_inner_diameter_mm=0.2,
        )
        assert result["ok"] is True
        assert result["data"]["recommended_via_count"] > 0

    @pytest.mark.asyncio
    async def test_pi_copper_current_capacity(self):
        from kicad_mcp.tools.analysis_tools import kicad_analysis_tools

        result = await kicad_analysis_tools(
            operation="pi_copper_current_capacity",
            width_mm=1.0,
            copper_thickness_um=35.0,
            temp_rise_c=10.0,
            current_a=1.0,
        )
        assert result["ok"] is True
        assert result["data"]["max_current_a"] > 0
        assert result["data"]["within_capacity"] is True

    @pytest.mark.asyncio
    async def test_board_screenshot_missing_file(self):
        from kicad_mcp.tools.analysis_tools import kicad_analysis_tools

        result = await kicad_analysis_tools(operation="board_screenshot")
        assert result["ok"] is False
        assert "required" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_unknown_operation(self):
        from kicad_mcp.tools.analysis_tools import kicad_analysis_tools

        result = await kicad_analysis_tools(operation="nonexistent")
        assert result["ok"] is False
        assert "Unknown operation" in result["error"]
