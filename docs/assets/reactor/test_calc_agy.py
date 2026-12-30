#!/usr/bin/env python3
"""Unit tests for calc_agy.py (ANSI/ANS-5.1-1979 pool boil-off calculation)."""

import ast
from pathlib import Path
import sys
import unittest

import calc_agy


class TestCalcAgy(unittest.TestCase):
    def test_uses_only_standard_library(self) -> None:
        source = Path(calc_agy.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        stdlib = sys.stdlib_module_names
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertIn(alias.name.split(".")[0], stdlib)
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertIn(node.module.split(".")[0], stdlib)

    def test_ans51_23_group_sum_rules_and_infinite_benchmarks(self) -> None:
        # Total beta+gamma recoverable fission-product decay energy per fission: sum(alpha_i / lambda_i)
        u235_sum = sum(a / l for a, l in zip(calc_agy.U235_ALPHA, calc_agy.U235_LAMBDA))
        pu239_sum = sum(a / l for a, l in zip(calc_agy.PU239_ALPHA, calc_agy.PU239_LAMBDA))
        u238_sum = sum(a / l for a, l in zip(calc_agy.U238_ALPHA, calc_agy.U238_LAMBDA))

        self.assertAlmostEqual(u235_sum, 13.1824, places=3)
        self.assertAlmostEqual(pu239_sum, 10.9322, places=3)
        self.assertAlmostEqual(u238_sum, 16.2039, places=3)

        # Published ANSI/ANS-5.1-1979 infinite-operation F(t, inf) anchors [MeV/fission]
        t_inf = 1.0e16
        self.assertAlmostEqual(
            calc_agy.fission_product_mev_per_fission(1.0, t_inf, calc_agy.U235_ALPHA, calc_agy.U235_LAMBDA),
            12.3176,
            places=3,
        )
        self.assertAlmostEqual(
            calc_agy.fission_product_mev_per_fission(1.0e5, t_inf, calc_agy.U235_ALPHA, calc_agy.U235_LAMBDA),
            0.9748,
            places=3,
        )
        self.assertAlmostEqual(
            calc_agy.fission_product_mev_per_fission(1.0e6, t_inf, calc_agy.U235_ALPHA, calc_agy.U235_LAMBDA),
            0.5566,
            places=3,
        )
        self.assertAlmostEqual(
            calc_agy.fission_product_mev_per_fission(1.0e5, t_inf, calc_agy.PU239_ALPHA, calc_agy.PU239_LAMBDA),
            0.9481,
            places=3,
        )

    def test_decay_power_monotonic_and_limits(self) -> None:
        params = calc_agy.ReactorPoolParams()
        times = [0.0, 10.0, 100.0, 3600.0, 86400.0, 5 * 86400.0, 15 * 86400.0]
        powers = [calc_agy.decay_heat_watts(t, params) for t in times]
        for p_early, p_late in zip(powers, powers[1:]):
            self.assertGreater(p_early, p_late)

        # Zero operating history yields zero decay heat
        zero_op = calc_agy.ReactorPoolParams(operating_time_s=0.0)
        self.assertEqual(calc_agy.decay_heat_watts(100.0, zero_op), 0.0)

        # Finite 3-year irradiation is strictly below infinite irradiation
        t_check = 1.0e6
        f_3yr = calc_agy.fission_product_mev_per_fission(
            t_check, params.operating_time_s, calc_agy.U235_ALPHA, calc_agy.U235_LAMBDA
        )
        f_inf = calc_agy.fission_product_mev_per_fission(
            t_check, 1.0e16, calc_agy.U235_ALPHA, calc_agy.U235_LAMBDA
        )
        self.assertLess(f_3yr, f_inf)

    def test_energy_balance_and_analytic_integration_agreement(self) -> None:
        # Compare trapezoidal time-stepping against exact analytical integral for G=1
        params = calc_agy.ReactorPoolParams(use_neutron_capture=False)
        res = calc_agy.simulate_pool_boiloff(params, dt_s=60.0)
        self.assertAlmostEqual(
            res.fission_product_energy_j + res.actinide_energy_j,
            res.total_energy_j,
            delta=1.0,
        )
        analytic_at_boil = calc_agy.analytic_energy_no_capture_joules(res.boil_start_s, params)
        analytic_at_end = calc_agy.analytic_energy_no_capture_joules(res.min_level_s, params)
        self.assertAlmostEqual(analytic_at_boil, res.sensible_energy_j, delta=res.sensible_energy_j * 1e-4)
        self.assertAlmostEqual(analytic_at_end, res.total_energy_j, delta=res.total_energy_j * 1e-4)

    def test_time_step_convergence(self) -> None:
        params = calc_agy.ReactorPoolParams()
        coarse = calc_agy.simulate_pool_boiloff(params, dt_s=120.0)
        nominal = calc_agy.simulate_pool_boiloff(params, dt_s=60.0)
        fine = calc_agy.simulate_pool_boiloff(params, dt_s=15.0, fine_dt_s=0.5)
        self.assertAlmostEqual(coarse.min_level_days, nominal.min_level_days, delta=1e-3)
        self.assertAlmostEqual(nominal.min_level_days, fine.min_level_days, delta=2e-4)

    def test_physical_sensitivities_and_baseline_range(self) -> None:
        base = calc_agy.simulate_pool_boiloff(calc_agy.ReactorPoolParams())
        # Baseline with ANSI/ANS-5.1-1979 + U-239/Np-239 + G_max should be ~10.45 days
        self.assertGreater(base.boil_start_hours, 11.0)
        self.assertLess(base.boil_start_hours, 13.0)
        self.assertGreater(base.min_level_days, 10.0)
        self.assertLess(base.min_level_days, 11.0)

        # More water -> longer cooling time
        more_water = calc_agy.simulate_pool_boiloff(calc_agy.ReactorPoolParams(water_mass_kg=500_000.0))
        self.assertGreater(more_water.min_level_days, base.min_level_days)

        # Removing actinides or capture penalty -> longer cooling time
        no_act = calc_agy.simulate_pool_boiloff(calc_agy.ReactorPoolParams(u238_captures_per_fission=0.0))
        no_cap = calc_agy.simulate_pool_boiloff(calc_agy.ReactorPoolParams(use_neutron_capture=False))
        self.assertGreater(no_act.min_level_days, base.min_level_days)
        self.assertGreater(no_cap.min_level_days, base.min_level_days)

        # Conservative Q=200 MeV/fission -> higher decay power -> shorter cooling time
        q200 = calc_agy.simulate_pool_boiloff(
            calc_agy.ReactorPoolParams(q_mev_per_fission=(200.0, 200.0, 200.0))
        )
        self.assertLess(q200.min_level_days, base.min_level_days)


if __name__ == "__main__":
    unittest.main()
