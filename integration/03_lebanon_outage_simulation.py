"""Step 4b - The Lebanon customer case: solar and batteries when state power is rationed.

The London results assume the grid is always there. In Lebanon it is not: state
electricity (EDL) arrives for a few hours a day and a private generator covers the
rest at a much higher price. This script re-runs the simulation for that situation.

For each household and each hour:
  1. Solar is used in the home first; surplus charges the battery.
  2. Surplus that does not fit in the battery is lost (no export payment is assumed).
  3. When solar is short, the battery discharges.
  4. What is still missing comes from EDL if EDL is on that hour, and from the
     generator if it is off.

Scenarios: hours of EDL per day (4, 8, 12, 24) x panel size (0 to 4 kWp) x battery
(0 to 10 kWh). Three combinations are named as packages an installer could offer.

IMPORTANT ASSUMPTIONS (state them wherever these results are shown):
  - The households are the London sample; only the sunshine and the supply schedule
    are Lebanese. Lebanese demand (summer air conditioning) would differ.
  - EDL hours follow a fixed daily pattern (see EDL_ON_HOURS). Real schedules vary by
    area and by day.
  - Solar output is the PVGIS Beirut model, reduced by the real-world average
    performance measured in the inverter logs.
  - Clock time: Beirut solar is shifted 2 hours so Beirut clock time lines up with the
    households' clock time, as in 01_integrate_and_simulate.py.

Run from the project root (both databases running, after 01_integrate_and_simulate.py):
    python integration/03_lebanon_outage_simulation.py

Outputs:
    PostgreSQL tables  lb_scenario, lb_result
    data/clean/        lb_scenario.csv, lb_result.csv
    integration/       lebanon_findings.md
"""

import importlib.util
import os
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CLEAN = PROJECT_ROOT / "data" / "clean"
OUTPUT_DIR = PROJECT_ROOT / "integration"
LEBANON_SCHEMA = PROJECT_ROOT / "sql" / "lebanon_schema.sql"

# Reuse the loading, linking and battery constants from the first integration script.
_spec = importlib.util.spec_from_file_location(
    "integrate", Path(__file__).resolve().parent / "01_integrate_and_simulate.py")
integrate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(integrate)

HOURS_IN_YEAR = integrate.HOURS_IN_YEAR
SEASONS = integrate.SEASONS

PANEL_SIZES_KWP = [1.0, 2.0, 3.0, 4.0]
BATTERY_SIZES_KWH = [0.0, 2.5, 5.0, 10.0]
PACKAGES = {(2.0, 0.0): "Starter", (3.0, 5.0): "Standard", (4.0, 10.0): "Premium"}

# Clock hours of the day when state electricity is on, for each daily total.
EDL_ON_HOURS = {
    24: list(range(24)),
    12: [0, 1, 2, 6, 7, 8, 12, 13, 14, 18, 19, 20],     # 3 hours on, 3 hours off
    8: [0, 1, 6, 7, 12, 13, 18, 19],                    # 2 hours on, 4 hours off
    4: [6, 7, 18, 19],                                  # two 2-hour windows
}
EDL_TIER1_KWH_PER_MONTH = 100     # EDL charges a lower rate for the first 100 kWh a month

# Prices used ONLY for the printed findings. The dashboard has sliders for all of them.
# Sources: Ministry of Energy and Water generator tariff for November 2026 (about
# 0.56 USD per kWh below 700 m); EDL tariff in force since 2022 (0.10 USD per kWh for
# the first 100 kWh a month, 0.27 USD above that).
GENERATOR_USD_PER_KWH = 0.56
EDL_TIER1_USD_PER_KWH = 0.10
EDL_TIER2_USD_PER_KWH = 0.27


def simulate_with_outages(demand, solar_per_kwp, panel_kwp, battery_kwh, edl_is_on):
    """Hourly matrices: solar generated, solar used, EDL, generator, unused solar."""
    has_reading = ~np.isnan(demand)
    need = np.where(has_reading, demand, 0.0)
    generation = np.where(has_reading, solar_per_kwp * panel_kwp, 0.0)

    used_directly = np.minimum(need, generation)
    surplus = generation - used_directly
    shortfall = need - used_directly

    from_battery = np.zeros_like(need)
    into_battery = np.zeros_like(need)
    can_store = battery_kwh > 0 and panel_kwp > 0
    if can_store:
        max_flow = battery_kwh * integrate.BATTERY_POWER_SHARE
        stored = np.zeros(need.shape[0])
        for hour in range(need.shape[1]):
            room = (battery_kwh - stored) / integrate.CHARGE_EFFICIENCY
            charge = np.minimum(np.minimum(surplus[:, hour], max_flow), room)
            stored += charge * integrate.CHARGE_EFFICIENCY

            available = np.minimum(stored * integrate.DISCHARGE_EFFICIENCY, max_flow)
            discharge = np.minimum(shortfall[:, hour], available)
            stored -= discharge / integrate.DISCHARGE_EFFICIENCY

            into_battery[:, hour] = charge
            from_battery[:, hour] = discharge

    still_needed = shortfall - from_battery
    from_edl = np.where(edl_is_on, still_needed, 0.0)
    from_generator = np.where(edl_is_on, 0.0, still_needed)
    solar_used = used_directly + from_battery
    unused_solar = surplus - into_battery
    return need, generation, solar_used, from_edl, from_generator, unused_solar


def split_edl_into_tiers(from_edl, month_of_hour):
    """Per household and month: the first 100 kWh are tier 1, the rest tier 2."""
    household_count = from_edl.shape[0]
    tier1_by_month = np.zeros((household_count, 12))
    tier2_by_month = np.zeros((household_count, 12))
    for month in range(1, 13):
        monthly_total = from_edl[:, month_of_hour == month].sum(axis=1)
        tier1 = np.minimum(monthly_total, EDL_TIER1_KWH_PER_MONTH)
        tier1_by_month[:, month - 1] = tier1
        tier2_by_month[:, month - 1] = monthly_total - tier1
    return tier1_by_month, tier2_by_month


def run_scenarios(households, demand, beirut_solar, clock_hour, season, month_of_hour):
    season_masks = {name: season == name for name in SEASONS}
    months_in_season = {name: sorted(set(month_of_hour[mask])) for name, mask in season_masks.items()}

    combinations = [(0.0, 0.0)] + [(panel, battery) for panel in PANEL_SIZES_KWP
                                   for battery in BATTERY_SIZES_KWH]
    scenarios, results = [], []
    scenario_id = 0
    for grid_hours, on_hours in EDL_ON_HOURS.items():
        edl_is_on = np.isin(clock_hour, on_hours)
        for panel_kwp, battery_kwh in combinations:
            scenario_id += 1
            is_baseline = panel_kwp == 0
            package = "No solar" if is_baseline else PACKAGES.get((panel_kwp, battery_kwh), "Custom")
            scenarios.append({"scenario_id": scenario_id, "grid_hours": grid_hours,
                              "panel_kwp": panel_kwp, "battery_kwh": battery_kwh, "package": package})

            need, generation, solar_used, from_edl, from_generator, unused = simulate_with_outages(
                demand, beirut_solar, panel_kwp, battery_kwh, edl_is_on)
            tier1_by_month, tier2_by_month = split_edl_into_tiers(from_edl, month_of_hour)

            for season_name, mask in season_masks.items():
                month_columns = [month - 1 for month in months_in_season[season_name]]
                results.append(pd.DataFrame({
                    "scenario_id": scenario_id,
                    "household_id": households["household_id"],
                    "season": season_name,
                    "demand_kwh": need[:, mask].sum(axis=1),
                    "solar_kwh": generation[:, mask].sum(axis=1),
                    "solar_used_kwh": solar_used[:, mask].sum(axis=1),
                    "edl_tier1_kwh": tier1_by_month[:, month_columns].sum(axis=1),
                    "edl_tier2_kwh": tier2_by_month[:, month_columns].sum(axis=1),
                    "generator_kwh": from_generator[:, mask].sum(axis=1),
                    "unused_solar_kwh": unused[:, mask].sum(axis=1),
                }))

    scenario_table = pd.DataFrame(scenarios)
    result_table = pd.concat(results, ignore_index=True)
    numeric_columns = [column for column in result_table.columns if column.endswith("_kwh")]
    result_table[numeric_columns] = result_table[numeric_columns].clip(lower=0).round(3)
    print(f"Simulated {len(scenario_table)} Lebanon scenarios x {len(households)} households "
          f"= {len(result_table):,} result rows")
    return scenario_table, result_table


def yearly_summary(households, scenario_table, result_table):
    """Per scenario: average household's yearly kWh by source and yearly cost in USD."""
    energy_columns = ["demand_kwh", "solar_kwh", "solar_used_kwh", "edl_tier1_kwh",
                      "edl_tier2_kwh", "generator_kwh", "unused_solar_kwh"]
    totals = result_table.groupby("scenario_id", as_index=False)[energy_columns].sum()
    per_household = totals.copy()
    per_household[energy_columns] = totals[energy_columns] / len(households)
    per_household["cost_usd"] = (per_household["edl_tier1_kwh"] * EDL_TIER1_USD_PER_KWH
                                 + per_household["edl_tier2_kwh"] * EDL_TIER2_USD_PER_KWH
                                 + per_household["generator_kwh"] * GENERATOR_USD_PER_KWH)
    summary = per_household.merge(scenario_table, on="scenario_id")
    baseline = summary[summary["package"] == "No solar"].set_index("grid_hours")
    summary["baseline_cost_usd"] = summary["grid_hours"].map(baseline["cost_usd"])
    summary["baseline_generator_kwh"] = summary["grid_hours"].map(baseline["generator_kwh"])
    summary["saving_usd"] = summary["baseline_cost_usd"] - summary["cost_usd"]
    summary["generator_cut_pct"] = 100 * (1 - summary["generator_kwh"] / summary["baseline_generator_kwh"]
                                          .where(summary["baseline_generator_kwh"] > 0))
    return summary


def write_findings(summary, performance_factor):
    lines = ["# Lebanon customer case: findings", "",
             "Generated by `integration/03_lebanon_outage_simulation.py`.", "",
             "London households under Beirut's sunshine, with state electricity (EDL) rationed and a "
             "private generator covering the gaps. Figures are per household per year.", "",
             f"Prices used here: generator {GENERATOR_USD_PER_KWH:.2f} USD per kWh, EDL "
             f"{EDL_TIER1_USD_PER_KWH:.2f} USD for the first {EDL_TIER1_KWH_PER_MONTH} kWh a month and "
             f"{EDL_TIER2_USD_PER_KWH:.2f} USD above. Solar output is the Beirut model reduced to "
             f"{100 * performance_factor:.1f}% for real-world losses. The dashboard sliders can change "
             "every price.", ""]
    package_order = ["No solar", "Starter", "Standard", "Premium"]
    for grid_hours in sorted(summary["grid_hours"].unique()):
        rows = summary[(summary["grid_hours"] == grid_hours) & (summary["package"].isin(package_order))]
        rows = rows.set_index("package").loc[package_order]
        lines += [f"## {grid_hours} hours of state electricity a day", "",
                  "| Package | System | From generator (kWh) | From EDL (kWh) | Solar used (kWh) "
                  "| Energy bill (USD) | Saving (USD) | Generator use cut |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for package, row in rows.iterrows():
            system = "none" if package == "No solar" else f"{row['panel_kwp']:g} kW, {row['battery_kwh']:g} kWh battery"
            edl_kwh = row["edl_tier1_kwh"] + row["edl_tier2_kwh"]
            is_baseline = package == "No solar"
            saving = "" if is_baseline else f"{row['saving_usd']:,.0f}"
            cut = "" if is_baseline or pd.isna(row["generator_cut_pct"]) else f"{row['generator_cut_pct']:.0f}%"
            lines.append(f"| {package} | {system} | {row['generator_kwh']:,.0f} | {edl_kwh:,.0f} | "
                         f"{row['solar_used_kwh']:,.0f} | {row['cost_usd']:,.0f} | {saving} | {cut} |")
        lines.append("")
    (OUTPUT_DIR / "lebanon_findings.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {OUTPUT_DIR / 'lebanon_findings.md'}")


def run(postgres, mongo_database, write_files=True):
    households, demand = integrate.load_demand(postgres)
    solar = integrate.load_solar(mongo_database)
    factors, _ = integrate.load_performance_factors(mongo_database)
    performance_factor = factors["Real, average"]
    clock_hour, season = integrate.hour_calendar()
    utc_hours = pd.date_range(integrate.YEAR_START, periods=HOURS_IN_YEAR, freq="h", tz="UTC")
    month_of_hour = np.asarray(utc_hours.tz_convert("Europe/London").month)

    beirut_solar = integrate.solar_on_household_clock(solar, "beirut") * performance_factor
    scenario_table, result_table = run_scenarios(
        households, demand, beirut_solar, clock_hour, season, month_of_hour)

    with postgres.cursor() as cursor:
        cursor.execute(LEBANON_SCHEMA.read_text())
    integrate.copy_frame(postgres, scenario_table, "lb_scenario")
    integrate.copy_frame(postgres, result_table, "lb_result")
    postgres.commit()
    print("PostgreSQL: wrote lb_scenario and lb_result")

    summary = yearly_summary(households, scenario_table, result_table)
    if write_files:
        scenario_table.to_csv(CLEAN / "lb_scenario.csv", index=False)
        result_table.to_csv(CLEAN / "lb_result.csv", index=False)
        write_findings(summary, performance_factor)
    return households, scenario_table, result_table, summary


def main():
    settings = integrate.read_env_file()
    settings.update({key: os.environ[key] for key in ("POSTGRES_PORT", "MONGO_PORT") if key in os.environ})
    postgres = integrate.connect_postgres(settings)
    mongo_database = integrate.connect_mongo(settings)
    run(postgres, mongo_database)
    postgres.close()


if __name__ == "__main__":
    main()
