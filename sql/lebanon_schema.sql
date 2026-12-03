-- lebanon_schema.sql
-- Tables written by integration/03_lebanon_outage_simulation.py and read by Power BI.
--
--   lb_scenario   one row per Lebanon what-if scenario: hours of state electricity
--                 per day, panel size, battery size, and the package name if it is
--                 one of the three offers
--   lb_result     the outcome of each scenario for each household and season
--
-- The script runs this file itself; it can be re-run.

DROP TABLE IF EXISTS lb_result, lb_scenario CASCADE;

CREATE TABLE lb_scenario (
    scenario_id  SMALLINT PRIMARY KEY,
    grid_hours   SMALLINT NOT NULL CHECK (grid_hours IN (4, 8, 12, 24)),   -- state electricity per day
    panel_kwp    NUMERIC(4, 1) NOT NULL CHECK (panel_kwp >= 0),            -- 0 = no solar (baseline)
    battery_kwh  NUMERIC(4, 1) NOT NULL CHECK (battery_kwh >= 0),
    package      VARCHAR(10) NOT NULL
                 CHECK (package IN ('No solar', 'Starter', 'Standard', 'Premium', 'Custom')),
    UNIQUE (grid_hours, panel_kwp, battery_kwh)
);

CREATE TABLE lb_result (
    scenario_id       SMALLINT NOT NULL REFERENCES lb_scenario (scenario_id),
    household_id      CHAR(9)  NOT NULL REFERENCES household (household_id),
    season            VARCHAR(6) NOT NULL CHECK (season IN ('Winter', 'Spring', 'Summer', 'Autumn')),
    demand_kwh        NUMERIC(10, 3) NOT NULL CHECK (demand_kwh >= 0),
    solar_kwh         NUMERIC(10, 3) NOT NULL CHECK (solar_kwh >= 0),          -- generated
    solar_used_kwh    NUMERIC(10, 3) NOT NULL CHECK (solar_used_kwh >= 0),     -- used at home, directly or via battery
    edl_tier1_kwh     NUMERIC(10, 3) NOT NULL CHECK (edl_tier1_kwh >= 0),      -- state electricity, first 100 kWh of each month
    edl_tier2_kwh     NUMERIC(10, 3) NOT NULL CHECK (edl_tier2_kwh >= 0),      -- state electricity above 100 kWh a month
    generator_kwh     NUMERIC(10, 3) NOT NULL CHECK (generator_kwh >= 0),      -- bought from the private generator
    unused_solar_kwh  NUMERIC(10, 3) NOT NULL CHECK (unused_solar_kwh >= 0),   -- surplus with nowhere to go
    PRIMARY KEY (scenario_id, household_id, season)
);
