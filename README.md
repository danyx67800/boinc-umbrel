# BOINC Umbrel

[![CI](https://github.com/danyx67800/boinc-umbrel/actions/workflows/ci.yml/badge.svg)](https://github.com/danyx67800/boinc-umbrel/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/danyx67800/boinc-umbrel)](https://github.com/danyx67800/boinc-umbrel/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Client **BOINC** completo per **UmbrelOS**: fa girare il calcolo volontario (Einstein@Home, Rosetta@home, World Community Grid e gli altri progetti BOINC) sul tuo server Umbrel e lo gestisci tutto dal browser, senza riga di comando.

![Dashboard di BOINC Umbrel](gallery/01-dashboard.png)

## Caratteristiche

- **Wizard di primo avvio**: scegli un progetto dall'elenco ufficiale BOINC (con descrizione, categoria e compatibilità con il server) e accedi con email/password BOINC, weak key oppure registrazione.
- **Dashboard**: stato del client, task attivi/in coda/completati, avanzamento, tempo stimato, crediti per progetto e totali, grafico CPU/RAM/temperatura nel tempo.
- **Progetti**: aggiungi, rimuovi, sospendi/riprendi, aggiorna, reset e modifica la priorità (resource share) dei progetti.
- **Task**: sospendi, riprendi, interrompi e apri i dettagli di ogni task attivo o completato.
- **Limiti di risorse**: percentuale CPU, numero di core, RAM massima, spazio disco, orari di attività, calcolo solo quando il dispositivo è inattivo, limiti di banda, pausa per temperatura alta e rilevamento GPU.
- **Log e diagnostica**: event log del client con filtri per livello, progetto e testo, più copia degli ultimi messaggi.
- **Notifiche**: eventi per task completati, errori e progetti bloccati; notifiche browser opzionali quando il pannello è aperto.
- **Impostazioni**: tema scuro/chiaro, italiano/inglese, esportazione e importazione della configurazione in JSON.
- **Aggiornamenti OTA**: il pannello controlla le release GitHub e mostra versione disponibile e changelog.

Altre schermate: [Progetti](gallery/02-projects.png) · [Risorse](gallery/03-resources.png) · [Impostazioni](gallery/04-settings.png) · [Task](gallery/05-tasks.png)

## Architettura

```
UmbrelOS (app_proxy, autenticazione Umbrel, porta 31415)
        │
        ▼
  pannello FastAPI  ──GUI RPC (rete interna Docker, password)──▶  BOINC client ufficiale
  (porta 8080)                                                     (porta 31416, non pubblicata)
```

- **`boinc`**: immagine ufficiale `boinc/client`, ricompilata come manifest list multi-architettura (`linux/amd64` + `linux/arm64`) su GHCR. Nessuna porta è pubblicata sull'host: la GUI RPC è raggiungibile solo sulla rete interna Docker.
- **`panel`**: pannello Python (FastAPI + `httpx`) con frontend statico in JavaScript vanilla (ES modules, CSS e SVG scritti a mano, nessuna CDN). Parla con BOINC solo tramite protocollo GUI RPC; non lancia comandi shell con input dell'utente.
- **`app_proxy`**: esposto da UmbrelOS con la sua autenticazione; inoltra al pannello sulla porta 8080.
- Dati persistenti in `${APP_DATA_DIR}/data/boinc` (client BOINC), `${APP_DATA_DIR}/data/panel` (stato del pannello) e `${APP_DATA_DIR}/data/secrets` (password RPC).

### Scelte tecniche

- **Password GUI RPC**: `boinc-umbrel/exports.sh` genera al primo avvio 32 byte casuali (`/dev/urandom`), li salva in `${APP_DATA_DIR}/data/secrets/gui_rpc_password` (cartella `700`, file `600`) e li passa ai container tramite variabile d'ambiente. Il client BOINC la scrive in `gui_rpc_auth.cfg` all'avvio.
- **Resource share**: il protocollo BOINC non offre un setter RPC per la priorità dei progetti. Il pannello riscrive in modo atomico `<resource_share>` nel file `account_*.xml` del progetto e invia `<quit/>` al client; il container BOINC viene riavviato da Docker e ricarica il valore. La modifica è validata (1–10000) e non tocca né crediti né risultati.
- **Calcolo solo quando il dispositivo è inattivo**: imposta `run_if_user_active=0` nelle preferenze BOINC e un supervisore nel pannello campiona `/proc/stat`; se la CPU dell'host è occupata mette in pausa il calcolo (`set_run_mode never`) e lo riprende (`auto`) quando torna libera.
- **Protezione termica**: il pannello legge i sensori in `/sys/class/thermal` (se leggibili); sopra la soglia sceglie la pausa e riprende solo dopo 3 °C di isteresi. Se non c'è nessun sensore, la funzione resta disattivata e lo segnala nell'interfaccia.
- **GPU**: chiede il permesso `GPU` di UmbrelOS e rileva le GPU tramite il client BOINC; se non ce ne sono, la sezione mostra un avviso e il calcolo resta su CPU.
- **Sicurezza**: container con utente non root `1000:1000`, filesystem in sola lettura, `/tmp` in tmpfs, `cap_drop: ALL`, `no-new-privileges`, validazione di ogni input e risposte JSON uniformi. Il pannello non modifica crediti, risultati o file di lavoro.
- **Elaborazione del catalogo progetti**: usa `<get_all_projects_list/>` del client BOINC; se non disponibile (es. client non ancora connesso) usa l'elenco incluso nel pannello (`panel/data/projects_fallback.xml`).

## Installazione su UmbrelOS (store community)

Il repository è anche un **Community App Store** Umbrel (`umbrel-app-store.yml` nella radice + cartella app `boinc-umbrel/`).

1. Apri **App Store** su UmbrelOS.
2. Apri il menu **Community App Stores** (icona o menu a tre puntini nella parte alta dello store) e scegli **Add Community App Store**.
3. Inserisci l'URL del repository:
   `https://github.com/danyx67800/boinc-umbrel`
4. Conferma. Lo store mostra l'app **BOINC Umbrel** (categoria Automation).
5. Installa **BOINC Umbrel**. UmbrelOS chiede il permesso **GPU** (serve solo se il server espone una GPU; puoi anche non averne una).
6. Apri l'app dalla dashboard di Umbrel: al primo avvio parte il wizard di configurazione.

In alternativa puoi testare il pacchetto manualmente con Docker Compose (vedi [Sviluppo e test](#sviluppo-e-test)).

## Configurazione

Al primo avvio il pannello apre il wizard (un progetto per volta):

1. **Progetto**: cerca o filtra per categoria (Biologia e medicina, Fisica e astronomia, Matematica e informatica, Scienze della Terra, Multidisciplinare). L'elenco segnala i progetti compatibili con l'architettura del server (Linux x64 / Linux ARM64) e quelli con applicazioni GPU.
2. **Account**: scegli uno dei tre metodi:
   - *Ho già un account*: email e password BOINC; il pannello recupera la chiave account dal progetto e collega il client.
   - *Usa una weak key*: incolli la chiave account (32 caratteri) dal profilo del progetto.
   - *Crea un nuovo account*: registrazione dal client BOINC; alcuni progetti la disabilitano e il pannello lo segnala.
3. **Fine**: il progetto viene collegato e puoi aggiungerne altri o andare alla dashboard.

Puoi riaprire il wizard in qualsiasi momento da **Progetti → Aggiungi progetto** o da **Impostazioni → Apri wizard**.

### Limiti di risorse

La pagina **Risorse** applica le modifiche subito tramite `global_prefs_override.xml` (GUI RPC):

- percentuale CPU e numero massimo di core;
- RAM massima e limiti disco (percentuale, GB massimi, spazio libero minimo);
- orari di attività (anche a cavallo della mezzanotte, ora locale del container BOINC, di solito UTC);
- calcolo sempre oppure solo quando il dispositivo è inattivo (con soglia di carico CPU e attesa);
- pausa termica con soglia in °C e isteresi di 3 °C;
- limiti upload/download (KB/s) e trasferimento giornaliero (MB);
- uso della GPU.

## Aggiornamenti OTA

- Il pannello confronta la versione dell'app (`APP_VERSION`, impostata nel compose) con l'ultima release GitHub del repository (`/releases/latest`), con cache e controllo manuale da **Impostazioni → Controlla aggiornamenti**. Se c'è una versione nuova mostra un banner con changelog e il link alla release.
- L'aggiornamento dell'app si fa da **UmbrelOS** (aggiorna lo store community / reinstalla la nuova versione). I dati BOINC restano in `${APP_DATA_DIR}/data`.
- Le immagini Docker sono pubblicate su GHCR solo da GitHub Actions, multi-architettura (`linux/amd64` e `linux/arm64`), con tag semantico e digest fissato in `boinc-umbrel/docker-compose.yml`.

### Processo di rilascio (manutentore)

1. Avvia il workflow **Publish images** con `workflow_dispatch` e la versione (es. `0.2.0`): costruisce e pubblica `panel:vX.Y.Z` e il manifest multi-arch `boinc:vX.Y.Z`, poi stampa i digest.
2. Aggiorna `boinc-umbrel/docker-compose.yml` con `immagine:vX.Y.Z@sha256:...` per entrambi i servizi, `version` in `boinc-umbrel/umbrel-app.yml` e aggiungi `.github/release-notes/vX.Y.Z.md`.
3. Commit e push su `main`; attendi la CI verde (backend, frontend, lint Umbrel con verifica immagini, compose).
4. Crea e pusha il tag `vX.Y.Z`. Il workflow **Publish images** verifica che i digest nel compose corrispondano alle immagini pubblicate e crea la GitHub Release con le note.

## Risoluzione problemi

- **Il pannello dice "BOINC non connesso"**: il client può impiegare qualche secondo all'avvio. Controlla i log del pannello e del container `boinc`; verifica che il volume `${APP_DATA_DIR}/data/boinc` sia scrivibile dall'utente `1000:1000` (l'hook `pre-start` lo prepara a ogni avvio).
- **Collegamento progetto fallito**: controlla email/password o weak key, e i log del client. Se un progetto rifiuta la registrazione, usa il sito del progetto per creare l'account e poi collegati con email/password o weak key.
- **Modifica priorità non applicata**: la modifica richiede il riavvio del container BOINC (circa 5–10 secondi); ricarica la dashboard dopo qualche secondo.
- **Nessuna lettura della temperatura**: i sensori `/sys/class/thermal` non sono sempre esposti dentro il container. La protezione termica resta disattivata senza errori.
- **GPU non rilevata**: verifica che UmbrelOS esponga la GPU al container (permesso `GPU` concesso all'installazione) e che il progetto scelto abbia applicazioni GPU. Senza GPU il calcolo continua su CPU.
- **Password RPC persa o da rigenerare**: ferma l'app, elimina `${APP_DATA_DIR}/data/secrets/gui_rpc_password`, riavvia: `exports.sh` genera una nuova password e il client la riscrive in `gui_rpc_auth.cfg`. Non serve configurare nulla a mano.
- **Aggiornamento non rilevato**: GitHub limita le richieste anonime (60/ora per IP). Il pannello tiene il risultato in cache; riprova più tardi o usa "Controlla aggiornamenti".

## Sviluppo e test

Requisiti: Python 3.12, Node.js 22+ (solo per i controlli frontend), Docker (per lo smoke test).

```bash
python3 -m venv .venv
.venv/bin/pip install -r panel/requirements-dev.txt

# Backend
.venv/bin/ruff check panel scripts
.venv/bin/python -m pytest panel/tests -q

# Frontend (sintassi JS, parità i18n it/en, icone)
node scripts/check_frontend.mjs

# Pannello di anteprima con client BOINC simulato (dati demo, nessun accesso reale)
.venv/bin/python scripts/demo_server.py --port 18080
# poi apri http://127.0.0.1:18080
```

Test e verifica eseguiti in questo repository:

- **Backend**: 38 test pytest con un server GUI RPC finto (autenticazione, polling, progetti, task, preferenze, quote, metriche, notifiche, aggiornamenti, export/import, `exports.sh`).
- **Frontend**: controllo sintassi di tutti i moduli JS, 627 chiavi i18n allineate italiano/inglese, icone verificate; viste, wizard, tema chiaro/scuro, lingua, notifiche, modale aggiornamenti e layout desktop/mobile provati in un browser Chromium con il client simulato.
- **Umbrel**: lint ufficiale `getumbrel/umbrel-apps` (manifest, compose, `app_proxy`, hook, `exports.sh`, digest e piattaforme immagini) eseguito in CI; `docker compose config` valido.
- **Smoke test Docker**: avvio reale di `boinc` (immagine ufficiale, utente non root, filesystem in sola lettura) + `panel` con Compose su questo Mac ARM, con verifica di connessione RPC, dashboard, wizard, preferenze, log e persistenza.

### Cosa non è stato verificato in questo ambiente

- **Installazione reale su UmbrelOS**: `app_proxy`, autenticazione Umbrel, hook e permesso GPU sono verificati con lint e composizione locale, non su un server UmbrelOS vero.
- **Progetti BOINC reali su Internet**: collegamento, login e registrazione sono verificati contro un server GUI RPC simulato e il client locale; non è stato creato un account su un progetto pubblico reale.
- **GPU passthrough**: il rilevamento è verificato con dati simulati; non è stato provato su un host Umbrel con GPU NVIDIA/AMD reale.
- **Sensori termici dell'host**: letti con file simulati in `/sys/class/thermal`; su hardware reale dipende da cosa UmbrelOS espone al container.
- **Notifiche browser**: l'API Notification è implementata e il pannello mostra gli eventi; il permesso e la consegna effettiva dipendono dal browser e non sono stati provati con un promemoria reale.
- **Aggiornamento OTA end-to-end**: il controllo versione/changelog è provato con risposte GitHub simulate e reali della release; l'aggiornamento dell'app tramite UmbrelOS non è stato eseguito su un'installazione reale.
- **Pull su host amd64**: le immagini multi-arch sono costruite e verificate in GitHub Actions; lo smoke test locale è stato eseguito sull'architettura arm64 del Mac.

## Licenza

[MIT](LICENSE). BOINC è un progetto dell'Università della California, Berkeley; questa app non è affiliata a BOINC né a Umbrel.
