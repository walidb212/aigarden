# AI Garden OS

AI Garden OS est un pilote d'irrigation pour Raspberry Pi organise autour d'un pipeline deterministic:

`raw sensor -> calibration -> VWC -> modele agronomique -> bilan hydrique -> regles -> safety -> commande -> conseil IA`

Le LLM ne decide plus ni l'action ni le volume. Il ne produit que `raison` et `conseil`.

## Ce qui a ete implemente

- calibration explicite du capteur sol via `raw -> VWC`
- profils plantes par stades (`initial`, `mid`, `late`)
- zone runtime mono-zone mais schema deja multi-zone compatible avec `zone_001`
- calculs `FC`, `WP`, `AW`, deficit racinaire, `ET0`, `ETc`
- routage `ET0` par strategie: `simple`, `fao56`, `simple_fallback`
- separation stricte `recommended_irrigation_ml` vs `applied_irrigation_ml`
- regles safety appliquees avant commande pompe
- persistence SQLite pour zones, calibrations, telemetry, decisions
- dashboard mis a jour avec `plant_stage`, raw capteur, qualite de mesure, safety cap

## Architecture

### `domain/models.py`

Dataclasses canon:

- `WeatherSnapshot`
- `SensorCalibration`
- `SensorSnapshot`
- `ZoneConfig`
- `HardwareConfig`
- `DecisionResult`
- `PumpResult`

### `agronomy/plant_profiles.json`

Catalogue agronomique par plante et par stade:

- `root_depth_cm`
- `notes`
- `stages.initial|mid|late.kc`
- `optimal_aw_min_pct`
- `optimal_aw_max_pct`
- `stress_aw_pct`
- `target_aw_pct`

### `agronomy/soil_profiles.json`

Profils sols:

- `field_capacity_vwc_pct`
- `wilting_point_vwc_pct`

### `core/agronomy_model.py`

Responsable de:

- resoudre `plant_type + plant_stage`
- appliquer un `root_depth_override_cm`
- calculer `available_water_pct`
- calculer `available_water_mm`
- calculer `water_stress`
- calculer `target_deficit_mm`

### `core/water_balance_model.py`

Responsable de:

- `estimate_et0_simple(weather)`
- `estimate_et0_fao56(weather)`
- `estimate_et0(weather, strategy=...)`
- `estimate_etc(et0, kc)`
- conversions `mm <-> ml`
- conversion `mm -> delta VWC`

Heuristique ET0 actuelle:

```text
et0 = 1.0 + 0.10*temp_ext + 0.03*wind_kmph + 0.15*uv_index - 0.02*humidity_ext
```

### `core/decision_engine.py`

Responsable de:

- produire l'analyse agronomique a partir d'un `SensorSnapshot`
- calculer l'urgence
- emettre la recommandation deterministic avant safety

### `core/safety_rules.py`

Responsable de:

- `max_cycle_limit`
- `max_daily_limit`
- `reservoir_empty`
- `stale_reading`
- `out_of_range`
- `missing`
- `flatline`
- `too_many_close_waters`

Le recommande est historise meme si la commande appliquee est coupee.

### `hardware/`

- `interfaces.py`: contrats `SensorReader` et `PumpController`
- `calibration.py`: interpolation `raw_to_vwc`
- `sensors_simulated.py`: simulation coherente raw/VWC
- `sensors_gpio.py`: lecture MCP3008 + DHT22 avec fallback propre hors Pi
- `pump_simulated.py`: pompe simulee
- `pump_gpio.py`: driver relais GPIO avec garde read-only
- `sensors.py`, `pump.py`: factories selon `HARDWARE_MODE`

### `storage/db.py`

SQLite est la source de verite.

Tables:

- `settings`
- `zones`
- `sensor_calibrations`
- `calibration_samples`
- `telemetry`
- `decisions`

La migration depuis l'ancien schema est automatique:

- creation de `zone_001`
- backfill `sensor_id=soil_main`
- initialisation `plant_stage=mid`
- creation d'une calibration par defaut

### `ai_engine.py`

Responsable de:

- recuperer la meteo `wttr.in`
- construire le contexte agronomique
- appeler `decision_engine` puis `safety_rules`
- demander au LLM uniquement `raison` et `conseil`

### `dashboard.py`

Serveur Flask + Socket.IO:

- boucle periodique
- persistence cycle par cycle
- API config/calibration/hardware
- wizard de calibration sec/eau
- export CSV `telemetry` et `decisions`
- arrosage manuel bloque en `gpio + read_only_mode`
- lecture des etats depuis SQLite

## Definitions

- `VWC`: volumetric water content, humidite volumique du sol
- `FC`: field capacity
- `WP`: wilting point
- `AW`: eau disponible entre `WP` et `FC`
- `ET0`: evapotranspiration de reference
- `ETc`: evapotranspiration de culture, `ET0 * Kc`

Formule utilisee pour `AW%`:

```text
AW% = clamp((VWC - WP) / (FC - WP) * 100, 0, 100)
```

## API

Routes conservees:

- `GET /`
- `GET /api/history`
- `GET /api/state`
- `GET /api/config`
- `POST /api/config/plant`
- `POST /api/config/soil`
- `POST /api/config/zone`
- `POST /api/manual-water`
- `GET /health`

Nouvelles routes:

- `POST /api/config/stage`
- `POST /api/config/hardware`
- `GET /api/calibration`
- `POST /api/calibration`
- `POST /api/calibration/capture-dry`
- `POST /api/calibration/capture-wet`
- `POST /api/calibration/apply`
- `GET /api/export/telemetry.csv`
- `GET /api/export/decisions.csv`

## Installation

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -r requirements-pi.txt
```

Creer ensuite `.env` a partir de `.env.example`.

## Variables utiles

Les plus importantes:

- `OPENROUTER_API_KEY`
- `CITY`
- `TIMEZONE`
- `SIMULATION`
- `HARDWARE_MODE`
- `READ_ONLY_MODE`
- `SPI_CHANNEL`
- `DHT_ENABLED`
- `DHT_GPIO_PIN`
- `PUMP_GPIO_PIN`
- `PUMP_ACTIVE_LOW`
- `AI_LOOP_INTERVAL_SECONDS`
- `DB_PATH`
- `PLANT_TYPE`
- `PLANT_STAGE`
- `DEFAULT_SOIL_TYPE`
- `ZONE_AREA_M2`
- `ET0_STRATEGY`
- `SOIL_SENSOR_DRY_RAW`
- `SOIL_SENSOR_WET_RAW`

## Lancement

```powershell
python app.py
```

Puis ouvrir `http://127.0.0.1:5000`.

## Tests

Execution:

```powershell
python -m unittest discover -s tests -v
```

La couverture inclut:

- calculs AW sur `sandy`, `loam`, `clay`
- resolution de profil par `plant_stage`
- routage `ET0 simple/fao56/fallback`
- caps safety et flags critiques
- non regression LLM
- integration Flask + SQLite + calibration + stage
- migration de l'ancien schema vers `zone_001`

## Etat actuel

- runtime toujours mono-zone, via `zone_001`
- le mode reel est prevu en lecture seule par defaut
- le dashboard expose un wizard de calibration sec/eau
- `deploy/aigarden.service`, `deploy/aigarden.logrotate` et `scripts/backup_sqlite.sh` preparen l'exploitation Pi
- le moteur est pret pour brancher de vraies donnees terrain
