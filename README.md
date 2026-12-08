# Solarshare: Rooftop Solar and Household Equity

**Guiding question:** Would rooftop solar cut grid demand most for the households that need it most?

"Need it most" means households in the lowest-income socio-economic category of the
smart-meter dataset (the ACORN "Adversity" group), compared with the "Comfortable"
and "Affluent" groups.

Intro to Data Science final project, Theme 2: Household energy and solar.

## Sub-questions

1. How do consumption level and timing (daytime versus evening peak) differ across socio-economic groups?
2. How much of each group's demand could rooftop solar cover, by season?
3. How much does a home battery add to solar self-consumption and estimated savings?
4. How far does real inverter output fall short of modelled output, and how does that change the estimates?

A Beirut scenario and a Lebanon customer case (rationed state electricity plus a private
generator) are included as an extension. They use the London households under Beirut's
sunshine and are labelled as scenarios.

## Repository layout

| Folder | Contents |
| --- | --- |
| `data/raw/` | Untouched downloads (not committed) |
| `data/clean/` | Cleaned files produced by the cleaning scripts (not committed) |
| `scripts/` | `fetch_pvgis.py`, downloads the PVGIS solar series |
| `cleaning/` | Sampling, profiling and cleaning scripts, `data_profile.md`, `cleaning_log.md`, before/after figures |
| `sql/` | `schema.sql`, `load.sql`, `queries.sql`, `query_results.txt`, ER diagram, simulation and Lebanon schemas |

| `mongodb/` | `01_build_documents.py`, `schema.md`, `import.md`, `queries.js`, `query_results.txt` |
| `integration/` | Integration and simulation scripts, findings, PostgreSQL versus MongoDB comparison |
| `powerbi/` | `solar_equity.pbix`, PDF export of the pages, theme file |
| `report.pdf`, `slides.pdf` | Final report and presentation |

## Requirements

- Docker Desktop
- Python 3.10 or later
- Power BI Desktop (only to open the dashboard)

## How to reproduce

### 1. Get the data

1. Download [Smart Meters in London](https://www.kaggle.com/datasets/jeanmidev/smart-meters-in-london)
   from Kaggle and unzip it into `data/raw/london/`.
2. Download [Solar Power Generation Data](https://www.kaggle.com/datasets/anikannal/solar-power-generation-data)
   from Kaggle and unzip it into `data/raw/inverters/`.
3. Fetch modelled solar output for London and Beirut from the PVGIS API:

   ```
   pip install -r requirements.txt
   python scripts/fetch_pvgis.py
   ```

### 2. Start the databases

```
cp .env.example .env      # then set both passwords
docker compose up -d
docker compose ps         # both containers should be "running"
```

Ports on the host are set in `.env`. We use `POSTGRES_PORT=5433` and the default
`MONGO_PORT=27018`, because many Windows machines already have a PostgreSQL on 5432 or
a MongoDB on 27017. `sql/schema.sql` is applied automatically the first time the
PostgreSQL container starts.

### 3. Clean the data

```
python cleaning/01_sample_households.py
python cleaning/02_profile_data.py
python cleaning/03_clean_data.py
```

The first script samples 500 households (seed 42). The second writes
`cleaning/data_profile.md`. The third writes the cleaned files to `data/clean/`, the log
to `cleaning/cleaning_log.md` and three figures to `cleaning/figures/`. The London steps
read a very large file and take several minutes.

### 4. Load and query PostgreSQL

Replace `solar` and `solar_equity` if you changed the user or database name in `.env`.

```
docker compose exec -T postgres psql -U solar -d solar_equity -f /dev/stdin < sql/load.sql
docker compose exec -T postgres psql -U solar -d solar_equity -f /dev/stdin < sql/queries.sql
```

In PowerShell use `Get-Content sql/load.sql | docker compose exec -T postgres psql -U solar -d solar_equity`.
`load.sql` ends by printing the row count of each table (reading_hourly: 4,371,602).

The ER diagram (`sql/er_diagram.png`) shows the seven source tables in `schema.sql`. The
tables in `simulation_schema.sql` and `lebanon_schema.sql` hold derived results; the
integration scripts in step 6 create and fill them.

### 5. Build, import and query MongoDB

```
python mongodb/01_build_documents.py
```

Then follow `mongodb/import.md`. It runs `mongoimport` inside the container for
`solar_systems` (46 documents) and `solar_daily` (2,194 documents), and then:

```
docker compose cp mongodb/queries.js mongo:/tmp/queries.js
docker compose exec mongo mongosh -u <user> -p --authenticationDatabase admin solar_equity /tmp/queries.js
```

### 6. Integrate and simulate

```
python integration/01_integrate_and_simulate.py
python integration/02_plot_combined_profile.py
python integration/03_lebanon_outage_simulation.py
```

The first script reads demand from PostgreSQL and solar output from MongoDB, runs 96
scenarios and writes the results to PostgreSQL (`sim_scenario`, `sim_result`,
`solar_profile`) and to `integration/findings.md`. The third runs the Lebanon case and
writes `lb_scenario`, `lb_result` and `integration/lebanon_findings.md`.

### 7. Open the dashboard

Open `powerbi/solar_equity.pbix` in Power BI Desktop. The data is imported, so the file
opens without the databases. To refresh it, the PostgreSQL container must be running on
`localhost:5433`. `powerbi/solar_equity.pdf` is an export of every page.

## Data sources

| Source | Provider | Store |
| --- | --- | --- |
| Smart Meters in London | UK Power Networks, via Kaggle | PostgreSQL |
| PVGIS 5.3 hourly radiation API | EU Joint Research Centre | MongoDB |
| Solar Power Generation Data | Kaggle | MongoDB |

Raw and cleaned data are not committed because of their size. Steps 1 and 3 recreate them.
