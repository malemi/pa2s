"""Screening estimate for the README pool. Run tests with python3 -m unittest calc_codex.

Way-Wigner fission product heat after constant power operation for T seconds:
P(t) = 0.066 P0 [t**(-0.2) - (t + T)**(-0.2)], with t in seconds.
Source, equation (3):
https://roma.sckcen.be/ws/portalfiles/portal/4565642/Characterization_of_the_spent_fuel_from_the_MYRRHA_core.pdf#page=25

The integral extrapolates the approximation to zero, where its singularity
is integrable. This ignores fuel-specific effects, actinide heat and stored
heat. It gives no guaranteed cooling time or safety margin.

Only the 400 tonnes above minimum warm and evaporate in this model. If deeper
water also warms, its unspecified mass increases the energy needed to boil.
All decay heat reaches the water. Steam escapes without returning.
"""

import unittest

DAY = 86400
OPERATION_S = 3 * 365 * DAY
POWER_W = 300e6
WATER_KG = 400_000
WARMUP_J = WATER_KG * 4180 * (100 - 30)
MINIMUM_J = WARMUP_J + WATER_KG * 2_257_000


def heat_j(seconds):
    """Integrate power from shutdown to the given time."""
    return 0.066 * POWER_W / 0.8 * (
        seconds**0.8 - ((seconds + OPERATION_S)**0.8 - OPERATION_S**0.8)
    )


def days_to(target_j):
    low, high = 0.0, 1.0
    while heat_j(high * DAY) < target_j:
        high *= 2
    while (high - low) * DAY > 0.01:
        middle = (low + high) / 2
        if heat_j(middle * DAY) < target_j:
            low = middle
        else:
            high = middle
    return high


class PoolTest(unittest.TestCase):
    def test_energy_balance(self):
        self.assertEqual(heat_j(0), 0)
        self.assertAlmostEqual(heat_j(DAY) / 1e9, 176.738, places=3)
        self.assertAlmostEqual(heat_j(days_to(WARMUP_J) * DAY) / 1e9, 117.04, places=4)
        self.assertAlmostEqual(heat_j(days_to(MINIMUM_J) * DAY) / 1e9, 1019.84, places=4)
        self.assertTrue(10 < days_to(MINIMUM_J) < 11)


if __name__ == "__main__":
    print(f"Boiling begins after {days_to(WARMUP_J):.3f} days.")
    print(f"Estimated time from shutdown to minimum level is {days_to(MINIMUM_J):.3f} days.")
