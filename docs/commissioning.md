# Commissioning Raspberry Pi

Runbook court pour la reception du hardware. Objectif: valider `MCP3008 + DHT22 + relais` sans activer l'irrigation auto.

## 1. Prerequis

Verifier sur le Pi:

```bash
python --version
test -d .venv && echo ".venv OK"
test -f .env && echo ".env OK"
test -f requirements.txt && echo "requirements.txt OK"
test -f requirements-pi.txt && echo "requirements-pi.txt OK"
```

Installer les dependances:

```bash
source .venv/bin/activate
pip install -r requirements.txt -r requirements-pi.txt
```

## 2. Activer SPI

```bash
sudo raspi-config nonint do_spi 0
ls /dev/spidev*
```

Attendu: au moins `/dev/spidev0.0`.

## 3. Branchement V1

- `MCP3008` sur `SPI0` avec `CE0`
- capteur sol analogique sur `CH0`
- `DHT22` sur `GPIO4`
- relais pompe sur `GPIO17`

## 4. Lancer en mode reel lecture seule

Variables a verifier dans `.env`:

```bash
HARDWARE_MODE=gpio
READ_ONLY_MODE=true
GPIO_VALIDATE_STUB=false
SPI_CHANNEL=0
DHT_ENABLED=true
DHT_GPIO_PIN=4
PUMP_GPIO_PIN=17
PUMP_ACTIVE_LOW=true
```

Lancer l'app:

```bash
source .venv/bin/activate
python app.py
```

Verifier la sante:

```bash
curl http://127.0.0.1:5000/health
```

## 5. Sequence jour J

1. Verifier `/health`
2. Lire une valeur raw sol stable dans le dashboard
3. Capturer `dry`
4. Capturer `wet`
5. Appliquer la calibration
6. Verifier que la `VWC` est cohérente
7. Rester `24h` en `read_only_mode=true`
8. Tester ensuite le `DHT22`
9. Tester la pompe manuellement seulement apres validation lecture seule

## 6. Lecture des erreurs attendues

- `read_error`: lecture impossible ou driver absent
- `out_of_range`: raw hors plage de calibration
- `flatline`: capteur probablement bloque ou lecture figee
- `read_only_mode`: commande pompe refusee volontairement
- `driver_error`: echec driver GPIO/SPI/DHT/relais

## 7. Ordre de validation recommande

Jour 1:
- capteur sol seulement
- raw stable

Jour 2:
- calibration `dry` / `wet`
- validation `raw -> VWC`

Jour 3:
- DHT22

Jour 4:
- pipeline complet en lecture seule

Jour 5:
- pompe manuelle

Ne pas activer l'irrigation automatique avant:
- raw stable
- calibration valide
- `/health` propre
- aucun `read_error` ou `driver_error` persistant
