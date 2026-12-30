#!/usr/bin/env python3
"""Time-stepping pool boil-off calculation using ANSI/ANS-5.1-1979 decay heat.

Design inputs are taken from README.md:
- Thermal power: 300 MW, constant for 3 years before shutdown
- Fuel: Low-enriched uranium (4.95% U-235), light-water moderated
- Pool water above minimum level: 400 tonnes at 30 C, atmospheric pressure
- All post-shutdown decay heat enters the pool; no losses or makeup water

Published standard data:
- Fission-product decay heat: ANSI/ANS-5.1-1979 23-group exponential fit for
  U-235 (thermal), Pu-239 (thermal), and U-238 (fast) fission.
- Actinide decay heat: ANSI/ANS-5.1-1979 U-239 and Np-239 equations.
- Neutron capture in fission products: ANSI/ANS-5.1-1979 Eq. (11) G(t) for
  t <= 1e4 s and conservative Table 10 upper bound G_max(t) for t > 1e4 s.
- Atmospheric water enthalpy (101.325 kPa): IAPWS-IF97 values
  (h(30 C, 1 atm) = 125.77 kJ/kg, h_f(99.974 C) = 419.06 kJ/kg,
  h_fg = 2256.40 kJ/kg).
"""

from dataclasses import dataclass
import math
from typing import List, Tuple

SECONDS_PER_HOUR = 3600.0
SECONDS_PER_DAY = 86400.0
SECONDS_PER_YEAR = 365.25 * SECONDS_PER_DAY

# IAPWS-IF97 atmospheric water properties at 101.325 kPa
T_SAT_C = 99.974
H_LIQUID_30C_J_PER_KG = 125.77e3
H_SAT_LIQUID_J_PER_KG = 419.06e3
H_FG_J_PER_KG = 2256.40e3
SENSIBLE_ENTHALPY_J_PER_KG = H_SAT_LIQUID_J_PER_KG - H_LIQUID_30C_J_PER_KG

# ANSI/ANS-5.1-1979 23-group fission-product parameters:
# alpha_i in MeV/(fission * s), lambda_i in 1/s
U235_ALPHA: Tuple[float, ...] = (
    6.5057e-01, 5.1264e-01, 2.4384e-01, 1.3850e-01, 5.5440e-02, 2.2225e-02,
    3.3083e-03, 9.3015e-04, 8.0943e-04, 1.9567e-04, 3.2535e-05, 7.5595e-06,
    2.5232e-06, 4.9948e-07, 1.8531e-07, 2.6608e-08, 2.2393e-09, 8.1641e-12,
    8.7797e-11, 2.5131e-14, 3.2176e-16, 4.5038e-17, 7.4791e-17,
)
U235_LAMBDA: Tuple[float, ...] = (
    2.2138e+01, 5.1587e-01, 1.9594e-01, 1.0314e-01, 3.3656e-02, 1.1681e-02,
    3.5870e-03, 1.3930e-03, 6.2630e-04, 1.8906e-04, 5.4988e-05, 2.0958e-05,
    1.0010e-05, 2.5438e-06, 6.6361e-07, 1.2290e-07, 2.7213e-08, 4.3714e-09,
    7.5780e-10, 2.4786e-10, 2.2384e-13, 2.4600e-14, 1.5699e-14,
)

PU239_ALPHA: Tuple[float, ...] = (
    2.0830e-01, 3.8530e-01, 2.2130e-01, 9.4600e-02, 3.5310e-02, 2.2920e-02,
    3.9460e-03, 1.3170e-03, 7.0520e-04, 1.4320e-04, 1.7650e-05, 7.3470e-06,
    1.7470e-06, 5.4810e-07, 1.6710e-07, 2.1120e-08, 2.9960e-09, 5.1070e-11,
    5.7300e-11, 4.1380e-14, 1.0880e-15, 2.4540e-17, 7.5570e-17,
)
PU239_LAMBDA: Tuple[float, ...] = (
    1.0020e+01, 6.4330e-01, 2.1860e-01, 1.0040e-01, 3.7280e-02, 1.4350e-02,
    4.5490e-03, 1.3280e-03, 5.3560e-04, 1.7300e-04, 4.8810e-05, 2.0060e-05,
    8.3190e-06, 2.3580e-06, 6.4500e-07, 1.2780e-07, 2.4660e-08, 9.3780e-09,
    7.4500e-10, 2.4260e-10, 2.2100e-13, 2.6400e-14, 1.3800e-14,
)

U238_ALPHA: Tuple[float, ...] = (
    1.2311e+00, 1.1486e+00, 7.0701e-01, 2.5209e-01, 7.1870e-02, 2.8291e-02,
    6.6382e-03, 1.2322e-03, 6.8409e-04, 1.6975e-04, 2.4182e-05, 6.6356e-06,
    1.0075e-06, 4.9894e-07, 1.6352e-07, 2.3355e-08, 2.8094e-09, 3.6236e-11,
    6.4577e-11, 4.4963e-14, 3.6654e-16, 5.6293e-17, 7.1602e-17,
)
U238_LAMBDA: Tuple[float, ...] = (
    3.2881e+00, 9.3805e-01, 3.7073e-01, 1.1118e-01, 3.6143e-02, 1.3272e-02,
    5.0133e-03, 1.3655e-03, 5.5158e-04, 1.7873e-04, 4.9032e-05, 1.7058e-05,
    7.0465e-06, 2.3190e-06, 6.4480e-07, 1.2649e-07, 2.5548e-08, 8.4782e-09,
    7.5130e-10, 2.4188e-10, 2.2739e-13, 9.0536e-14, 5.6098e-15,
)

# ANSI/ANS-5.1-1979 heavy-element (U-239 and Np-239) decay parameters
E_U239_MEV = 0.474
LAMBDA_U239 = 4.91e-4  # 1/s (T_1/2 ~ 23.5 min)
E_NP239_MEV = 0.419
LAMBDA_NP239 = 3.41e-6  # 1/s (T_1/2 ~ 2.356 days)

# ANSI/ANS-5.1-1979 Table 10 upper-bound neutron-capture factor G_max(t)
GMAX_TABLE: Tuple[Tuple[float, float], ...] = (
    (1.0e4, 1.022),
    (2.0e4, 1.022),
    (4.0e4, 1.034),
    (6.0e4, 1.051),
    (1.0e5, 1.064),
    (1.0e6, 1.124),
    (2.0e6, 1.160),
    (1.0e7, 1.240),
)


@dataclass(frozen=True)
class ReactorPoolParams:
    """Input parameters for the reactor decay-heat and pool boil-off model."""

    thermal_power_w: float = 300.0e6
    operating_time_s: float = 3.0 * SECONDS_PER_YEAR
    water_mass_kg: float = 400_000.0
    initial_temp_c: float = 30.0
    # Typical end-of-3-year-cycle fission-power fractions for 4.95% LEU LWR:
    fission_power_fractions: Tuple[float, float, float] = (0.60, 0.33, 0.07)
    # Recoverable energy per fission [MeV] for (U-235, Pu-239, U-238):
    q_mev_per_fission: Tuple[float, float, float] = (202.2, 211.2, 205.5)
    # U-238 neutron captures per fission at shutdown (typical LEU LWR: ~0.55-0.65):
    u238_captures_per_fission: float = 0.60
    # Fissions per initial fissile atom (used for G(t) at t <= 1e4 s):
    psi_fissions_per_initial_fissile: float = 1.0
    use_neutron_capture: bool = True


@dataclass(frozen=True)
class TrajectoryPoint:
    """Pool state snapshot at a time milestone after shutdown."""

    time_days: float
    decay_power_mw: float
    pool_temp_c: float
    remaining_water_tonnes: float
    cumulative_energy_gj: float


@dataclass(frozen=True)
class SimulationResult:
    """Summary outputs from the time-stepping pool boil-off simulation."""

    boil_start_s: float
    min_level_s: float
    sensible_energy_j: float
    latent_energy_j: float
    total_energy_j: float
    fission_product_energy_j: float
    actinide_energy_j: float
    steps: int
    trajectory: Tuple[TrajectoryPoint, ...]

    @property
    def boil_start_hours(self) -> float:
        return self.boil_start_s / SECONDS_PER_HOUR

    @property
    def min_level_hours(self) -> float:
        return self.min_level_s / SECONDS_PER_HOUR

    @property
    def min_level_days(self) -> float:
        return self.min_level_s / SECONDS_PER_DAY


def fission_product_mev_per_fission(
    t_s: float,
    operating_time_s: float,
    alphas: Tuple[float, ...],
    lambdas: Tuple[float, ...],
) -> float:
    """ANSI/ANS-5.1-1979 fission-product decay heat F(t, T) in MeV/fission."""
    if t_s < 0.0 or operating_time_s < 0.0:
        raise ValueError("t_s and operating_time_s must be non-negative")
    if operating_time_s == 0.0:
        return 0.0
    total = 0.0
    for alpha, lam in zip(alphas, lambdas):
        total += (alpha / lam) * math.exp(-lam * t_s) * (1.0 - math.exp(-lam * operating_time_s))
    return total


def actinide_mev_per_fission(
    t_s: float,
    operating_time_s: float,
    captures_per_fission: float,
) -> float:
    """ANSI/ANS-5.1-1979 U-239 and Np-239 decay heat in MeV/fission."""
    if t_s < 0.0 or operating_time_s < 0.0:
        raise ValueError("t_s and operating_time_s must be non-negative")
    if operating_time_s == 0.0 or captures_per_fission == 0.0:
        return 0.0

    lu = LAMBDA_U239
    lnp = LAMBDA_NP239
    u239 = captures_per_fission * E_U239_MEV * math.exp(-lu * t_s) * (1.0 - math.exp(-lu * operating_time_s))
    np239 = captures_per_fission * E_NP239_MEV * (
        (lu / (lu - lnp)) * math.exp(-lnp * t_s) * (1.0 - math.exp(-lnp * operating_time_s))
        - (lnp / (lu - lnp)) * math.exp(-lu * t_s) * (1.0 - math.exp(-lu * operating_time_s))
    )
    return u239 + np239


def neutron_capture_factor(
    t_s: float,
    operating_time_s: float,
    psi: float = 1.0,
    enabled: bool = True,
) -> float:
    """ANSI/ANS-5.1-1979 neutron-capture multiplier G(t) (Eq. 11 and Table 10 G_max)."""
    if not enabled or operating_time_s == 0.0:
        return 1.0
    if t_s <= 1.0e4:
        return 1.0 + (3.24e-6 + 5.23e-10 * t_s) * (operating_time_s ** 0.4) * psi
    # Log-linear interpolation over ANSI/ANS-5.1-1979 Table 10 upper bound G_max(t)
    for idx in range(len(GMAX_TABLE) - 1):
        t1, g1 = GMAX_TABLE[idx]
        t2, g2 = GMAX_TABLE[idx + 1]
        if t1 <= t_s <= t2:
            weight = (math.log(t_s) - math.log(t1)) / (math.log(t2) - math.log(t1))
            return g1 + weight * (g2 - g1)
    return GMAX_TABLE[-1][1]


def decay_heat_components_watts(t_s: float, params: ReactorPoolParams) -> Tuple[float, float]:
    """Return (fission_product_watts, actinide_watts) at time t_s after shutdown."""
    w235, w239, w238 = params.fission_power_fractions
    if not math.isclose(w235 + w239 + w238, 1.0, rel_tol=1e-9, abs_tol=1e-9):
        raise ValueError("fission_power_fractions must sum to 1.0")
    q235, q239, q238 = params.q_mev_per_fission

    f235 = fission_product_mev_per_fission(t_s, params.operating_time_s, U235_ALPHA, U235_LAMBDA)
    f239 = fission_product_mev_per_fission(t_s, params.operating_time_s, PU239_ALPHA, PU239_LAMBDA)
    f238 = fission_product_mev_per_fission(t_s, params.operating_time_s, U238_ALPHA, U238_LAMBDA)

    g_cap = neutron_capture_factor(
        t_s,
        params.operating_time_s,
        psi=params.psi_fissions_per_initial_fissile,
        enabled=params.use_neutron_capture,
    )
    fp_fraction = (w235 * f235 / q235 + w239 * f239 / q239 + w238 * f238 / q238) * g_cap

    # Power-weighted effective energy per fission for actinide normalization:
    q_bar = 1.0 / (w235 / q235 + w239 / q239 + w238 / q238)
    act_mev = actinide_mev_per_fission(t_s, params.operating_time_s, params.u238_captures_per_fission)
    act_fraction = act_mev / q_bar

    return params.thermal_power_w * fp_fraction, params.thermal_power_w * act_fraction


def decay_heat_watts(t_s: float, params: ReactorPoolParams) -> float:
    """Total post-shutdown decay heat power [W] at time t_s."""
    fp_w, act_w = decay_heat_components_watts(t_s, params)
    return fp_w + act_w


def analytic_energy_no_capture_joules(t_s: float, params: ReactorPoolParams) -> float:
    """Exact closed-form integrated decay energy [J] over [0, t_s] when G(t) = 1.

    Used to verify the accuracy of numerical time-stepping against the exact
    exponential integrals.
    """
    if params.use_neutron_capture:
        raise ValueError("analytic_energy_no_capture_joules applies when use_neutron_capture=False")
    w235, w239, w238 = params.fission_power_fractions
    q235, q239, q238 = params.q_mev_per_fission
    t0 = params.operating_time_s

    def integral_groups(alphas: Tuple[float, ...], lambdas: Tuple[float, ...]) -> float:
        return sum(
            (a / (l * l)) * (1.0 - math.exp(-l * t_s)) * (1.0 - math.exp(-l * t0))
            for a, l in zip(alphas, lambdas)
        )

    fp_int = (
        w235 * integral_groups(U235_ALPHA, U235_LAMBDA) / q235
        + w239 * integral_groups(PU239_ALPHA, PU239_LAMBDA) / q239
        + w238 * integral_groups(U238_ALPHA, U238_LAMBDA) / q238
    )

    q_bar = 1.0 / (w235 / q235 + w239 / q239 + w238 / q238)
    r = params.u238_captures_per_fission
    lu = LAMBDA_U239
    lnp = LAMBDA_NP239
    u239_int = r * E_U239_MEV * (1.0 - math.exp(-lu * t_s)) / lu * (1.0 - math.exp(-lu * t0))
    np239_int = r * E_NP239_MEV * (
        (lu / (lu - lnp)) * (1.0 - math.exp(-lnp * t_s)) / lnp * (1.0 - math.exp(-lnp * t0))
        - (lnp / (lu - lnp)) * (1.0 - math.exp(-lu * t_s)) / lu * (1.0 - math.exp(-lu * t0))
    )
    act_int = (u239_int + np239_int) / q_bar
    return params.thermal_power_w * (fp_int + act_int)


def pool_energy_requirements_joules(params: ReactorPoolParams) -> Tuple[float, float, float]:
    """Return (sensible_j, latent_j, total_j) for the pool water above minimum level."""
    if not (0.0 <= params.initial_temp_c <= T_SAT_C):
        raise ValueError("initial_temp_c must be between 0 C and saturation temperature")
    # Use exact IAPWS-IF97 enthalpy difference at the 30 C design point; scale linearly
    # with effective cp = 293.29 kJ/(kg * 69.974 K) = 4191.4 J/(kg*K) for other temperatures.
    cp_eff = SENSIBLE_ENTHALPY_J_PER_KG / (T_SAT_C - 30.0)
    sensible_per_kg = cp_eff * (T_SAT_C - params.initial_temp_c)
    sensible_j = params.water_mass_kg * sensible_per_kg
    latent_j = params.water_mass_kg * H_FG_J_PER_KG
    return sensible_j, latent_j, sensible_j + latent_j


def simulate_pool_boiloff(
    params: ReactorPoolParams = ReactorPoolParams(),
    dt_s: float = 60.0,
    fine_dt_s: float = 1.0,
    fine_cutoff_s: float = 600.0,
    max_days: float = 60.0,
) -> SimulationResult:
    """Step forward in time to find pool boiling onset and minimum-level time.

    Uses trapezoidal energy integration over each time step, with finer steps
    during the initial rapid decay period (0 to fine_cutoff_s), and linear
    interpolation inside the exact crossing steps for boiling onset and
    minimum water level.
    """
    sensible_j, latent_j, total_j = pool_energy_requirements_joules(params)
    t_s = 0.0
    energy_j = 0.0
    fp_energy_j = 0.0
    act_energy_j = 0.0
    boil_start_s = 0.0 if sensible_j == 0.0 else -1.0

    fp_prev, act_prev = decay_heat_components_watts(0.0, params)
    p_prev = fp_prev + act_prev
    steps = 0
    max_time_s = max_days * SECONDS_PER_DAY

    trajectory: List[TrajectoryPoint] = [
        TrajectoryPoint(
            time_days=0.0,
            decay_power_mw=p_prev / 1.0e6,
            pool_temp_c=params.initial_temp_c,
            remaining_water_tonnes=params.water_mass_kg / 1000.0,
            cumulative_energy_gj=0.0,
        )
    ]
    next_day_mark = 1

    while t_s < max_time_s:
        step = fine_dt_s if t_s < fine_cutoff_s else (min(10.0, dt_s) if t_s < 7200.0 else dt_s)
        t_next = t_s + step
        fp_next, act_next = decay_heat_components_watts(t_next, params)
        p_next = fp_next + act_next

        d_fp = 0.5 * (fp_prev + fp_next) * step
        d_act = 0.5 * (act_prev + act_next) * step
        d_e = d_fp + d_act
        steps += 1

        if boil_start_s < 0.0 and energy_j + d_e >= sensible_j:
            frac = (sensible_j - energy_j) / d_e
            boil_start_s = t_s + frac * step

        if energy_j + d_e >= total_j:
            frac = (total_j - energy_j) / d_e
            min_level_s = t_s + frac * step
            fp_energy_j += frac * d_fp
            act_energy_j += frac * d_act
            p_end = decay_heat_watts(min_level_s, params)
            trajectory.append(
                TrajectoryPoint(
                    time_days=min_level_s / SECONDS_PER_DAY,
                    decay_power_mw=p_end / 1.0e6,
                    pool_temp_c=T_SAT_C,
                    remaining_water_tonnes=0.0,
                    cumulative_energy_gj=total_j / 1.0e9,
                )
            )
            return SimulationResult(
                boil_start_s=boil_start_s,
                min_level_s=min_level_s,
                sensible_energy_j=sensible_j,
                latent_energy_j=latent_j,
                total_energy_j=total_j,
                fission_product_energy_j=fp_energy_j,
                actinide_energy_j=act_energy_j,
                steps=steps,
                trajectory=tuple(trajectory),
            )

        energy_j += d_e
        fp_energy_j += d_fp
        act_energy_j += d_act
        t_s = t_next
        fp_prev, act_prev, p_prev = fp_next, act_next, p_next

        if t_s >= next_day_mark * SECONDS_PER_DAY:
            if energy_j < sensible_j:
                temp_c = params.initial_temp_c + (T_SAT_C - params.initial_temp_c) * (energy_j / sensible_j)
                rem_tonnes = params.water_mass_kg / 1000.0
            else:
                temp_c = T_SAT_C
                boiled_kg = (energy_j - sensible_j) / H_FG_J_PER_KG
                rem_tonnes = max(0.0, (params.water_mass_kg - boiled_kg) / 1000.0)
            trajectory.append(
                TrajectoryPoint(
                    time_days=t_s / SECONDS_PER_DAY,
                    decay_power_mw=p_prev / 1.0e6,
                    pool_temp_c=temp_c,
                    remaining_water_tonnes=rem_tonnes,
                    cumulative_energy_gj=energy_j / 1.0e9,
                )
            )
            next_day_mark += 1

    raise RuntimeError(f"Pool did not reach minimum level within {max_days} days")


def sensitivity_cases() -> List[Tuple[str, SimulationResult]]:
    """Evaluate baseline and key bracketing parameter cases."""
    cases = [
        ("Baseline LWR 60/33/7, Q_iso, R=0.60, G_max", ReactorPoolParams()),
        (
            "Conservative Q=200 MeV/fiss, LWR 60/33/7, R=0.60, G_max",
            ReactorPoolParams(q_mev_per_fission=(200.0, 200.0, 200.0)),
        ),
        (
            "Conservative 100% U-235, Q=200 MeV, R=0.60, G_max",
            ReactorPoolParams(
                fission_power_fractions=(1.0, 0.0, 0.0),
                q_mev_per_fission=(200.0, 211.2, 205.5),
            ),
        ),
        (
            "Higher burnup 55/38/7, Q_iso, R=0.65, G_max",
            ReactorPoolParams(
                fission_power_fractions=(0.55, 0.38, 0.07),
                u238_captures_per_fission=0.65,
            ),
        ),
        (
            "Lower burnup 70/23/7, Q_iso, R=0.55, G_max",
            ReactorPoolParams(
                fission_power_fractions=(0.70, 0.23, 0.07),
                u238_captures_per_fission=0.55,
            ),
        ),
        (
            "No neutron-capture penalty (G=1), LWR 60/33/7, R=0.60",
            ReactorPoolParams(use_neutron_capture=False),
        ),
        (
            "Fission products only (no actinides R=0, G=1), 100% U-235",
            ReactorPoolParams(
                fission_power_fractions=(1.0, 0.0, 0.0),
                q_mev_per_fission=(200.0, 211.2, 205.5),
                u238_captures_per_fission=0.0,
                use_neutron_capture=False,
            ),
        ),
    ]
    return [(label, simulate_pool_boiloff(cfg)) for label, cfg in cases]


def main() -> None:
    baseline = simulate_pool_boiloff(ReactorPoolParams())
    print("ANSI/ANS-5.1-1979 Pool Cooling Time-Stepping Result (300 MWth, 3 yr, 400 t water)")
    print("=" * 84)
    print(f"Sensible heat (30 C -> 99.97 C): {baseline.sensible_energy_j / 1e9:8.2f} GJ")
    print(f"Latent heat (400 t boil-off)   : {baseline.latent_energy_j / 1e9:8.2f} GJ")
    print(f"Total pool heat sink           : {baseline.total_energy_j / 1e9:8.2f} GJ")
    print(
        f"Energy sources                 : "
        f"{baseline.fission_product_energy_j / 1e9:.2f} GJ fission products + "
        f"{baseline.actinide_energy_j / 1e9:.2f} GJ U-239/Np-239"
    )
    print(f"Boiling starts                 : {baseline.boil_start_hours:8.2f} hours")
    print(
        f"Minimum water level reached    : {baseline.min_level_days:8.2f} days "
        f"({baseline.min_level_hours:.1f} hours, {baseline.steps} steps)"
    )
    print()
    print("Daily Pool Trajectory (Baseline):")
    print(f"{'Day':>6} {'Power (MW)':>12} {'Temp (C)':>10} {'Water Left (t)':>16} {'Heat Added (GJ)':>17}")
    for pt in baseline.trajectory:
        print(
            f"{pt.time_days:6.2f} {pt.decay_power_mw:12.3f} {pt.pool_temp_c:10.2f} "
            f"{pt.remaining_water_tonnes:16.1f} {pt.cumulative_energy_gj:17.2f}"
        )
    print()
    print("Sensitivity Cases:")
    for label, res in sensitivity_cases():
        print(
            f"  {label:<58s} boil={res.boil_start_hours:5.2f} h  "
            f"min_level={res.min_level_days:6.2f} days"
        )


if __name__ == "__main__":
    main()
