# Home Assistant + integrazione Meian sul Raspberry Pi 3B

Proof of concept. HA gira in Docker come stack a sé, accanto a telecamere e monitor
del router. L'integrazione `meian` e' vendorizzata (nessuna dipendenza esterna,
niente PyPI): basta copiarne la cartella dentro la config di HA.

## Prerequisiti (una volta)

```bash
# Docker + plugin compose, se non ci sono gia'
docker --version && docker compose version
# porta 8123 libera? (deve stampare nulla)
sudo ss -tlnp | grep 8123 || echo "8123 libera"
```

Il Pi 3B ha 1 GB condiviso. Consigliato alzare lo swap prima di partire, cosi'
un picco di HA non fa uccidere le telecamere:

```bash
# zram (preferito) oppure swapfile classico:
sudo dphys-swapfile swapoff 2>/dev/null || true
sudo sed -i 's/^#\?CONF_SWAPSIZE=.*/CONF_SWAPSIZE=512/' /etc/dphys-swapfile
sudo dphys-swapfile setup && sudo dphys-swapfile swapon
free -h
```

## Installazione

```bash
# 1. cartella dello stack (separata da quelle esistenti)
mkdir -p ~/homeassistant && cd ~/homeassistant

# 2. porta qui docker-compose.yml (questo file) e crea la config
mkdir -p config/custom_components

# 3. porta l'integrazione dentro la config di HA.
#    Se hai il repo sul Pi:
#       cp -r /percorso/aiomeian/custom_components/meian ~/homeassistant/config/custom_components/
#    Altrimenti da un'altra macchina (vedi "Copiare l'integrazione" sotto).

# 4. avvia
docker compose up -d

# 5. segui il primo avvio (lento sul Pi 3B: diversi minuti)
docker compose logs -f
#   pronto quando vedi righe tipo "Home Assistant initialized" / "Starting Home Assistant"
```

Poi apri `http://<IP-DEL-PI>:8123` e crea l'utente amministratore.

## Copiare l'integrazione da un'altra macchina

Dalla radice del repo `aiomeian`, verso il Pi:

```bash
# la cartella meian/ contiene gia' aiomeian/ vendorizzato: si copia tutta
scp -r custom_components/meian  utente@<IP-DEL-PI>:~/homeassistant/config/custom_components/
```

Struttura attesa sul Pi:

```
~/homeassistant/
  docker-compose.yml
  config/
    custom_components/
      meian/
        __init__.py
        manifest.json        # requirements: []  -> zero dipendenze
        aiomeian/            # libreria vendorizzata
        ...
```

Dopo aver copiato l'integrazione a HA gia' avviato:

```bash
docker compose restart
```

## Verifiche utili

```bash
docker compose ps
docker stats --no-stream homeassistant     # RAM usata: sul Pi 3B tienila d'occhio
docker compose logs --tail=100 homeassistant | grep -i meian
```

## Aggiornare l'integrazione in futuro

Ricopia la cartella e riavvia:

```bash
scp -r custom_components/meian utente@<IP-DEL-PI>:~/homeassistant/config/custom_components/
ssh utente@<IP-DEL-PI> 'cd ~/homeassistant && docker compose restart'
```

> Nota: la cartella `meian/aiomeian/` e' una copia di `src/aiomeian`. In repo un
> test (`tests/test_vendored.py`) verifica che le due restino identiche.
