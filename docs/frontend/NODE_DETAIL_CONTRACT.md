# NodeGarden — Node Detail Alpha Contract

> [P6.4 route and presentation changes](Frontend_Information_Architecture.md#p64--living-home-and-details) apply to this contract. Earlier layout and route descriptions remain here for context.

> Status: **Frozen Alpha contract**
>
> Route: `/nodes/:nodeId`
>
> Stand: 2026-08-09 · P6.3-Kandidat vom 22.12.2026 in §§20–22 und 37
>
> Scope: Produkt, Daten, Interaktion, Integration, Accessibility und technische Voraussetzungen der Node-Detail-Seite

Dieser Contract formalisiert die Entscheidungen aus dem Node Detail Recovery Probe und dem Backend & Integration Contract Probe. Er ist für Node Detail Alpha eingefroren und bildet die verbindliche Produkt-/Daten-/Integrationsgrundlage für die nachfolgenden Implementierungspässe.

## Herkunftskennzeichnung und Normsprache

| Kürzel | Bedeutung |
| --- | --- |
| **H** | historisch bestätigt |
| **V** | aus einem jüngeren Frozen Contract übernommen |
| **T** | technisch aus den vorhandenen Verträgen abgeleitet |
| **N** | in diesem Contract beziehungsweise seinem Auftrag neu entschieden |
| **D** | bewusst deferred |

`muss`, `darf`, `darf nicht`, `nur`, `bleibt` und `ist` sind normativ. Beispiele erweitern die Norm nicht stillschweigend. Mit **FROZEN ALPHA WIRE** markierte Shapes sind die kleinste konsistente technische Grenze und normativ.

## 1. Status and Scope

| Herkunft | Normative Regel |
| --- | --- |
| **N** | Diese Datei ist der vollständige, eingefrorene Alpha Contract. |
| **N** | Der Contract ist die verbindliche Zielsemantik und ersetzt keine Produkt-, Backend-, Firmware-, API- oder Testimplementierung; Pass A muss diese Zielsemantik erst herstellen. |
| **N** | Alpha umfasst den Node als Instrument, seine aktuelle Measurement-Evidenz, Vertrauensbedingungen, objektbezogene Arbeit und progressive technische Tiefe. |
| **D** | Alle in Abschnitt 49 genannten Punkte bleiben außerhalb dieses Vertrags. |

Quellenhierarchie bei Konflikten:

```text
jüngere explizite Produktentscheidung dieses Contract-Auftrags
> Frozen Overview-/Garden-Detail-Contracts
> historische explizit akzeptierte Node-Detail-Entscheidung
> historische JSX-Komposition
> aktueller produktiver Code
> Fixture-/Demo-Verhalten
```

Der aktuelle Code beweist den Implementierungsstand, aber nicht automatisch die Produktentscheidung. Historische JSX liefert Komposition, nicht aktuelle Tokens oder ungeprüfte Frontend-Heuristiken.

### 1.1 Superseded Decision Ledger

| ältere Entscheidung oder Progression | ersetzende Regel dieses Contracts |
| --- | --- |
| historische Pill „worst of readings and device“ und aktuelle React-`worstHealth()`-Heuristik | backend-owned Instrument Trust; out-of-range Reading verändert Trust nicht allein |
| historisch offene Urgency-Sortierung | stabile Applied-Inventory-Reihenfolge |
| historisch offener Tab-Name `Device` | Alpha-Name `Node Info` |
| historisch offene Calibration A/B | Old-vs-New Review before Apply |
| historisch offene Friendly Names | zentrale Hub Device-/Output-Metadata; keine lokale Title-Case-Heuristik |
| historische Annahme `usb_present` beweise Charging | Charging nur mit eigenem kanonischem Fakt |
| ältere Remove-Aussage „SQLite-History weg, Device rediscovered automatisch“ | historische Grow-Evidenz wird bewusst retained; physische Rediscovery ist ohne Reset/Reflash nicht garantiert |
| frühe produktive Tabs `Overview/Readings/Config/Diagnostics` | Applied-derived `Readings/Camera/Config/Node Info` |
| Board-Hero und Top-five Live Strip aus einer Zwischenprogression | ausdrücklich nicht Teil der kanonischen Komposition |
| heutiges Desired-Config-/Latest-Union-Inventar | ausschließlich Applied Inventory und kanonische 1:n-Output-Ableitung |

Jüngere Frozen Shared Contracts superseden außerdem lokale Rule-Editor-, Realtime-, Token-, Focus- und Navigationseigenheiten historischer JSX.

## 2. Page Role

| Herkunft | Normative Regel |
| --- | --- |
| **H** | Node Detail ist die tiefste reguläre Objekt-Ebene in `Overview → Garden Detail → Node Detail`. |
| **H** | Das Informationsatom ist ein einzelner Node als Instrument. |
| **H** | Die Metapher lautet „kneeling at the plant, finger in the water“: Hier wird Evidenz gelesen und das Instrument befragt. |
| **N** | Node Detail ist Destination, nicht Waypoint. Die Seite darf bis zur maximal verfügbaren technischen Tiefe führen. |
| **V** | Progressive Disclosure bleibt Pflicht; technische Tiefe darf den ersten Scan nicht überladen. |

Die Seite beantwortet drei Fragen in dieser Reihenfolge:

1. Kann ich diesem Node als Instrument und seiner Evidenz gerade vertrauen?
2. Welche konkrete Measurement-Evidenz liefert er?
3. Welche technische Erklärung oder Arbeit ist bei Bedarf verfügbar?

Node Detail ist eine A→B-Naht: Readings und verständliche Preconditions beginnen A-toned; Config, Diagnostics, History und Raw Evidence dürfen bewusst B-toned werden.

## 3. Source-of-Truth Rules

| Oberfläche | alleinige fachliche Autorität | verbotene Ersatzquelle |
| --- | --- | --- |
| Node Trust | backend-owned Node-Assessment | React-Worst-of, Alert-Counts, Farbe |
| Completeness | Applied Inventory + Hub Measurement State | Desired Config, Rules, History-Union |
| erwartete Measurements | Applied Revision + `derive_measurement_ids()` | sichtbare Latest Rows, Device Count |
| Reading State | Hub-Liveness `ok|stale|failed|unknown` | Browser-Timer, Node-Connectivity-Folding |
| Reading Health | Alert-/Rule-Lifecycle für ein frisches erwartetes Measurement | Trust oder Measurement State |
| Connectivity | Hub-Liveness | Client-Schwellen |
| Expected Check-in | öffentlicher Hub-Timestamp | Browser-Nachbau der Cadence |
| Tabs | Applied Capability/Config | Desired Config oder erste eingetroffene Daten |
| Friendly Metadata | zentrale Hub Device-/Output-Taxonomie | String-Splitting, lokale Labelmap |
| Config Reality | Applied Revision | Desired Payload bei Drift |
| Node-level Action Availability | `assessment.actions` | Button-spezifische React-Heuristik |
| target-/resource-specific Action Availability | jeweilige kanonische Device-, Command-, Measurement-, Camera- oder Rule-Ressource | nodeweiter Sammelstatus oder lokale Business-Heuristik |
| Realtime-Recovery | REST | angenommener WebSocket-Replay |

**V:** Status und sichtbarer Grund müssen aus derselben kanonischen Projektion stammen. Teilressourcen dürfen unabhängig laden und scheitern; ein Fehler darf keine Ersatzaggregation aktivieren.

## 4. Route and Provisioning Ownership

Alpha besitzt exakt diese Provisioning State Machine:

```text
discovered → onboarding → provisioned
```

| Zustand | kanonische Route |
| --- | --- |
| `discovered` | `/onboarding/:nodeId` |
| `onboarding` | `/onboarding/:nodeId` |
| `provisioned` | `/nodes/:nodeId` |

**N:** Ein direkter Aufruf von `/nodes/:nodeId` muss nach erfolgreichem Node-Read anhand des serverseitigen State routen. Vor dem Read darf kein Zustand geraten werden. `reprovisioning_required` wird aus Alpha entfernt und benötigt keine Migration. Eine spätere Wiedereinführung ist ein eigener Produkt- und Datenvertrag.

`404` bedeutet „Node nicht vorhanden“ und darf weder als Empty Node noch als Onboarding interpretiert werden.

## 5. Page Composition

Die kanonische Grundstruktur ist:

```text
Breadcrumb
Node Header
Trust / Preconditions / Evidence completeness

Tabs:
  Readings
  Camera       conditional
  Config
  Node Info
```

Nicht Teil der Seite sind:

- ein `Overview`-Tab;
- ein `Diagnostics`-Tab;
- ein Board-image Hero;
- ein Top-five Live-reading Strip;
- ein Measurement Card Grid.

**H/N:** `Node Info` ersetzt für Alpha den historisch nicht abschließend benannten Tab `Device`. Der erste **usable** Tab in kanonischer Reihenfolge ist Default; sichtbare unavailable Tabs zählen nicht als Default-Kandidaten und werden nicht automatisch aktiviert. Bei einem normalen Sensor-Node ist der Default `Readings`, bei einem Camera-only Node `Camera`, andernfalls `Config`.

## 6. Header

### 6.1 Breadcrumb und Identity

Das semantische Breadcrumb lautet:

```text
Overview › {Garden name} › {Node name}
```

`Overview` und Garden sind Links. Der aktuelle Node ist kein Link. Es gibt keine System-Detail-Route; System darf als nicht navigierbarer Kontext erscheinen.

Der Header enthält:

- Node Name;
- Garden-/System-Kontext;
- Identity Actions;
- Trust Verdict;
- nur relevante Preconditions;
- Evidence Completeness nur bei Abweichung oder Ungewissheit.

### 6.2 Identity Actions

**H:** Rename, Move, Find und Remove from Hub liegen im Identity-Menü. Camera, Config, Calibration und OTA sind keine Identity Actions. Normale technische Zustände bilden keine permanente Chipwand.

### 6.3 Law 11

**V:** Zeige die Abweichung, nicht die Norm. Bei `trust=reliable` und `completeness=complete` bleibt der Header ruhig und Readings dominieren. Eine ruhige Trust-Aussage ist zulässig; permanente Zeilen wie `Online ✓`, `Config in sync ✓` oder `Runtime normal ✓` sind verboten.

### 6.4 Gemeinsamer Handlungsbedarf ab P6.2

[O01](LIVING_ASSESSMENT.md) bestimmt das führende Urteil. Die technischen
Matrizen in §§7–11 gelten weiter für Gerätevertrauen, Erreichbarkeit und
Vollständigkeit. Der Kopf und die Reading-Zeilen nutzen `living` aus dem
gleichen Inventar. Der Hub liefert dieses Node-Urteil zusätzlich im
Assessment. `registration_id` in Snapshot, Inventory und Assessment
ergänzt die Revisionskorrelation. Bei Registrierungswechsel werden die
alten Fakten nicht dem Ersatzgerät zugeordnet. Bei Verbindungsverlust
erscheinen vorhandene Fakten nur noch als zuletzt bekannt.

## 7. Node Trust

Node Trust beantwortet ausschließlich:

> Kann ich diesem Node als Instrument und seiner vorhandenen Evidenz gerade vertrauen?

Öffentliche Status:

```text
reliable | attention | unreliable | unknown
```

### 7.1 Teilnahme

Trust-relevant sind nur backend-bestätigte Reliability-Fakten:

- Measurement read failure;
- Safe Mode;
- Connectivity-/Runtime- oder Device-Failure;
- Config-Evidence-Mismatch, wenn die Interpretation aktueller Evidenz nicht zur Applied Reality passt;
- kanonisch bestätigte unmittelbar drohende Power-Unterbrechung;
- weitere explizit versionierte Reliability Findings.

**N:** Battery Percent, Voltage, USB Presence und Power Policy dürfen einzeln oder kombiniert keinen Trust-Status im Frontend erzeugen. Power beeinflusst Trust ausschließlich über ein explizites backend-owned Reliability Finding, beispielsweise `power_failure_imminent`. Dieser Contract legt keinen numerischen Battery-Grenzwert für Trust fest.

**N:** Desired-vs-Applied Drift und `sync_status != in_sync` dürfen keinen Trust-Status im Frontend erzeugen. Config beeinflusst Trust ausschließlich über ein explizites backend-owned Finding wie `config_evidence_mismatch`, wenn die vorhandene Evidenz tatsächlich nicht zuverlässig entsprechend der Applied Reality interpretierbar ist.

Nicht Trust-relevant sind für sich allein:

- ein fachlich out-of-range gemessener Wert;
- schlechte RSSI;
- Never-reported;
- ein Info Alert;
- Desired-vs-Applied Drift ohne Evidenz-Mismatch;
- Browserheuristik.

### 7.2 Normative Komposition

**N — akzeptierte Alpha-Semantik**

1. `unreliable` gilt bei einem stärkeren Reliability Finding wie Safe Mode, kanonischem Device Failure oder `offline`. Vollständiger Measurement Failure gilt ausschließlich bei `expected_count > 0 AND failed_count = expected_count`; die leere Menge darf niemals durch vacuous truth zu `unreliable` führen.
2. `attention` gilt bei `failed_count > 0 AND failed_count < expected_count`, unabhängig davon, ob die übrigen Outputs `ok`, never-reported, `stale` oder `unknown` sind. Außerdem gilt `attention` bei `stale` Connectivity, bestätigtem `power_failure_imminent` oder bestätigtem `config_evidence_mismatch`, sofern kein `unreliable`-Prädikat greift.
3. `unknown` gilt, wenn keine aktuelle nutzbare Trust-Evidenz vorhanden ist und kein stärkeres Reliability Finding existiert. Insbesondere führen ausschließlich never-reported, ausschließlich `stale` oder ausschließlich `unknown` zu `unknown`, nicht zu Instrument Failure.
4. `reliable` gilt bei ausreichend aktueller kanonischer Evidence und ohne Reliability Finding. Für measurement-less Nodes gelten zusätzlich die Regeln in §7.3.

Damit gilt ausdrücklich:

```text
expected=3, failed=1, never_reported=2 → attention
all never reported                         → unknown
all expected Measurements stale, Connectivity online → unknown
all unknown                                → unknown
expected=0                                 → niemals Full Measurement Failure
```

Die Rangfolge lautet:

```text
unreliable > attention > unknown > reliable
```

Der Backend-Evaluator bestimmt zuerst den Trust Status anhand der Severity-Prädikate. Erst innerhalb des gewählten Status bestimmt er `primary_reason` anhand der Reason Priority. Ein Finding niedrigerer Severity darf den Status niemals wegen seiner Listenposition überschreiben.

Innerhalb einer Statusstufe lautet die deterministische Alpha-Priorität: Safe Mode, Device Failure, Offline, vollständiger Measurement Failure, partieller Measurement Failure, stale Connectivity, `config_evidence_mismatch`, `power_failure_imminent`, Assessment Unknown. `primary_reason`, `reasons[]` und Status stammen aus derselben Evaluation.

### 7.3 Measurement-less Trust

Measurement Inventory ist nicht die einzige mögliche Trust-Evidenz. Bei `coverage=known` und `expected_count=0` ist ein Node Trust-assessable, wenn:

- seine Applied Capability bekannt ist;
- Connectivity aktuell beurteilt werden kann;
- die für diese Capability erforderlichen Runtime-/Device-Fakten ausreichend vorliegen;
- kein stärkeres Reliability Finding existiert.

Dann ist `trust=reliable` möglich, während Completeness `not_applicable` bleibt. Bei einem Camera-only Node sind fehlende erste Frames allein kein Trust Failure. Ein kanonisch bestätigter Camera-/Capture-Failure darf als backend-owned Reliability Finding wirken; Severity wird nicht aus dem bloßen Ausbleiben eines Frames geraten. Dasselbe Modell gilt für andere measurement-less Capabilities wie spätere Actuators. Es wird keine künstliche Measurement Row erzeugt.

## 8. Evidence Completeness

Completeness beantwortet:

> Erhalte ich alle Evidenz, die dieser Applied Config zufolge existieren sollte?

Öffentliche Status:

```text
complete | incomplete | unknown | not_applicable
```

| Bedingung | Status |
| --- | --- |
| Applied Coverage nicht beweisbar | `unknown` |
| Applied Coverage bekannt, keine Measurements erwartet | `not_applicable` |
| alle erwarteten Measurements `ok` | `complete` |
| mindestens ein erwartetes Measurement `stale`, `failed`, `unknown` oder nie berichtet | `incomplete` |

Counts sind backend-owned:

```text
expected_count
reporting_count
never_reported_count
stale_count
failed_count
unknown_count
```

`reporting_count` zählt State `ok`. `never_reported_count` zählt `has_reported=false` unabhängig vom daraus resultierenden State. Die Counts dürfen sich deshalb semantisch überlappen; ihre Definition ist stabil und wird nicht zur Summenidentität umgedeutet.

Bei bekannter Coverage bilden die State Counts eine exklusive Partition:

```text
reporting_count + stale_count + failed_count + unknown_count = expected_count
```

`never_reported_count` ist ein überlappendes Overlay. Eine Row mit `has_reported=false,state=stale` erhöht sowohl `stale_count` als auch `never_reported_count`.

Completeness Primary Reasons werden in dieser jüngeren Shared-Reihenfolge gewählt: `measurement_failed`, `measurement_never_reported`, `measurement_stale`, `measurement_unknown`, Applied-Coverage-Unknown. Primary Reason und Status stammen aus derselben Completeness Evaluation.

Safe Mode wird innerhalb derselben Assessment-Auswertung normalisiert: Bei bekannter Coverage und `expected_count>0` werden erwartete Measurements nicht zugleich als aktuelle `ok`-Evidence behandelt und Completeness ist gemäß den normalisierten States `incomplete`. Bei bekannter Coverage und `expected_count=0` bleibt Completeness auch im Safe Mode `not_applicable`.

Ein separat älteres Inventory darf die normalisierte Assessment-Wahrheit nicht überschreiben. Bei Applied-Version-Mismatch greift §41. Auch bei gleicher Applied-Version kann ein vor dem Safe-Mode-Fakt erzeugtes oder nach Invalidation noch gecachtes Inventory nur als qualifizierte vorherige Evidenz sichtbar bleiben; aktuelle Reading Health wird bis zur Reconciliation unterdrückt. Das Frontend ändert dabei keine Inventory States und berechnet weder Trust noch Completeness neu.

`complete` und `not_applicable` bleiben im Header ruhig. `unknown` darf keine vollständige Coverage behaupten.

## 9. Trust / Completeness / Reading Matrix

| Fall | Trust | Completeness | Reading-Aussage |
| --- | --- | --- | --- |
| guter Wert, vollständige Evidenz | `reliable` | `complete` | `In range` |
| schlechter Wert, vollständige Evidenz | `reliable` | `complete` | `Attention`/`Critical` gemäß Reading Health |
| ein Output read failed, andere nutzbar | `attention` | `incomplete` | `Reading failed` am betroffenen Output |
| alle erwarteten Outputs read failed | `unreliable` | `incomplete` | `Reading failed` pro betroffenem Output |
| Never-reported, andere Evidenz nutzbar | unverändert durch Never-reported | `incomplete` | `Waiting for first reading` |
| erwartete Measurements, noch keine Measurement-Evidenz | `unknown`, sofern kein stärkerer Fakt | `incomplete` | Waiting-Zustände |
| measurement-less, bekannte assessable Capability | kann `reliable` sein | `not_applicable` | capability-spezifischer Empty-/Working-State |
| Safe Mode | `unreliable` | `incomplete` bei bekanntem Inventory und `expected_count>0`; `not_applicable` bei `expected_count=0`; sonst `unknown` | keine Plant-Health-Aussage |
| Applied Coverage unbekannt | `unknown`, sofern keine andere Beurteilbarkeit | `unknown` | Inventar nicht behaupten |
| Runtime unknown, frische gültige Readings | kann `reliable` bleiben | nach Inventory | Runtime separat unavailable |

Reading Health, Trust und Completeness dürfen weder denselben Statuschip teilen noch farblich als eine Achse erscheinen.

## 10. Preconditions

Historisch gesetzte Header-Preconditions sind:

```text
Freshness
Power
Signal
Config Drift
Missing Measurements
```

Connectivity und Runtime qualifizieren diese Aussagen. Normzustände sind ruhig. Jede sichtbare Abweichung muss sagen, was bekannt ist; ein nächster Schritt wird nur angeboten, wenn Action Availability ihn trägt.

## 11. Freshness / Connectivity

Autorität ist ausschließlich Hub-Liveness.

```text
online | stale | offline | unknown
```

`last_seen_at` ist Hub-Empfangszeit. `offline_since` ist nur bei `offline` gesetzt. Frontend darf relative Zeit darstellen, aber keine Liveness-Schwellen berechnen oder bei Ablauf eines Timers Connectivity ändern.

Sleep Schedule und aktuelle Sleep Phase sind separate Fakten und ersetzen Connectivity nicht. Die sichtbare Hauptaussage `Sleeping` ist ausschließlich bei `sleep_phase=sleeping` zulässig; der zugrunde liegende Connectivity-Wert bleibt für technische Evidenz erhalten. `stale` oder `offline` darf durch Sleeping-Copy nicht verdeckt werden und bleibt der stärkere aktuelle Connectivity-/Reliability-Fakt.

## 12. Expected Sleep / Next Check-in

Der Alpha-Countdown bedeutet:

```text
Next check-in expected in 17:42
```

Er bedeutet ausdrücklich nicht:

```text
Wakes in 17:42
```

### 12.1 Schedule und aktuelle Phase

**N:** Der Hub projiziert zwei getrennte Fakten:

```text
sleep_schedule: expected | not_expected | unknown
sleep_phase: awake | sleeping | unknown
expected_contact_interval_seconds: integer | null
next_expected_contact_at: UTC timestamp | null
```

`sleep_schedule` beantwortet, ob periodischer Sleep ein kanonisch erwartetes Betriebsverhalten ist. `sleep_phase` beantwortet, in welcher aktuellen Betriebsphase sich die Node nach kanonischem Hubwissen befindet.

| belegter Betriebszustand | `sleep_schedule` | `sleep_phase` |
| --- | --- | --- |
| wired + continuous | `not_expected` | `awake` bei kanonisch bestätigter Aktivität, sonst `unknown` |
| battery, aber kein funktionierender periodischer Sleep | `unknown` | gemäß tatsächlichem Hubwissen |
| unterstützter periodischer Deep-Sleep-Betrieb direkt nach Check-in | `expected` | `awake` |
| derselbe Betrieb nach bestätigtem Sleep-Übergang | `expected` | `sleeping` |

Weder `power_policy=battery` noch der pauschale Alias `battery → runtime_mode=sleep_cycle` beweisen Schedule oder Phase. `sleep_schedule=expected` allein erlaubt keine Sleeping-Copy. Fehlt ein kanonischer aktueller Phasenbeweis, ist `sleep_phase=unknown`.

### 12.2 Nominaler Check-in

`expected_contact_interval_seconds` und `next_expected_contact_at` stammen aus der kanonischen tatsächlich angewandten Node-Scheduler-/Cadence-Semantik des Hub-/Firmware-Vertrags. Verboten sind Desired Config, Client-`min()`/`max()` über Device-Intervalle, Liveness Threshold, Grace und Offline Multiplier.

Kann der Hub keinen eindeutigen nominalen Check-in bestimmen, sind beide Felder null und der Countdown entfällt. Der bestehende Liveness Threshold ist ausdrücklich kein nominales Check-in-Intervall und darf weder umbenannt noch wiederverwendet werden.

Die Alpha-Projektion ist keine garantierte physische Wake-Time. `next_expected_contact_at` bleibt die nominale Hub-Erwartung.

### 12.3 Countdown-Lifecycle

- Der Client darf ausschließlich den gelieferten UTC-Timestamp gegen die aktuelle Uhr als Countdown formatieren.
- Bei null Sekunden lautet die Copy `Expected now`.
- Der Client darf danach nicht selbst auf stale oder offline wechseln.
- Ein neuer REST-Read oder Runtime-/Connectivity-Event ersetzt den Timestamp.
- Reconnect führt zu REST-Reconciliation.
- Fehlt der Timestamp bei `sleep_phase=sleeping` und `sleep_schedule=expected`, lautet die Aussage sinngemäß `Sleeping — This node will check in periodically.` Bei unbekanntem Schedule entfällt die Periodizitätsbehauptung.

## 13. Signal

Header zeigt eine zentrale Signal-Class als Bars; Node Info zeigt zusätzlich dBm. Signal ist erklärende Precondition und verändert Trust nicht allein.

**N — akzeptierte Alpha-Entscheidung:**

| RSSI | `signal_class` |
| --- | --- |
| `>= -55 dBm` | `excellent` |
| `-56 … -67 dBm` | `good` |
| `-68 … -75 dBm` | `fair` |
| `<= -76 dBm` | `poor` |
| null | `unknown` |

Die Zuordnung lebt genau einmal im Backend-/Shared-Contract-Layer. Komponenten besitzen keine eigenen Schwellen. Bars benötigen zusätzlich ein Textlabel beziehungsweise einen zugänglichen Namen.

## 14. Power

Diese Achsen bleiben strikt getrennt:

```text
power_policy: wired | battery | backup
runtime_mode: continuous | sleep_cycle | conservation | on_demand | safe_mode
```

Nullable Runtime-/Power-Fakten erhalten keinen Default. Fehlende Fakten werden als `Power status unavailable` beziehungsweise `Runtime information unavailable` dargestellt.

Battery Voltage, Battery Percent und USB Presence sind einzelne Fakten. `usb_present && battery_percent < 100` beweist kein Charging. Charging darf erst bei einem kanonischen Charging-Fakt erscheinen. Solar ist kein Power Mode.

Eine Trust- oder Action-Auswirkung niedriger Battery darf nur aus einer backend-owned Finding-/Availability-Projektion stammen, nicht aus einer lokalen Prozentgrenze.

## 15. Config Drift

Persistierte States:

```text
unknown | pending_delivery | pending_ack | in_sync | rejected
```

`no_config` ist ein API-abgeleiteter Zustand bei fehlendem Config-State und kein SQLite-Enum. Der öffentliche Config-Wire darf ihn ausgeben, muss ihn aber als abgeleitet dokumentieren.

`in_sync` bleibt im Header ruhig. Pending, Rejected, Unknown und No Config werden sichtbar. Desired-vs-Applied Drift allein verändert Trust nicht. Trust darf nur reagieren, wenn das Backend zusätzlich einen `config_evidence_mismatch` bestätigt, der die Interpretation aktueller Evidenz betrifft.

Reject Reason muss am Config Summary kanonisch und stabil verfügbar sein. Der Client darf ihn nicht aus einer paginierten Command-Liste rekonstruieren.

## 16. Applied Measurement Inventory

Readings, Completeness und Tab Capability verwenden ausschließlich die öffentliche Projektion der bestehenden internen Kette:

```text
Applied Revision
→ load_applied_measurement_expectations()
→ derive_measurement_ids()
→ calculate_liveness()
→ build_expected_measurement_inventory()
```

Es gibt keinen zweiten Deriver. Das Inventar muss auch Outputs ohne jemals empfangenen Influx-Punkt enthalten.

Pro Item sind mindestens erforderlich:

```text
device_id
measurement_id
display_name
unit
semantic_type
state
has_reported
last_reported_at
order
latest
error
active_calibration
calibration_workflow
```

`latest`, `error`, `active_calibration` und `calibration_workflow` sind nullable Teilobjekte. Coverage-, Applied-Revision- und per-Device-Availability-Fakten gehören auf Response-Ebene.

## 17. Measurement Metadata

Die bestehende Hub Device-/Output-Taxonomie neben `derive_measurement_ids()` wird zur app-weiten Metadatenautorität erweitert.

Pro Output:

```text
display_name
unit
semantic_type | null
relative_order
```

Dynamische Units stammen aus Applied Params. Benutzerdefinierte Measurement-Namen sind kein Alpha-Scope. `split("_")`, Title Case und Node-Detail-spezifische Labelmaps sind verboten.

Pass A bringt BH1750 auf die hier festgelegte öffentliche Unit `lux` und PIR auf einen konsistent unterstützten oder abgelehnten Device-Typ. Das Frontend darf die heutige Inkonsistenz nicht kaschieren.

## 18. Stable Ordering

Alpha verwendet stabile Reihenfolge, nicht Urgency-First:

1. lexikalisch stabile Applied Device-Reihenfolge aus der zentralen Inventory-Projektion;
2. feste Output-Reihenfolge der Device-Taxonomie;
3. explizites fortlaufendes `order` im öffentlichen Wire.

Der Client rendert `order` und sortiert weder alphabetisch noch nach State, Health oder Arrival. Abweichungen werden durch Tone, Reason und Disclosure sichtbar, nicht durch springende Positionen.

## 19. Tabs and Capability

| Tab | Sichtbarkeitsautorität |
| --- | --- |
| Readings | Known Applied Inventory mit mindestens einem Measurement → usable; bekannte leere/absent Applied Capability → absent; Unknown Coverage ohne bekannte Abwesenheit → sichtbar unavailable |
| Camera | Applied Config bestätigt Camera Capability/Config → usable; bestätigt Abwesenheit → absent; Capability nicht beweisbar → sichtbar unavailable |
| Config | provisionierter Node |
| Node Info | jeder provisionierte Node |

Kanonische Camera-Capability ist `camera_capable` aus dem BoardProfile, nicht das Legacy-Discovery-Flag `has_camera` (dieses ist bei einer echten ESP32-CAM `false`). Capability allein ist nicht Tab-Autorität. Für capability-abhängige Tabs gilt allgemein: kanonisch present → usable, kanonisch absent → kein Tab, aktuell nicht beweisbar → sichtbarer unavailable Tab. Tabs entstehen vor dem ersten Reading oder Frame. Tab-Reihenfolge bleibt `Readings`, `Camera`, `Config`, `Node Info`.

Tabs verwenden semantisches `tablist`/`tab`/`tabpanel`. Deep Links dürfen den Tab über eine stabile Route beziehungsweise URL-Auswahl öffnen; `/nodes/:nodeId/camera` verwendet dieselbe Camera-Arbeitsfläche.

Der initiale Tab-Roster wird unabhängig von Resource Arrival Order gebildet:

1. Node State laden;
2. alle für den Capability-Roster erforderlichen kanonischen Ressourcen auflösen;
3. erst danach den Default Tab wählen.

Währenddessen darf ein Tab-Skeleton beziehungsweise ein expliziter Capability-Loading-State erscheinen, aber kein vorläufig gewählter Default Tab. Eine explizite URL-/User-Auswahl bleibt aktiv, solange der Tab gültig ist; ein später aufgelöster, in der Reihenfolge früherer Tab ersetzt sie nicht.

`coverage=unknown` ist weder ein bekannt leeres Inventory noch für sich allein der Beweis fehlender Readings Capability. Bei `applied_revision_status=known|unknown` erzeugt eine erfolgreiche Initialantwort mit Unknown deshalb einen sichtbaren, unavailable gekennzeichneten Readings-Tab statt einer behaupteten bekannten Leer-Capability. Bei `applied_revision_status=absent` ist die fehlende Applied Capability dagegen bewiesen und der Readings-Tab fehlt. Bis zur Reconciliation bleibt der jeweilige Roster stabil. Ein unavailable Tab bleibt mit `aria-disabled=true` und einer auf Focus beziehungsweise für Screenreader verfügbaren Reason keyboard-fokussierbar, ist aber weder Default-Kandidat noch mit Enter/Space aktivierbar. Der erste usable Tab in kanonischer Reihenfolge wird Default. Wird Readings später usable, bleibt ein bereits aktiver späterer Tab aktiv. Ein späteres `coverage=known,items=[]` darf Readings nach den dynamischen Focus-Regeln entfernen. Ein Requestfehler ist wiederum kein `coverage=unknown`.

Eine explizite URL-/Tab-Auswahl darf nur einen usable Tab aktivieren. Zeigt ein initialer Deep Link auf einen bekannten unavailable oder nicht vorhandenen Tab, aktiviert die UI den ersten kanonisch usable Fallback und normalisiert die URL per History `replace`. Wird ein explizit gewählter oder deep-linked aktiver Tab durch eine neu Applied Config ungültig, wird der nächste kanonisch usable Tab aktiviert, sein Tab erhält Focus, der Wechsel zugänglich angekündigt und die URL per History `replace` normalisiert. Browser Back darf dadurch nicht erneut in den ungültigen Tab führen. Für `/nodes/:nodeId/camera` gilt: bekannte fehlende Camera Capability führt zu usable Fallback plus `replace`; ein temporärer Camera-Requestfehler bei weiterhin gültiger Applied Camera Capability bleibt dagegen die Camera-eigene Error Boundary und entfernt oder ersetzt den Tab nicht.

## 20. Readings

**P6.3 · Kandidat.** Der produktive Einstieg `/nodes/:nodeId/readings`
verwendet das P5 MeasurementBoard (W04–06, DS-C01–05). Ein Kanal des
bestätigten Applied Inventory ergibt eine Karte. Die Karte zeigt Quelle,
Wert oder Messzustand, Einheit, Aktualität, P6.2-Urteil und verfügbare
Instrumente. Die Entscheidung über Handlungsbedarf liegt bei
[`living`](LIVING_ASSESSMENT.md). Offene Episoden kommen aus
`open_episodes`. Verlauf und Regelgrenzen ändern dieses Urteil nicht.

Das Board lädt für numerische Kanäle gemeinsam sechs Stunden in
15-Minuten-Intervallen. Detaildaten lädt es beim Öffnen für einen Kanal
und beim expliziten Vergleich für höchstens einen weiteren. Die Zeitwahl
gilt für die Detailansicht. Vorgabe ist 7d, daneben stehen 24h, 30d, All
(ab Unix-Epoche für die bestätigte Historie) und Custom zur Verfügung.
24h meint verstrichene Zeit auch bei Zeitumstellung. Eingabe und Anzeige
verwenden die lokale Browserzeit. Die API erhält UTC mit inklusivem
Beginn und exklusivem Ende.

Die [Sensorhistorie](../api_endpoints.md) muss zu Node, Registrierung,
Applied-Version, Measurement-ID und Einheit passen. Gleichnamige Kanäle
bleiben getrennt. Die Reinstallationskette bestimmt der Hub. Er liefert
die aktuelle Zuordnung der Serie, keine Konfigurationsversion pro Punkt.
Bei einer anderen oder mehrdeutigen Zuordnung entfällt die fremde Kurve.

Kurve und Sparkline verwenden die Zeitstempel. Fehlende interpretierte
Werte und ausgelassene Viertelstunden trennen Segmente. Bei bestätigtem
Geräteintervall trennt die Darstellung auch einen Abstand über dem
1,5-Fachen dieses Intervalls. Dies ist eine Zeichenregel. Historische
Sollintervalle und die Anzahl ausgefallener Meldungen sind unbekannt.
Einzelpunkte und Null bleiben erhalten. Bei Aggregaten steht der Beginn
für das Intervall. Das Mittel bestimmt die Kurve, die belegten Extrema
bestimmen Min und Max. Tabelle und Tooltip kennzeichnen Intervallende,
Anzahl und aus Einzelwerten gebildete Intervalle. Die Heatmap gruppiert
nach lokaler Stunde und gewichtet Mittelwerte nach Stichprobenzahl.

## 21. Reading States

| technischer Zustand | sichtbare Bedeutung |
| --- | --- |
| `state=ok`, kein relevanter Alert | aktueller technisch gültiger Wert mit Urteil aus `living` |
| `state=ok`, Warning/Critical Alert | aktueller technisch gültiger Wert und offene Episode mit eigenem Auslöser |
| `state=failed` | `Reading failed` plus kanonischer Error-Grund |
| `state=stale`, `has_reported=true` | `Reading is stale` plus letzter Messzeitpunkt |
| `has_reported=false` | Grund aus `living` für Warten, unbekannte Fälligkeit, Überfälligkeit oder Fehler |
| `state=unknown` | `Reading status unavailable` beziehungsweise Calibration-/Safe-Mode-Grund, falls kanonisch |

Out-of-range, failed, never-reported und stale sind vier getrennte Zustände. Ein Node-Connectivity-Problem darf nicht alle Rows lokal in dieselbe generische rote Kategorie falten.

Der technische Zustand beschreibt die Verfügbarkeit des aktuellen Werts.
Eine offene Episode bleibt auch bei `failed`, `stale` und `unknown`
handlungsrelevant. Bei alter kritischer Episode plus Messfehler zeigt
das Reading Critical und den Messfehler zusammen. Letzter Auslöser und
letzter Messwert tragen eigene Beschriftungen. Eine Wiederverbindung
belegt keine Erholung. §8 regelt weiterhin die technischen Counts.

State-Measurements mit nichtnumerischen Werten zeigen keinen erfundenen Min/Max- oder Numeric-Chart. Raw- und calibrated Values müssen eindeutig gelabelt sein.

## 22. Reading Disclosure

Focus und Compare öffnen im Board. `focus` und `compare` benennen
die Measurement-IDs im Node. `quantity`, `action=1`, `range` und bei
Custom `start` und `end` halten den Kontext im Link. Einstieg und
Vergleich lassen sich mit Browser-Zurück verlassen. Close und Escape
führen zur Karte und stellen die gespeicherte Scrollposition wieder her.
Bei einem Direkteinstieg erhält die zugehörige Karte den Fokus, bei
fehlendem Auslöser der Board-Bereich. Die Auswahl des zweiten Kanals
bleibt auf andere Kanäle desselben Kontexts begrenzt.

Zwei belegte gleiche Größen mit gleicher Einheit teilen eine Skala.
Unbekannte Größen bleiben getrennt. EC steht bei EC/pH links, pH rechts.
Die Zahl der gezeichneten Y-Achsen bestimmt Beschreibung, Hilfe und
`data-y-axes`, auch bei nur einer oder keiner numerischen Reihe.
Jede Quelle behält ihre eigene Bewertung, Werte und Zeitpunkte.

Zeitwahl, Chart/Heatmap, Einzel-CSV, Watched by mit Shared Rule Editor
und Alert History bleiben außerhalb der eingefrorenen Karten. Stop
comparing führt zu den Einzelwerkzeugen zurück. Die Regelliste zeigt
aktivierte Regeln der passenden globalen, Garden-, System- und Node-Scopes
für die exakte Measurement-ID. Nur eindeutig darstellbare Grenzen gelangen
ins Instrument. Offene Episoden bleiben bei Fehlern der separat
paginierten abgeschlossenen Historie sichtbar.

## 23. Camera

Camera ist ein bedingter eigener Tab und kein Reading. Er existiert aus Applied Capability/Config vor dem ersten Frame.

Der Empty State vor dem ersten Frame lautet sinngemäß `Waiting for the first frame`. Er gilt nur, wenn in der gesamten Reinstall-Lineage des logischen Nodes kein gespeichertes Bild existiert. Existiert eines aus einer früheren Generation, wird dieses gezeigt und ehrlich qualifiziert (`Captured … · before the last reinstall`) — nie als aktuelle Ansicht, nie als Beleg dafür, dass die Camera jetzt bereit ist. Runtime-/Offline-Wahrheit bleibt daneben unverändert sichtbar. Rohe Generation-IDs erscheinen nie in der UI. Siehe `CAMERA_RUNTIME_CONTRACT.md` §24. Live Stream, Stored Snapshots, Timelapses und Storage bleiben innerhalb dieser Arbeitsfläche. `/nodes/:nodeId/camera` ist ein Deep Link, keine zweite Implementierung.

Camera-Information wird außerhalb des Tabs nur gezeigt, wenn sie Header Trust/Availability tatsächlich qualifiziert. Es gibt keinen duplizierten Camera-Hero oder Snapshot-Strip.

Manual Snapshot fuer die kabelgebundene Camera ist seit Wired Camera Pass 4
implementiert. Battery Camera Delivery bleibt ausserhalb Alpha. Die
Pass-4-Ergaenzung am Ende dieses Contracts ersetzt die fruehere deferred-Regel.

## 24. Config

Grundmodell:

```text
Desired != Applied
```

- Ruhezustand ist read-only.
- Edit ist ein bewusstes Umschalten.
- Validation erfolgt vor Push.
- Push bedeutet `pending_delivery`, nicht Applied.
- Applied Payload wird über `applied_version` aus der immutable Revision geladen.
- Desired darf nur bei nachweislich identischen Versionen als Applied dargestellt werden.
- Rejected zeigt den kanonischen Reject Reason.
- Delivery und Ack bleiben sichtbar getrennt.

Config Payload, Revision History und Command Detail bleiben eigene Ressourcen. Die Config-Fläche darf keine technische JSON-Wand als primäre Bedienung verwenden; Raw Applied/Desired lebt zusätzlich in Node Info.

## 25. Analog Scaling

Analog Scaling verändert Config-Parameter beziehungsweise Desired Revision. Es ist keine pH-/EC-Sensor-Calibration, erzeugt keine Calibration Records und verwendet nicht deren Sprache. Drift-/Applied-Preconditions bleiben verbindlich.

## 26. Calibration

Der Session Flow bleibt kanonisch. Alpha verwendet **Old-vs-New Review before Apply**.

Vor Save sichtbar:

- aktuell aktive slope/offset;
- neue lokal berechnete slope/offset als Preview;
- bestätigte Reference Points;
- eine ehrliche fachlich sinnvolle Preview.

Die Clientberechnung ist nur Vorschau. Der Save-Response des Servers ist autoritativ. Die alte Calibration bleibt aktiv, bis der Apply Command bestätigt wurde. Pending wird bei bestätigtem Ack atomar aktiv und das alte Active atomar superseded; Reject setzt Pending atomar invalid und lässt das alte Active unverändert.

Current Applied Calibration und aktueller Calibration Workflow sind zwei getrennte Wahrheiten:

```text
active_calibration:
  calibration_id
  calibrated_at

calibration_workflow:
  state = calibrating | pending_apply
  session_id
  candidate_calibration_id
```

Ein Device darf gleichzeitig eine `active_calibration` und einen neuen `calibration_workflow` besitzen. Während `pending_apply` bleibt die Active Calibration die angewandte Wahrheit. Erst der bestätigte Apply Ack macht den Candidate active und superseded den alten Active Record. `superseded|invalid` sind reine History-Zustände und keine Current Workflow-/Applied-States. Analog Scaling erscheint niemals in diesen Shapes.

Calibration setzt ausschließlich während eines tatsächlichen `calibrating` Workflows mit aktiver Session die Outputs ihres Target Device temporär auf Measurement State `unknown`. `pending_apply` allein löst keine Calibration Exemption aus. Timeout, Stability und Ack-Reconciliation benötigen die in Pass A festgelegten Events beziehungsweise REST-Reconciliation. Availability ist pro `device_id` in §40 kanonisch und wird nicht aus einem nodeweiten Assessment-State abgeleitet.

## 27. Node Info

Der Tab heißt in Alpha `Node Info`. Er ist die tiefste technische Ebene und folgt:

```text
Facts → Diagnostics → History / Raw
```

Maximale technische Tiefe ist erwünscht, aber nicht als unstrukturierter Dump. Jede Ebene darf unabhängig laden und scheitern.

## 28. Node Info Facts

Direkt sichtbar, soweit kanonisch vorhanden:

- Firmware Version und Build;
- Board und Hardware Summary;
- Connectivity und Last Contact;
- Power Policy;
- Battery;
- Signal;
- Runtime Mode;
- Config Sync;
- Safe Mode, falls aktiv;
- OTA Availability und Status.

Fehlende Fakten bleiben unavailable; sie erhalten keinen Default. Board Capability und Applied Capability werden nicht vermischt. Charging wird ohne eigenen Fakt nicht gezeigt.

## 29. Diagnostics

Progressive Disclosure darf enthalten:

- IP;
- RSSI dBm;
- Heap free/min;
- Wi-Fi Reconnects;
- MQTT Reconnects;
- I²C Resets;
- Watchdog Resets;
- USB Presence;
- weitere tatsächlich implementierte Runtime Diagnostics.

Uptime, Boot Count, Reset Reason, Crash Reason und Charging werden nicht erfunden. Diagnostics Snapshot wird bereits dann als Objekt geliefert, wenn irgendein Diagnostic-Fakt vorhanden ist; Heap darf kein Objekt-Gate sein.

## 30. Historical / Raw Evidence

### 30.1 Historical Evidence

Soweit die jeweilige Ressource implementiert ist:

- Technical Node Events;
- Command History;
- Battery History;
- RSSI/Diagnostics History;
- Config Revision History;
- Calibration History;
- Firmware/OTA History.

Alert Episodes bleiben fachlich getrennt. Konkrete Measurement-Evidenz und
lokale Episode History leben beim Reading; ihre globale zeitliche Projektion
lebt im Journal. `alert_events` bleibt die einzige persistente Episode-Authority
gemäß [Alert Lifecycle Contract](ALERT_LIFECYCLE_CONTRACT.md).

P6.7 öffnet `/nodes/:nodeId/readings` mit `focus`, `date`, `episode` und
`registration`. Die Zielseite prüft den Hub-Tag und die Bindung der Episode
erneut gegen Registrierung, Standort, angewandte Konfiguration, Instanz,
Messkanal und Einheit. Nur bei Übereinstimmung stehen Auslöser und damalige
Grenze separat über dem aktuellen Kanal. Bei unklarer Herkunft bleibt der
historische Beleg im Journal. Die Rückkehr stellt den konkreten Link wieder her.

### 30.2 Raw Data

Alpha zeigt read-only und copyable:

1. den stabilen öffentlichen Node Snapshot aus `GET /api/nodes/{id}`;
2. `Applied config`;
3. `Desired config`.

Bei Drift dürfen Applied und Desired verglichen werden. Command Payload/Ack lebt im Command Detail; Calibration Technical Detail in Calibration History/Detail.

Verboten sind interne DB-Dumps, ein erfundenes Raw MQTT, der komplette interne `node_runtime_state`-Record und Secrets. Discovery Raw ist kein allgemeiner Alpha-Dump; stabile Hardwarefelder werden über den Node Snapshot gezeigt.

## 31. Safe Mode

Safe Mode ist ein prominenter Danger-State und kein kleiner Chip allein. Der Honest-System-Block beantwortet:

```text
Safe mode
What happened?
What is limited?
Why did it happen?
What can I do?
```

Benötigte kanonische Runtime-Fakten:

```text
runtime_mode = safe_mode
safe_mode_reason_code: stable code | null
safe_mode_entered_at: UTC timestamp | null
recommended_recovery_action_ids: string[]
```

`recommended_recovery_action_ids` enthält ausschließlich stabile **node-level** Action IDs aus §33 als Presentation Hint und keine Availability. Target-/resource-specific Action IDs sind in diesem Hint nicht zulässig. Jeder empfohlene Eintrag muss im vollständigen `assessment.actions`-Keyset auflösbar sein; `blocked` bleibt zulässig und wird mit dem dortigen kanonischen Reason dargestellt.

Ist der Grund unbekannt, bleibt die Copy generisch und sagt dies ehrlich. `safe_mode_reason_code` und `safe_mode_entered_at` dürfen deshalb null sein. Watchdog-, Reconnect- oder Sensor-Error-Counter dürfen keinen Grund erzeugen. Safe Mode setzt Trust auf `unreliable`; Completeness folgt ausschließlich der normalisierten Assessment-Regel aus §8.

Alpha-End-to-End-Support erfordert Firmware-Eintritt/Exit, Hub-Persistenz, Runtime Event und funktionierende Config-/OTA-Recovery. Bis dies umgesetzt ist, darf nur ein tatsächlich empfangener `runtime_mode=safe_mode` generisch dargestellt werden; die Architekturabsicht ist kein Runtime-Fakt.

## 32. Runtime Unknown

Runtime Unknown ist allein weder Attention noch Critical. Sichtbare Copy lautet sinngemäß `Runtime information unavailable`.

Frische technisch gültige Readings dürfen trotz fehlender Runtime nutzbar und Trust `reliable` sein. Fehlen zusätzlich Applied Coverage und beurteilbare Evidence, wird Trust `unknown`. Null darf nie zu Wired, Continuous oder Normal defaulten.

Jede öffentliche Projektion verwendet **feldgenaue Observation-Timestamps**, weil auch fachlich benachbarte Runtime-, Battery-, Firmware- und Diagnostics-Fakten unabhängig und sparse eintreffen können. Jeder retained Fact aus §39 und jede Wiederholung eines solchen Facts in §41 besitzt deshalb sein eigenes `observed_at`.

Es gilt pro Fact:

```text
missing in a new payload
!= observed now as null
!= refresh a retained value's timestamp
```

Nur ein tatsächlich geliefertes und validiertes Feld aktualisiert seinen eigenen Wert und Observation-Timestamp. Ein explizit vertraglich als `known null/absent` geliefertes Feld darf den Wert auf null setzen und genau seinen Timestamp aktualisieren. Ein ausgelassenes Feld verändert weder Wert noch Timestamp. Insbesondere teilen IP/RSSI, Firmware Version/Build, Power Policy/Runtime Mode, USB/Voltage/Percent, Safe-Mode Mode/Reason/Entered-at und einzelne Diagnostic-Felder keine Freshness.

Ein einzelnes globales `runtime_observed_at` sowie gemeinsame `battery_observed_at`, `firmware_observed_at` oder `diagnostics.observed_at` sind kein zulässiger Freshness-Beweis. Der Client zeigt retained Values nur als letzten bekannten Fakt mit dem Observation-Timestamp genau dieses Fakts.

## 33. Action Availability

Action Availability ist backend-owned. Node-level und target-/resource-specific Availability sind getrennte Autoritäten. Pro öffentlich projizierter Action gilt derselbe Shape:

```text
availability: immediate | queued_until_contact | blocked | read_only
reason_code: stable code | null
reason_message: string | null
```

`immediate` bedeutet: Hub kann den Intent jetzt verarbeiten; bei Device Commands ist Success trotzdem erst der Ack. `queued_until_contact` bedeutet: Der Hub hat den Intent persistent angenommen, kann ihn aber erst bei einem zukünftigen Kontakt der Node zustellen. Es wird kein erwarteter Wake behauptet. `blocked` bedeutet nicht ausführbar. `read_only` ist ein Action-Typ ohne Device Command und kein Degradationsrang einer Command Action.

Eine Action darf nur `queued_until_contact` sein, wenn verzögerte Ausführung fachlich weiterhin sinnvoll ist, keinen gefährlich veralteten Intent erzeugt und vom Command Lifecycle unterstützt wird.

Stabile Alpha-Gründe umfassen mindestens:

```text
node_offline
node_stale
node_sleeping
runtime_unknown
safe_mode_limited
low_battery
config_pending
config_not_in_sync
unsupported_capability
firmware_not_supported
no_active_session
not_retryable
already_in_requested_state
insufficient_source_frames
```

Freie Backendtexte dürfen diese Codes nicht ersetzen. Die Projektion muss Preconditions und realen Delivery-Support berücksichtigen; ein HTTP `202` beweist keine Ausführbarkeit.

`assessment.actions` ist ausschließlich die fachliche Availability-Quelle für **node-level Actions** und enthält immer genau diesen vollständigen Alpha-Keyset:

```text
find
config_validate
config_push
camera_live
snapshot_request
ota_update
enter_on_demand_mode
enter_sleep_mode
remove_from_hub
rename_node
move_node
view_history
```

Kein fehlender node-level Key darf unsupported, hidden, loading oder blocked bedeuten. Nicht anwendbare Node-Capability und fehlender Firmware-Support werden explizit als `blocked` mit `unsupported_capability` beziehungsweise `firmware_not_supported` geliefert.

Ein einzelner node-level State darf keine Availability mehrerer konkreter Targets zusammenfassen. Es gelten deshalb zusätzlich diese kanonischen Grenzen:

| Action | Availability-Autorität |
| --- | --- |
| Calibration | per `device_id` in der Applied-Inventory-/Calibration-Projektion aus §40; `has_any_calibratable_target` ist nur Entry-Point-Capability, keine per-Device Availability |
| Retry Command | konkretes Command List-/Detail-Item per `command_id`; jedes Item trägt `retry: ActionAvailability` |
| Export Measurement | konkreter ausgewählter Measurement-, Range- und geladener History-Kontext; clientseitige Alpha-Aktion, kein Node Command |
| Manage Rules | bestehender Shared Rule-/Scope-Contract für den konkreten Target-/Scope-Kontext |
| Timelapse Create | Camera-Ressource für die konkrete Source-Frame-Selektion; sie trägt `actions.timelapse_create: ActionAvailability` |

Frontend darf keine Business-Preconditions rekonstruieren. Das Vorhandensein eines UI-Kontexts ist jedoch keine Business-Heuristik: Ein Export Entry darf erst in einem tatsächlich ausgewählten Measurement-/Range-Kontext existieren. Jeder kanonische Endpoint validiert die konkrete Action bei finaler Ausführung erneut.

### 33.1 Normative Action Matrix

Legende: `I` immediate, `Q` queued_until_contact, `B` blocked, `R` read_only. Die Tabelle ist die normative Zusammenfassung ausschließlich der node-level Actions; der Backend-Evaluator prüft pro Action explizite Preconditions und rät nicht über generische Tabellenlogik.

| Action | online/awake | `sleep_phase=sleeping` | stale | offline | safe_mode | runtime unknown | low battery | config pending |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Find | I | Q | B | B | B | B | B | I |
| Config validate | I | I | I | I | I | I | I | I |
| Config push | I | Q | Q | Q | I als Recovery-Ausnahme | Q | Q | B bei aktivem Config Command |
| Camera live | I bei Capability | B | B | B | B | B | B | I bei unveränderter Applied Capability |
| Snapshot request | I bei Capability | Q | Q | Q | B | B | Q | I bei unveränderter Applied Capability |
| OTA | I | Q | Q | Q | I als Recovery-Ausnahme | B | B | I |
| Keep awake (`enter_on_demand_mode`) | I | Q | Q | Q | B | B | B | I |
| Sleep | I | B (`already_in_requested_state`) | B | B | B | B | I | I |
| Remove from Hub | I | I | I | I | I | I | I | I |
| Rename | I | I | I | I | I | I | I | I |
| Move | I | I | I | I | I | I | I | I |
| History | R | R | R | R | R | R | R | R |

Find, OTA, Snapshot Request, Keep Awake, Sleep und Battery Queueing sind nur dann Alpha-available, wenn Pass A den tatsächlichen Firmware-/Delivery-Pfad schließt. Bis dahin projiziert das Backend `blocked` mit `firmware_not_supported`; das Frontend simuliert keine Availability.

`timelapse_create` ist serverseitige Arbeit aus retained Camera Frames und kein Device Command. Die Camera-Ressource liefert für die konkrete Source-Selektion `immediate` oder `blocked` mit `unsupported_capability` beziehungsweise `insufficient_source_frames`; Connectivity, Runtime, Power und Config Delivery verändern diese Availability nicht. Stored Timelapse Viewing läuft über das node-level `view_history=read_only` und ist keine zweite `timelapse_create`-Semantik.

Wenn mehrere Preconditions greifen, gilt für Command Actions `blocked > queued_until_contact > immediate`. Der Backend-Evaluator wählt danach action-spezifisch genau einen Primary Reason. Allgemeiner Ausgangspunkt ist: unsupported/firmware unsupported, Hard Safety Block, Safe-Mode-Limitation, Low Battery, Runtime unavailable, Offline/Stale, Sleeping, Config State, Already Requested. Eine Action darf diese Reihenfolge explizit anpassen, aber das Frontend priorisiert nie.

`low battery` bedeutet ausschließlich einen backend-owned Availability-/Reliability-Fakt; es existiert keine Frontend-Prozentgrenze. Config-/OTA-Safe-Mode-Ausnahmen sind explizite per-Action Recovery Preconditions. Bei gleichzeitigem Offline gilt für diese queuefähigen Recovery Actions `queued_until_contact`, sofern kein stärkerer Block greift.

## 34. Sleep-aware Actions

Bei `sleep_phase=sleeping` verschwinden objektbezogene Actions nicht. `queued_until_contact` wird vor Bestätigung und danach im Command Lifecycle sichtbar. Blocked Actions bleiben auffindbar und erklären den Grund. Read-only History bleibt verfügbar.

Die nutzerseitige Action heißt `Keep awake`; ihre technische Bedeutung ist `Enter on-demand mode`. Sie weckt keinen ESP32 aktiv per Funk. Bei einem schlafenden Node bedeutet Queueing ausschließlich:

```text
Node wacht selbst planmäßig auf
→ verbindet sich
→ erhält den wartenden Command
→ wechselt anschließend in On-demand-/Keep-awake-Verhalten
```

Die zugehörige Reason-Copy lautet sinngemäß: `This node is sleeping. The setting will be applied when it checks in.`

Bei unerwartet offline Nodes lautet allgemeine Queue-Copy sinngemäß `Queued — waiting for this node to reconnect.` Find ist davon ausgenommen und bleibt mit `node_not_reachable_for_find` blocked.

`Keep awake` und `Sleep` bilden die gemeinsame Runtime-Intent-Familie `enter_on_demand_mode|enter_sleep_mode`. Es gilt **last explicit user intent wins**:

- Ein jüngerer gegensätzlicher Intent superseded einen älteren noch queued Intent; der ältere wird nicht ausgeliefert.
- Ist der ältere Intent bereits sent, kann er nicht ungesendet werden. Der jüngere Intent bleibt der gewünschte Endzustand und wird anschließend verarbeitet.
- Identische aktive Intents sind idempotent und werden dedupliziert.
- Runtime-Intent Commands besitzen Ordering, Supersession, den terminalen Zustand `superseded`, einen sichtbaren aktuellen Requested Intent und Ack-Reconciliation.
- Zwei gegensätzliche pending Runtime-Intents dürfen nie unkoordiniert zugestellt werden.

Availability Reason ist per Hover, Keyboard Focus und Screenreader erreichbar. Wenn eine Erklärung fokussierbar bleiben muss, wird `aria-disabled=true` mit kontrollierter Aktivierungsblockade verwendet; ein natives `disabled` ohne zugängliche externe Erklärung genügt nicht.

## 35. Find

Öffentlicher Alpha-Wire:

```http
POST /api/nodes/{node_id}/commands/find
```

Der singular Pfad `/command/find` ist kein kanonischer Client-Wire; eine zeitlich begrenzte Server-Aliasroute ist nur zur nachgewiesenen Kompatibilität zulässig.

Lifecycle:

```text
Sending
Queued until contact
Blinking
Error
```

Die sichtbare Queue-Aussage wird aus `queued_until_contact` plus Reason gebildet. Bei `sleep_phase=sleeping`: `Queued — this node is sleeping. It will be delivered when the node checks in.` Bei unerwartet stale/offline ist Find mit `node_not_reachable_for_find` blocked.

`Blinking` darf ausschließlich nach tatsächlichem Device-Ack erscheinen. HTTP-Accept ist Sending oder Queued, nie Success. Response und Command Events verwenden den gemeinsamen Command-Shape einschließlich `node_id`, `command_id`, Delivery-/Ack-State und Timestamps.

Der `202 Accepted` Body besitzt den vollständigen stabilen Shape:

```text
node_id: string
command_id: string
cmd_type: find
delivery_status: pending | sent | completed | failed | expired | superseded
ack_status: applied | rejected | started | already_current | null
created_at: UTC timestamp
```

Ein identischer aktiver Find-Intent wird dedupliziert und liefert `200` mit demselben Command-Shape und derselben `command_id`; er erzeugt keinen zweiten Blink-Auftrag. Find liefert stabile Fehlercodes: `404 node_not_found`, `409 node_not_reachable_for_find`, `409 command_conflict`, `422 firmware_not_supported` und `503 command_service_unavailable`. Availability darf diese Fehler vermeiden helfen, ersetzt aber die serverseitige Validierung nicht.

## 36. OTA

`/firmware` bleibt Fleet-/Batch-Fläche. Node Info zeigt Single-Node-Evidenz und `Update this node`, verwendet aber dieselbe OTA-Eligibility-, Command- und Artifact-Logik.

Kein zweiter OTA-Endpoint oder Lifecycle wird eingeführt; `POST /api/ota/update` erhält eine Node-ID-Liste mit genau einem Eintrag. Node-level Availability stammt aus `assessment.actions.ota_update`. Low Battery, unbekannte Runtime, Queueing, Post-Reboot-Validation und Rollback/Stuck-State müssen vor Alpha ehrlich abgebildet sein.

## 37. Export

Alpha exportiert clientseitig CSV für genau:

```text
current measurement
+ selected time range
```

Kein Backend-Exportendpoint ist erforderlich. UTC Timestamp und Unit sind Pflicht. Raw CSV benennt `value`, `raw`, `uncalibrated` und `runtime_mode`, soweit vorhanden. Downsampled CSV benennt `mean`, `min`, `max`, `count` und `mean_raw`. Source/Resolution und Retention-Gaps müssen in Dateiname oder Metadaten nachvollziehbar bleiben. Der dokumentierte Raw-Point-Limit muss vor großen Custom Ranges tatsächlich durchgesetzt werden.

P6.3 verwendet die angezeigte Antwort ohne zweiten Abruf. Jede Zeile
enthält Node, Kanal, Einheit, UTC-Fenster, Quelle, Auflösung und
`gap_before` für einen erkannten Abstand zur vorherigen Stichprobe.
Leere Werte bleiben leer. Einzelwerte führen zusätzlich `unscaled`,
Aggregate `interval_start`, `interval_end_exclusive` und `from_raw`.
Die tatsächliche Retention lässt sich aus einer Lücke allein nicht
ableiten. Bei Compare, Fehler oder fehlenden interpretierten Daten
gibt es keinen Export.

Der Export Entry existiert ausschließlich in einem konkreten ausgewählten Measurement-/Range-Kontext mit verfügbarer History-Query. Dies ist UI-Kontext, keine nodeweite Business-Availability. Es gibt kein `assessment.actions.export_measurement`; Request-/Data-Fehler bleiben die Error Boundary der konkreten History-Ressource.

## 38. Remove from Hub

Label:

```text
Remove from Hub
```

Produktbedeutung:

> Entfernt die aktive Node-Registrierung aus NodeGarden und löscht dauerhaft die Camera-Medien dieses Nodes. Die übrige historische Grow-Evidenz behält ihre normale Retention.

### 38.1 Normative Retention

| Ressource | Wirkung bei Remove |
| --- | --- |
| aktive Node Registry | entfernen; eine ausdrücklich historische/tombstoned Identitätsrepräsentation ist zulässig |
| Runtime State und aktive Config State Ownership | löschen |
| nichtterminale Commands | abbrechen; der terminale Ausgang bleibt historisch zuordenbar |
| terminale Command History/Acks | retainen und der historischen Node-Identität zuordenbar halten |
| Config Revisions | als historische Applied-/Desired-Evidenz retainen und zuordenbar halten |
| aktive Calibration-/Scaling Sessions | beenden und aus Memory entfernen |
| pending Calibration | invalidieren; Historieneintrag retainen |
| abgeschlossene Calibration History/Samples | retainen und historisch zuordenbar halten |
| direkte Node-scoped Alert Rules | OPEN Episodes mit wahrheitsgemäßem administrativem/topologischem Grund schließen; Rules löschen, nicht orphanen |
| historische Alert Events | retainen und historisch zuordenbar halten |
| Technical Node Events | retainen und historisch zuordenbar halten |
| Sensor-/Diagnostics-/Battery-History in Influx | bis normaler Retention retainen |
| Journal Snapshot References | retainen |
| Camera Snapshot Metadata/Files | **dauerhaft löschen** — Rows und Files, über die gesamte Reinstall-Lineage dieses logischen Nodes |
| abgeschlossene Timelapses/Files | **dauerhaft löschen** — Rows, Files und `timelapse_snapshot_leases` |

Retained historical evidence muss nach Remove der historischen Node-Identität zuordenbar bleiben, ohne zu implizieren, der Node sei weiterhin aktiv. Der Contract schreibt dafür keine Speicherstrategie vor. Zulässig sind beispielsweise retained/tombstoned Node Identity, Soft Delete, Archive Record, detached Historical Snapshot oder eine andere explizit modellierte historische Referenz.

Zufällige orphaned Rules, Rows oder Files erfüllen diese Semantik nicht. Filesystem und SQLite müssen eine bewusst gewählte, konsistente Retention Policy abbilden.

Camera-Medien sind bewusst asymmetrisch zur übrigen Historie. Sie sind der Hauptteil des Hub-Speichers, sie sind ein üblicher Grund einen Node überhaupt zu löschen, und nach dem Ende der Registrierung erreicht sie keine Produktfläche mehr — zurückgelassen wären sie genau die stillen Waisen, die das Storage-Invariant verbietet. Löschung erfolgt VOR dem Ende der Registrierung nach dem etablierten claim → unlink → restore-Muster: gibt der Speicher eine Datei nicht frei, schlägt der Remove mit `storage_failed` fehl und der Node bleibt bestehen. Siehe `CAMERA_RUNTIME_CONTRACT.md` §24.

### 38.2 Physisches Gerät

Remove resettiert das physische Gerät nicht. Automatische Rediscovery ist mit aktueller Firmware ohne Reset/Reflash nicht garantiert. Factory Reset, Forget Flow und automatische Rediscovery UX sind separater Scope. Eine später erneut auftauchende gleiche hardware-derived Node-ID darf retained History nicht still als neue aktive Session umdeuten; Reassociation benötigt einen expliziten Lifecycle-Vertrag.

Der Dialog muss die dauerhafte Camera-Medien-Löschung, die Registry-Entfernung, die übrige retained History und den fehlenden Hardware-Reset ehrlich erklären. Die destruktive Camera-Konsequenz steht zuerst und trägt die Danger-Behandlung des bestehenden Dialogs. Der Dialog darf NICHT behaupten, alle historischen Daten würden gelöscht — das ist falsch — und darf ebensowenig retained media versprechen, die er löscht.

### 38.3 Generation, Ordering und Realtime

Pass A benötigt eine eindeutige aktive Node-Generation beziehungsweise Lifecycle-Correlation. Commands, Acks, Ingress und Sessions einer entfernten Generation dürfen eine später erneut aktive Node mit derselben hardware-derived Node-ID nicht mutieren.

Remove besitzt diese beobachtbare Reihenfolge:

1. neue aktive Device-Workflows für die aktuelle Generation sperren;
2. nichtterminale Commands und Sessions deterministisch terminalisieren;
3. spätere Acks und Ingress gegen die entfernte Generation korrelieren und abweisen beziehungsweise nur historisch verbuchen;
4. aktive Registrierung entfernen;
5. historische Evidenz gemäß §38.1 erhalten;
6. `node_removed` auf `nodes` emittieren;
7. Frontend-Queries reconciliieren und zur kanonischen Parent-/Inventory-Fläche navigieren.

Die konkrete Generation-/Storage-Repräsentation bleibt Pass-A-Entscheidung. Der observable Guard gegen Late Acks ist verbindlich.

## 39. Node Detail API Wire

**FROZEN ALPHA WIRE**

`GET /api/nodes/{node_id}` bleibt der stabile Node Snapshot. Trust, Completeness, node-level Actions und zeitabhängige Preconditions liegen in der Assessment-Ressource aus Abschnitt 41; target-/resource-specific Actions bleiben in ihren Ressourcen aus §33. Das verhindert einen zweiten fachlichen Compose im Snapshot.

Alle unten genannten Keys sind immer vorhanden; nullable bedeutet JSON `null`, nicht ausgelassen.

```text
node_id: string
name: string
garden_id: string | null
garden_name: string | null
system_id: string | null
system_name: string | null
provisioning_state: discovered | onboarding | provisioned
discovered_at: timestamp
provisioned_at: timestamp | null

board_profile_id: string | null
board_display_name: string | null
board_identity_source: reported | manual | unknown
chip_model: string | null
psram_size: integer | null
flash_size: integer | null
has_camera: boolean | null
has_microsd: boolean | null
microsd_capacity: integer | null
hardware_observed_at: timestamp | null
discovered_hardware: PublicDiscoveredHardware | null

connectivity_status: online | stale | offline | unknown
last_seen_at: timestamp | null
offline_since: timestamp | null
ip: string | null
ip_observed_at: timestamp | null
last_rssi: integer | null
last_rssi_observed_at: timestamp | null
fw_version: string | null
fw_version_observed_at: timestamp | null
fw_build_hash: string | null
fw_build_hash_observed_at: timestamp | null
power_policy: wired | battery | backup | null
power_policy_observed_at: timestamp | null
runtime_mode: continuous | sleep_cycle | conservation | on_demand | safe_mode | null
runtime_mode_observed_at: timestamp | null
usb_present: boolean | null
usb_present_observed_at: timestamp | null
battery_voltage: number | null
battery_voltage_observed_at: timestamp | null
battery_percent: number | null
battery_percent_observed_at: timestamp | null
safe_mode_reason_code: string | null
safe_mode_reason_code_observed_at: timestamp | null
safe_mode_entered_at: timestamp | null
safe_mode_entered_at_observed_at: timestamp | null
recommended_recovery_action_ids: string[]

diagnostics: object | null
config: object | null
calibrations: array
```

`has_camera` und `has_microsd` sind beide `boolean|null`: `true` bedeutet positiv erkannt, `false` positiv als nicht vorhanden erkannt und null nicht berichtet/unknown. Missing Discovery darf nie zu false normalisiert werden.

`PublicDiscoveredHardware` ist eine versionierte allow-listed Projektion und niemals der ungefilterte Firmware-Payload:

```text
schema_version: integer
i2c: string[]
onewire: {
  ds18b20: string[]
}
```

Arrays sind auf 64 Einträge, Strings auf 128 UTF-8-Zeichen begrenzt. Unbekannte Future Keys werden verworfen, bis eine neue öffentliche Schema-Version sie ausdrücklich zulässt. Secrets, IP, Firmware-, WiFi-/MQTT-, Credential- und ungebundene Debug-Felder sind verboten; dafür existieren die stabilen top-level Facts. Alle Keys innerhalb eines vorhandenen Projection-Objekts sind vorhanden, Arrays dürfen leer sein.

Jedes Value-/`observed_at`-Paar besitzt die feldgenaue Semantik aus §32. Ein Value darf null bei gleichzeitig nicht-null `observed_at` sein, wenn genau dieser Fact bei dieser Observation explizit als known absent/null bestätigt wurde. Sind Value und Timestamp null, wurde der Fact nie kanonisch beobachtet oder seine bekannte Abwesenheit nicht bestätigt. `recommended_recovery_action_ids` ist nur ein Presentation Hint für node-level Assessment Actions.

`diagnostics` enthält immer dieselben nullable Value-/Timestamp-Paare:

```text
heap_free
heap_free_observed_at
heap_min
heap_min_observed_at
i2c_resets
i2c_resets_observed_at
wifi_reconnects
wifi_reconnects_observed_at
mqtt_reconnects
mqtt_reconnects_observed_at
watchdog_resets
watchdog_resets_observed_at
```

Es wird erstellt, wenn irgendein Diagnostic-Fakt oder dessen explizite known-null Observation vorhanden ist. Kein Diagnostic-Fakt übernimmt den Timestamp eines sibling Facts. RSSI bleibt ausschließlich top-level `last_rssi` und wird nicht in Diagnostics dupliziert.

`config` enthält:

```text
sync_status
desired_version
sent_version
applied_version
applied_revision_status: known | absent | unknown
rejected_version
reject_reason
confirmation_source
```

`config.applied_version` ist die aktuell vom Hub bekannte Applied-Revision-Identität. Bei `applied_revision_status=known` ist sie nicht-null; bei `absent` existiert nach Hubwissen keine Applied Revision und sie ist null; bei `unknown` kann der Hub die Identität nicht belegen und sie ist null. Top-level `config_sync_status` entfällt zugunsten genau einer kanonischen Stelle. Kein Config-State ergibt `config=null`; der Config-Gruppenendpoint darf daraus `no_config` ableiten.

`calibrations[]` enthält ausschließlich aktive Calibration Summaries:

```text
calibration_id
device_id
sensor_class
slope
offset
calibrated_at
```

Für dasselbe `device_id` entspricht `Inventory.active_calibration` diesem aktuell aktiven Summary; ausführliche Coefficients bleiben im Snapshot beziehungsweise Calibration Detail. Candidate-/Workflow-Records erscheinen nicht in `calibrations[]`.

Full Config, Command History und Calibration History bleiben in eigenen Ressourcen. Der Endpoint erhält ein FastAPI Response Model und Response-Regressionstests.

## 40. Applied Inventory Wire

P6.2 ergänzt die folgenden Wire-Beispiele und §41 additiv um die
[O01-Felder](LIVING_ASSESSMENT.md). Inventory und Assessment liefern
`registration_id` und `living`, jedes Item zusätzlich `living` sowie
`open_episodes[]`. Letzteres enthält alle offenen Episoden dieser
Registrierung und Messung im Event-Format. Die Cursor-Historie liefert
die geschlossenen Episoden. Der Node Snapshot liefert dieselbe
Vergleichskennung `registration_id`.

**FROZEN ALPHA WIRE**

```http
GET /api/nodes/{node_id}/measurement-inventory
```

Response:

```json
{
  "node_id": "node-1",
  "applied_version": 42,
  "applied_revision_status": "known",
  "coverage": {
    "status": "known",
    "applied_revision_present": true,
    "applied_config_loaded": true
  },
  "has_any_calibratable_target": true,
  "device_actions": [
    {
      "device_id": "air_2",
      "calibration": {
        "availability": "blocked",
        "reason_code": "unsupported_capability",
        "reason_message": "This device is not calibratable."
      }
    },
    {
      "device_id": "ph_1",
      "calibration": {
        "availability": "immediate",
        "reason_code": null,
        "reason_message": null
      }
    }
  ],
  "items": [
    {
      "device_id": "air_2",
      "measurement_id": "air_temp_2",
      "display_name": "Air temperature",
      "unit": "°C",
      "semantic_type": "temperature",
      "state": "ok",
      "has_reported": true,
      "last_reported_at": "2026-08-09T10:00:00Z",
      "order": 0,
      "latest": {
        "timestamp": "2026-08-09T10:00:00Z",
        "value": 23.4,
        "raw": null,
        "uncalibrated": false,
        "runtime_mode": "continuous"
      },
      "error": null,
      "active_calibration": null,
      "calibration_workflow": null
    },
    {
      "device_id": "air_2",
      "measurement_id": "air_humidity_2",
      "display_name": "Air humidity",
      "unit": "%",
      "semantic_type": "humidity",
      "state": "ok",
      "has_reported": true,
      "last_reported_at": "2026-08-09T10:00:00Z",
      "order": 1,
      "latest": {
        "timestamp": "2026-08-09T10:00:00Z",
        "value": 58.0,
        "raw": null,
        "uncalibrated": false,
        "runtime_mode": "continuous"
      },
      "error": null,
      "active_calibration": null,
      "calibration_workflow": null
    },
    {
      "device_id": "ph_1",
      "measurement_id": "ph_1",
      "display_name": "pH",
      "unit": "pH",
      "semantic_type": "acidity",
      "state": "failed",
      "has_reported": true,
      "last_reported_at": "2026-08-09T09:58:00Z",
      "order": 2,
      "latest": null,
      "error": {
        "code": "sensor_read_failed",
        "message": "The pH sensor could not be read.",
        "occurred_at": "2026-08-09T09:59:00Z"
      },
      "active_calibration": {
        "calibration_id": "cal-41",
        "calibrated_at": "2026-08-01T08:00:00Z"
      },
      "calibration_workflow": null
    }
  ],
  "generated_at": "2026-08-09T10:00:02Z"
}
```

`applied_revision_status` ist `known|absent|unknown` und besitzt dieselbe Semantik wie `Node Snapshot.config.applied_revision_status`. `applied_version` bleibt bei `known` auch dann erhalten, wenn das Applied Payload nicht geladen oder Coverage nicht evaluiert werden kann. Es ist nur bei `absent|unknown` null.

`coverage.status` ist `known|unknown`; `applied_revision_present` ist `boolean|null` und `applied_config_loaded` ist boolean. Es gelten mindestens diese Kombinationen:

```text
known identity, payload loaded:
  applied_revision_status=known, applied_version=12,
  applied_revision_present=true, applied_config_loaded=true

known identity, payload unavailable:
  applied_revision_status=known, applied_version=12,
  applied_revision_present=true, applied_config_loaded=false,
  coverage.status=unknown, items=[]

known absence of an Applied Revision:
  applied_revision_status=absent, applied_version=null,
  applied_revision_present=false, applied_config_loaded=false,
  coverage.status=unknown, items=[]

identity/presence cannot be established:
  applied_revision_status=unknown, applied_version=null,
  applied_revision_present=null, applied_config_loaded=false,
  coverage.status=unknown, items=[]
```

Bei Unknown Coverage sind `items=[]` und `device_actions=[]`. Bei `applied_revision_status=known|unknown` ist `has_any_calibratable_target=null`; der Server erfindet keine Desired-Items oder Calibration Capability. Bei `applied_revision_status=absent` ist es `false`, weil bekannte Abwesenheit einer Applied Revision keine Applied Devices trägt. Diese erfolgreiche fachliche Ungewissheit ist weder bekannte leere Capability noch Telemetry-Fehler. Bei bekannter Coverage ist `has_any_calibratable_target` boolean und `device_actions` enthält genau einen Eintrag pro Applied Device. Der Boolean steuert nur die Entry-Point-Capability; die konkrete Availability bleibt der Eintrag für genau dessen `device_id`. Never-reported hat `latest=null`, `has_reported=false` und bleibt mit Metadata sowie nullable Unit vorhanden.

Die öffentlichen Typen sind vollständig:

```text
has_any_calibratable_target: boolean | null
device_actions: Array<{
  device_id: string
  calibration: ActionAvailability
}>

display_name: string
unit: string | null
semantic_type: string | null
state: ok | stale | failed | unknown
has_reported: boolean
last_reported_at: timestamp | null
order: integer >= 0

latest: {
  timestamp: timestamp
  value: number | string | boolean
  raw: number | string | boolean | null
  uncalibrated: boolean
  runtime_mode: continuous | sleep_cycle | conservation | on_demand | safe_mode | null
} | null

error: {
  code: string
  message: string
  occurred_at: timestamp
} | null

active_calibration: {
  calibration_id: string
  calibrated_at: timestamp
} | null

calibration_workflow: {
  state: calibrating | pending_apply
  session_id: string | null
  candidate_calibration_id: string | null
} | null
```

`active_calibration` ist die aktuell Applied Wahrheit. `calibration_workflow` ist der davon getrennte aktuelle Arbeitsablauf. Bei `pending_apply` bleibt `active_calibration` unverändert, bis der bestätigte Apply Ack den Candidate aktiviert und den alten Record superseded. `superseded|invalid` sind ausschließlich History-Zustände und erscheinen in keinem Current Shape. Analog Scaling erscheint niemals in `active_calibration` oder `calibration_workflow`. Nur ein tatsächlicher `calibrating` Workflow mit aktiver Session löst die Calibration Exemption und den temporären Measurement State `unknown` aus; `pending_apply` allein tut dies nicht.

`device_actions[].calibration` verwendet den gemeinsamen Availability-Shape aus §33 für genau die angegebene `device_id`. Mehrere Measurements desselben Device dürfen dieselbe Active-/Workflow-Wahrheit referenzieren, aber weder Client noch Assessment fassen unterschiedliche Device-Availabilities zu einer Node-Wahrheit zusammen.

`latest.runtime_mode` ist ein historischer Observation-time-Fakt des Reading Points, nicht der aktuelle Node Runtime Mode. Digital/State Measurements liefern ihren kanonischen JSON Scalar direkt; der Client wandelt nicht lokal `1` in `true` oder Labels um. `uncalibrated` ist ein Boolean Marker, kein zweiter Messwert.

Wenn ein späterer erfolgreicher Reading einen älteren Sensor Error superseded, gilt `state=ok → error=null`. Historische Fehler bleiben Technical Events. Ein aktuelles `error` ist nur bei `state=failed` zulässig. Die Metadata Registry liefert Unit vor dem ersten Reading, soweit kanonisch bekannt; ist sie trotz bekannter Coverage nicht beweisbar, bleibt `unit=null`.

Das `items`-Array ist nach `order` sortiert. Measurement Identity, Metadata und Liveness verwenden ausschließlich den bestehenden Inventory-Helper und keinen zweiten Deriver. Die serverseitigen Joins für Applied-Version-Status, Active/Workflow Calibration und per-Device Availability kommen aus ihren kanonischen Ressourcen; das Frontend rekonstruiert sie nicht.

## 41. Node Trust Wire

**FROZEN ALPHA WIRE**

```http
GET /api/nodes/{node_id}/assessment
```

```json
{
  "node_id": "node-1",
  "applied_version": 42,
  "applied_revision_status": "known",
  "trust": {
    "status": "attention",
    "primary_reason": {
      "code": "measurement_read_failed",
      "message": "One expected reading could not be obtained.",
      "device_id": "ph_1",
      "measurement_id": "ph_1",
      "observed_at": "2026-08-09T09:59:00Z",
      "count": 1
    },
    "reasons": []
  },
  "completeness": {
    "status": "incomplete",
    "primary_reason": {
      "code": "measurement_failed",
      "message": "One expected reading is unavailable.",
      "device_id": "ph_1",
      "measurement_id": "ph_1",
      "observed_at": "2026-08-09T09:59:00Z",
      "count": 1
    },
    "reasons": [],
    "expected_count": 3,
    "reporting_count": 2,
    "never_reported_count": 0,
    "stale_count": 0,
    "failed_count": 1,
    "unknown_count": 0
  },
  "freshness": {
    "connectivity_status": "online",
    "last_contact_at": "2026-08-09T10:00:00Z",
    "offline_since": null,
    "sleep_schedule": "not_expected",
    "sleep_phase": "awake",
    "expected_contact_interval_seconds": 60,
    "next_expected_contact_at": "2026-08-09T10:01:00Z"
  },
  "preconditions": {
    "signal": {"rssi_dbm": -61, "rssi_observed_at": "2026-08-09T10:00:00Z", "signal_class": "good"},
    "power": {
      "power_policy": "wired",
      "power_policy_observed_at": "2026-08-09T10:00:00Z",
      "runtime_mode": "continuous",
      "runtime_mode_observed_at": "2026-08-09T10:00:00Z",
      "battery_percent": null,
      "battery_percent_observed_at": null,
      "usb_present": true,
      "usb_present_observed_at": "2026-08-09T10:00:00Z"
    },
    "config": {"sync_status": "in_sync", "reject_reason": null}
  },
  "actions": {
    "find": {"availability": "immediate", "reason_code": null, "reason_message": null},
    "config_validate": {"availability": "immediate", "reason_code": null, "reason_message": null},
    "config_push": {"availability": "immediate", "reason_code": null, "reason_message": null},
    "camera_live": {"availability": "blocked", "reason_code": "unsupported_capability", "reason_message": "This node has no configured camera."},
    "snapshot_request": {"availability": "blocked", "reason_code": "unsupported_capability", "reason_message": "This node has no configured camera."},
    "ota_update": {"availability": "immediate", "reason_code": null, "reason_message": null},
    "enter_on_demand_mode": {"availability": "immediate", "reason_code": null, "reason_message": null},
    "enter_sleep_mode": {"availability": "immediate", "reason_code": null, "reason_message": null},
    "remove_from_hub": {"availability": "immediate", "reason_code": null, "reason_message": null},
    "rename_node": {"availability": "immediate", "reason_code": null, "reason_message": null},
    "move_node": {"availability": "immediate", "reason_code": null, "reason_message": null},
    "view_history": {"availability": "read_only", "reason_code": null, "reason_message": null}
  },
  "generated_at": "2026-08-09T10:00:02Z"
}
```

Reason Shape ist für Trust und Completeness identisch und lehnt sich an Garden Health an:

```text
code: stable string
message: default user-facing fallback string
device_id: string | null
measurement_id: string | null
observed_at: timestamp | null
count: integer | null
```

`applied_revision_status` ist `known|absent|unknown`. `applied_version` ist die kanonische Applied-Revision-Identität, gegen die Trust, Completeness und Counts evaluiert wurden. Eine bekannte Identität bleibt auch bei Unknown Coverage erhalten; sie ist nur bei `absent|unknown` null. `primary_reason=null` ist bei `reliable`, `complete` und `not_applicable` zulässig. `reasons[]` enthält alle weiteren Findings in derselben deterministischen Reihenfolge und wiederholt `primary_reason` nicht. `actions` enthält ausschließlich den vollständigen node-level Keyset aus §33.

Das Assessment wird serverseitig innerhalb einer Request-Auswertung komponiert. Trust Status, Completeness Status, Counts, Primary Reasons und Reason-Reihenfolge müssen aus derselben Assessment-Auswertung abgeleitet werden und dürfen im Frontend nicht neu komponiert oder priorisiert werden. Geringfügiger Cross-Store Observation Skew zwischen SQLite, Influx und Runtime ist zulässig; der Contract verspricht keine storeübergreifende ACID-Transaktion.

Wiederholt `preconditions` retained Snapshot-Fakten, trägt jeder Wert denselben feldgenauen Observation-Timestamp wie seine kanonische Quelle. `signal_class` wird serverseitig aus genau dem beigefügten RSSI-Fakt abgeleitet. Assessment-Evaluation oder `generated_at` dürfen keinen Runtime-Fakt scheinbar auffrischen.

Applied-Version-Reconciliation umfasst drei erfolgreiche Ressourcen:

```text
snapshot.config.applied_revision_status / applied_version
assessment.applied_revision_status / applied_version
inventory.applied_revision_status / applied_version
```

Unterscheiden sich zwei oder mehr **bekannte** Versionswerte, oder behauptet eine Ressource `absent`, während eine andere eine bekannte Version trägt, liegt ein Config-Transition-/Evaluation-Mismatch vor. Das Frontend kombiniert dann weder Counts mit anders versionierten Rows noch Assessment Reasons mit einem anderen Inventory. Es qualifiziert vorhandene Daten als reconciling/stale und refetcht alle betroffenen Ressourcen, ohne einen Ersatzstatus zu berechnen.

Insbesondere bedeutet Snapshot v13 plus Assessment/Inventory v12, dass Assessment und Inventory vorherige Evaluationen sind und reconciled/refetched werden. Kennt eine der drei Ressourcen die Applied Identity, während Assessment oder Inventory `unknown/null` melden, wird die unbekannte Evaluationsressource reconciled/refetched; der bekannte Wert wird nicht lokal in sie kopiert. Dasselbe gilt, wenn der Snapshot bekannte Abwesenheit meldet, während Assessment oder Inventory unbekannt ist. Ist dagegen `snapshot.config.applied_revision_status=unknown` und `applied_version=null`, erzeugt dies allein keinen Mismatch zwischen einem übereinstimmenden bekannten oder übereinstimmend absent Assessment/Inventory-Paar. Drei übereinstimmende bekannte Versionen sind korreliert; drei `absent`-States sind korreliert; Unknown ist niemals ein Versionsbeweis.

`config_sync_changed` invalidiert Snapshot, Assessment, Inventory, Capability-Roster und Config-/Revision-Ressourcen gemeinsam. Bis erfolgreiche Antworten wieder korreliert sind, bleibt die vorherige Evidenz höchstens qualifiziert sichtbar. `generated_at` ist ausschließlich der Zeitpunkt, zu dem der Hub die Response/Evaluation erzeugt hat; es ist niemals Last Contact, Reading-, Runtime- oder Observation-Freshness.

Reason `code` ist die semantische Autorität. `message` ist Alpha Default-/Fallback-Copy, kein Identity Key und keine Logikquelle; spätere Localization darf anhand des Codes arbeiten.

## 42. Diagnostics/Battery History

**FROZEN ALPHA WIRE**

```http
GET /api/data/diagnostics?node_id={id}&range={range}&resolution={auto|raw|1h}
GET /api/data/battery?node_id={id}&range={range}&resolution={auto|raw|1h}
```

Custom Range verwendet alternativ `start` und `end` als UTC-Timestamps. `range` und `start/end` schließen einander aus. `auto` verwendet Raw für bis zu 24 Stunden und `1h` darüber. Explizites Raw unterliegt Retention und einer serverseitigen Punktgrenze.

Diagnostics Response:

```text
node_id
range {start,end}
source: raw | downsampled
resolution: raw | 1h
points[] {
  timestamp,
  rssi: number | null,
  heap_free: number | null,
  heap_min: number | null,
  i2c_resets: integer | null,
  wifi_reconnects: integer | null,
  mqtt_reconnects: integer | null,
  watchdog_resets: integer | null
}
```

Battery Response:

```text
node_id
range {start,end}
source: raw | downsampled
resolution: raw | 1h
points[] {
  timestamp,
  battery_voltage: number | null,
  battery_percent: number | null,
  usb_present: boolean | null
}
```

Alle Point-Felder außer `timestamp` sind nullable. Ein fehlendes Feld im Influx-Punkt bleibt null und wird weder als `0` noch durch Forward Fill erfunden.

Bei `source=raw,resolution=raw` besitzen Gauge-Felder den oben genannten Scalar-Typ. Bei `source=downsampled,resolution=1h` verwenden `rssi`, `heap_free`, `heap_min`, `battery_voltage` und `battery_percent` exakt diesen Shape oder null:

```text
{ mean: number | null, min: number | null, max: number | null }
```

Downsampled Counter liefern für Alpha ausschließlich den letzten beobachteten kumulativen Integer-Wert des Buckets unter demselben Counter-Feldnamen oder null. Downsampled `usb_present` ist der letzte beobachtete Boolean des Buckets oder null. Counter werden nie gemittelt und nicht implizit zu einem Delta umgedeutet. Ein optionales reset-aware Delta benötigt später einen separat benannten Contract-Fakt. Ein Counter-Rückgang zwischen zwei aufeinanderfolgenden gelieferten Werten ist normativ eine Sequenzgrenze beziehungsweise ein Reset/Wrap; Consumer brechen dort die Counter-Linie und dürfen weder einen negativen Delta- noch einen Fehlerwert anzeigen.

Eine Response besitzt genau eine `source`/`resolution` und mischt Raw- und Downsampled-Points nicht still. Retention-Gaps bleiben Gaps. Empty ist `200` mit `points=[]`; fehlender Node ist `404`; Influx-Ausfall ist ein begrenzter `503`, kein leerer Verlauf.

**Pass-A CQ Implementation Guard:** Die Zielaggregation dieses Abschnitts bleibt unverändert, ist aber noch nicht vollständig durch die heutigen Continuous Queries erfüllt. Diagnostics-Gauges können CQ-Änderungen für die geforderten `mean|min|max`-Werte benötigen. Battery Voltage und Percent benötigen CQ-Änderungen oder eine äquivalente Quelle für `mean|min|max`. Kumulative Counters verwenden bereits passend `last` pro Bucket. Diese Arbeiten sind Pass-A-Acceptance und blockieren den Dokument-Freeze nicht.

## 43. Technical Events

`GET /api/nodes/{node_id}/events` bleibt separate technische History mit Cursor-Pagination. Alert Events werden nicht eingemischt.

Alpha verspricht nur Kategorien mit tatsächlichen Producern:

- `connectivity` für Connectivity-Transitions;
- `sensor` für Sensor-Lesefehler;
- `lifecycle` für Safe-Mode-Eintritt/-Exit, sobald Safe Mode Pass A erfüllt.

`command`, `firmware`, `camera` und `system` sind nicht allein wegen des SQLite-Enums unterstützt. Command-/OTA-History bleibt über Commands verfügbar. Jeder Event-Item enthält `node_id`, `event_id`, `category`, `severity`, `code`, `message`, `occurred_at` und `details`.

## 44. Realtime

REST-Reconciliation bleibt kanonisch; ein Replay Buffer ist nicht erforderlich.

| Event | Kanal | betroffene Queryfamilien / lokale Wirkung |
| --- | --- | --- |
| `node_updated` | `nodes` | Node Snapshot, Node Lists, Garden Topology |
| `node_connectivity_changed` | `nodes` | Assessment, Node Snapshot, Node Lists, Garden Health |
| `node_runtime_changed` | `nodes` | Assessment, Node Snapshot, Node Info |
| `node_removed` | `nodes` | Node Detail, Node Lists, Garden Detail/Topology, Garden Health und alle aktiven Node-scoped Queries; danach Parent-Navigation |
| `sensor_reading` | `data:{node_id}` | Inventory, Assessment, aktuelle/history Reading Query |
| `sensor_error` | `data:{node_id}` | Inventory, Assessment, Reading Error/History |
| `diagnostics_update` | `data:{node_id}` | Node Snapshot, Assessment Signal, Diagnostics History |
| `battery_update` | `data:{node_id}` | Node Snapshot, Assessment Power/Actions, Battery History |
| `config_sync_changed` | `commands:{node_id}` | Node Snapshot, Assessment, Inventory, Tab Capability und Config/Revision Queries |
| `command_status_changed` | `commands:{node_id}` | Command List/Detail einschließlich per-Command Retry-Availability; Assessment node-level Actions soweit betroffen; Payload enthält `node_id` |
| `alert_triggered/resolved` | `alerts` | Reading Alert History/Health; Trust nur falls eigener Reliability-Fakt entsteht |
| `snapshot_available` | `camera:{node_id}` | Snapshot List/Camera Empty State |
| `snapshot_fetch_failed` | `camera:{node_id}` | Snapshot Request/Camera Error State |
| `timelapse_ready` | `camera:{node_id}` | Timelapse List/Detail; genau dieser Name ist Alpha-kanonisch |
| `calibration_sample` | `calibration:{node_id}` | lokaler aktiver Workflow plus Inventory-/Calibration-REST-Abgleich |
| `calibration_stability` | `calibration:{node_id}` | lokaler aktiver Workflow |
| `calibration_timeout_warning` | `calibration:{node_id}` | aktiver Workflow und zugängliche Warnung |

Eventnamen und Emitter müssen vor Pass B übereinstimmen. Events tragen Fakten/IDs, keine zweite Trust- oder Completeness-Berechnung. Nach Reconnect werden alle aktiven Node-Detail-Queries invalidiert.

`node_removed` behält seinen bestehenden öffentlichen Payload mit `node_id` und den nullable Name-/Garden-/System-Snapshots vor dem Remove. Die Generation-Correlation bleibt eine serverseitige Integrity-Grenze; ein Late Ack ohne passende aktive Generation darf keine neue aktive Registrierung mutieren.

Der bestehende Low-Volume-Channel `nodes` trägt verbindlich `node_updated`, `node_connectivity_changed`, `node_runtime_changed` und `node_removed`. High-frequency node-spezifische Telemetrie bleibt auf `data:{node_id}` mit `sensor_reading`, `sensor_error`, `diagnostics_update` und `battery_update`. Es wird kein generischer `node:{node_id}`-Channel eingeführt.

## 45. Accessibility

| Normative Regel |
| --- |
| Breadcrumb ist ein beschriftetes semantisches `nav`. |
| Tabs verwenden `tablist`, `tab`, `tabpanel`, `aria-selected` und roving Keyboard Focus. |
| Tabs verwenden verbindlich Manual Activation. |
| Left/Right Arrow bewegt nur den Fokus zwischen Tabs und aktiviert keinen Tab. |
| Enter/Space aktiviert den fokussierten Tab. |
| Ein unavailable Tab bleibt mit `aria-disabled=true` und zugänglicher Reason im roving Focus, zählt nicht als Default und blockiert Enter/Space kontrolliert. |
| Verschwindet der aktive Tab, wird der nächste kanonisch usable Tab aktiviert, fokussiert und ein nicht user-initiierter Wechsel zugänglich angekündigt. |
| Ungültige oder unavailable explizite Tab-/Deep-Link-Auswahl normalisiert auf den kanonisch usable Fallback per History `replace`, nie per `push`. |
| Disclosures verwenden `aria-expanded` und `aria-controls`. |
| Dialoge besitzen Initial Focus, Focus Trap, Escape und Focus Return. |
| Verschwindet ein fokussiertes Reading durch Applied-Config-Wechsel, geht Focus zum nächsten sinnvollen surviving Reading oder zum Readings-Section-Owner, nie unkontrolliert zu `body`. |
| Nach Remove navigiert die UI zur kanonischen Parent-/Inventory-Fläche und setzt Route Focus auf deren Page Heading; Onboarding Redirect verwendet dieselbe Shared Route-/Page-Heading-Focus-Konvention. |
| Interaktive Elemente sind nicht verschachtelt. |
| Touchziele erreichen im Touchkontext mindestens 44 px. |
| Focus Rings verwenden Tokens und bleiben sichtbar. |
| Status wird nie nur über Farbe oder Bars vermittelt. |
| Safe-Mode-/Error-Messages sind programmatisch benannt und bei dynamischem Auftreten angemessen angekündigt. |
| Erklärbare unavailable Actions bleiben mit Reason per Focus und Screenreader zugänglich. |
| Charts besitzen textuelle Zusammenfassung; Tooltips sind nicht die einzige Informationsquelle. |
| `prefers-reduced-motion` wird respektiert. |
| Light und Dark Mode erfüllen mindestens WCAG AA. |

## 46. Styling

- Aktuelle Design Tokens haben Vorrang vor historischen JSX-Werten.
- Resting Surfaces verwenden Borders, keine Shadows.
- Shadows sind transienten Layers vorbehalten.
- Historische Radien, Legacy-`--color-*`, Inline-Farbwerte und starre Desktopbreiten werden nicht restauriert.
- Dashboard-/Evidence-Flächen reflowen/adaptieren ohne allgemeines hartes Max-width.
- Prose darf `--measure-prose` verwenden; Messzeilen und Charts nicht.
- Dark Mode verwendet ausschließlich passende Token-Surfaces/-Borders.
- Motion dient Continuity oder echter Liveness und erzeugt keine dekorative Dringlichkeit.
- Schmale Viewports priorisieren Value, State und Disclosure; technische Spalten wandern in Disclosure statt horizontal zu überlaufen.

## 47. Empty / Hard States

| Zustand | kanonisches Verhalten |
| --- | --- |
| Node loading | Shell-/Header-Skeleton ohne Trust- oder Normalclaim |
| Node 404 | blockierender Not-found State; keine leere Node-Seite |
| discovered/onboarding | Route Redirect nach erfolgreichem State-Read |
| provisioniert, keine Applied Config | Trust/Completeness unknown; Config führt; keine erfundenen Rows |
| bekannte Applied Config ohne Measurements | Readings-Tab fehlt; Completeness not_applicable |
| Camera-only Node | Camera ist erster Tab; kein leerer Readings-Tab |
| erwartete Measurements, nie berichtet | Rows bleiben sichtbar: `Waiting for first reading` |
| Node offline | vorhandene letzte Werte bleiben mit Timestamp; Trust unreliable; keine aktuelle Plant-Health-Behauptung |
| Node stale | Trust attention; Rows verwenden ihren eigenen Hub State |
| `sleep_schedule=expected`, Phase awake/unknown | kein Fehler; keine Sleeping-Copy; optionaler Hub-Countdown |
| `sleep_phase=sleeping` | Sleeping-Copy und optionaler Hub-Countdown nur soweit sie stale/offline nicht verdecken; Connectivity bleibt eigener Fakt |
| Safe Mode | prominenter Honest-System-Block; Trust unreliable |
| Runtime unknown | unavailable, kein falscher Default |
| Config pending | sichtbarer Lifecycle; Applied bleibt Reality |
| Config rejected | Reject Reason und Recovery Action gemäß Availability |
| Sensor Error | betroffene Row failed; kein generischer Node-Health-Mix |
| Camera ohne Frame | `Waiting for the first frame` |
| History erfolgreich leer | abgegrenzter Empty State, kein Requestfehler |

Finale Empty-State-Copy folgt dem Muster „What happened / what it means / what to do next“, darf aber keine im Wire fehlende Ursache erfinden.

## 48. Error Boundaries

| Ressource | Fehlergrenze |
| --- | --- |
| Node Snapshot | blockiert die Seite; Retry; 404 separat |
| Assessment | Header zeigt Trust/Preconditions unavailable, nicht reliable; Tabs aus anderen kanonischen Ressourcen dürfen bleiben |
| Inventory | Readings-Fläche zeigt begrenzten Fehler; keine Latest-/Desired-Ersatzunion |
| Reading History | nur geöffnetes Disclosure betroffen; Latest Row bleibt |
| Alerts/Rules | nur Watched-by/Event-Bereich betroffen; Reading State bleibt |
| Config | Config Tab begrenzt; Node Snapshot/Readings bleiben |
| Calibration | Wizard/History begrenzt; aktive Applied Calibration wird nicht lokal umgedeutet |
| Camera | Camera Tab begrenzt; Node Header bleibt |
| Diagnostics/Battery History | jeweilige Node-Info-Sektion begrenzt |
| Commands/OTA | jeweilige Action/History begrenzt; kein vorzeitiger Success |

Erfolgreiche leere Responses und Requestfehler bleiben getrennt. Teilreads werden ausschließlich über IDs verbunden. Race/Missing Joins lösen Reconciliation aus und erzeugen keinen lokalen Ersatzstatus.

Cached Data darf nach einem fehlgeschlagenen Refetch sichtbar bleiben, wenn es nützlich ist, aber nur als stale/unavailable qualifiziert, mit letztem erfolgreichem Evaluation-/Observation-Zeitpunkt und Retry. Insbesondere darf ein cached `trust=reliable` nach einem Assessment-Fehler nicht als unqualifizierter aktueller Normalzustand fortbestehen. Assessment- und Inventory-Fehlergrenzen bleiben unabhängig; der Ausfall einer Ressource erzeugt keine Ersatzwahrheit aus der anderen.

### 48.1 Common API Errors

Neue Node-Detail-Wires verwenden die bestehende NodeGarden-Konvention. Nicht-feldbezogene Fehler haben einen stabilen Code:

```json
{"error": "stable_error_code", "message": "Default user-facing fallback."}
```

Query-/Input-Validation verwendet:

```json
{"errors": [{"field": "range", "code": "invalid_range", "message": "Default user-facing fallback."}]}
```

`error` beziehungsweise `errors[].code` ist semantische Autorität; Message ist Alpha-Fallback und keine Logikquelle. Für die neuen Wires gilt mindestens:

| Ressource | stabile Fehler |
| --- | --- |
| Node Snapshot | `404 node_not_found`; `503 node_detail_unavailable` bei relevanter Dependency-/Service-Failure |
| Inventory | `404 node_not_found`; `503 telemetry_unavailable`; Telemetry-Failure ist nie `200 coverage=unknown` |
| Assessment | `404 node_not_found`; `503 assessment_unavailable` |
| Diagnostics/Battery | `404 node_not_found`; `422` mit `invalid_range`, `invalid_time_range` oder `invalid_resolution`; `503 telemetry_unavailable` |
| Find | die Codes und Status aus §35 |

`200 points=[]`, `200 coverage=unknown` und HTTP-Fehler bleiben drei verschiedene Zustände. Absent Body oder freie Strings sind für diese neuen Wires kein Frozen-Zielshape.

## 49. Deferred

- user-editable Measurement Friendly Names;
- System Detail Route;
- zusätzliche Measurement-View-Modi;
- Board Hero;
- Top-five Live Strip;
- Factory Reset / automatische Rediscovery UX;
- allgemeine Raw-MQTT-Retention;
- AI Diagnostics;
- Remote-/Pro-only Capabilities;
- neue Camera-Metadata ohne bestehenden Vertrag;
- `reprovisioning_required`;
- weitere Device-Naming-Neuentscheidung jenseits `Node Info`.

Deferred Punkte dürfen nicht durch Fixtures, lokale Felder oder Frontendheuristiken vorweggenommen werden.

## 50. Backend/Firmware Pass Requirements

### A1 — Node Truth

1. Node Trust/Completeness Projection gemäß Abschnitt 41;
2. öffentliche Applied Inventory Projection gemäß Abschnitt 40;
3. zentrale Measurement Metadata inklusive BH1750/PIR-Konsistenz;
4. stabile Order;
5. Node Detail Response Model gemäß Abschnitt 39;
6. serverseitige Assessment-Komposition pro Request-Auswertung, logisch konsistente Status/Reasons trotz zulässigem Cross-Store Observation Skew und Regressionstests;
7. dreifache Applied-Revision-Korrelation zwischen Snapshot, Assessment und Inventory ohne Frontend-Compose;
8. vollständiger node-level Action-Keyset, target-/resource-specific Availability-Grenzen sowie stabile Node-Detail-Error-Envelopes.

### A2 — Runtime / Sleep / Safe Mode

1. `expected_contact_interval_seconds` und `next_expected_contact_at` aus der tatsächlich angewandten Scheduler-/Cadence-Semantik, nicht aus Liveness Threshold oder Grace;
2. getrennte `sleep_schedule`- und `sleep_phase`-Projektion statt Battery-Alias;
3. Safe-Mode-Firmware-/Runtime-Fakten oder ausdrücklich begrenzter generischer Fallback;
4. feldgenaue Observation-Timestamps gemäß §32/§39 und keine scheinbare Auffrischung retained sparse Runtime-Felder;
5. tatsächlicher `node_runtime_changed`-Emitter auf dem bestehenden `nodes`-Channel.

Der Alpha-Countdown ist nicht auf eine firmware-bestätigte physische Wake-Time blockiert. Er zeigt die Hub-Erwartung des nächsten Check-ins.

### A3 — Action / Commands

1. vollständige node-level Availability Projection sowie kanonische per-Device-, per-Command-, per-Measurement-/Range-, per-Rule-Scope- und per-Camera-Availability gemäß §33;
2. persistente Delivery-/Timeout-/Retry-Semantik einschließlich `queued_until_contact`;
3. Battery/Backup Queue-/Check-in-Delivery für versprochene Actions, ohne aktives Aufwecken zu behaupten;
4. plural Find Route, stabiler Accepted-/Error-Shape, Dedup und echter Firmware-Ack;
5. `command_status_changed` mit `node_id`;
6. funktionierende OTA-/Find-/Sleep-/Keep-awake-/Snapshot-Firmwarepfade oder ehrliches `firmware_not_supported`;
7. Runtime-Intent-Ordering, Idempotency, Dedup, Supersession, terminales `superseded` und Ack-Reconciliation.

### A4 — History / Realtime

1. Diagnostics-/Battery-GETs mit nullable Partial Points, Counter-Last-Semantik und homogener Resolution; Diagnostics- und Battery-Gauge-CQs beziehungsweise äquivalente Quellen liefern die Zielaggregation aus §42;
2. Runtime-/Diagnostics-/Battery-Reconciliation;
3. vereinbarte tatsächliche Technical-Event-Producer;
4. Camera Eventnamen/Emitter;
5. Calibration Timeout Event;
6. REST-Reconciliation-Tests nach Reconnect;
7. `node_removed`-Emitter sowie Config-Apply-Reconciliation von Snapshot, Assessment, Inventory, Capability-Roster und Config.

### A5 — Lifecycle / Integrity

1. konsistente Remove Lifecycle-/Retention-/Attribution-Strategie mit Generation-Correlation und Late-Ack-Guard, ohne vorgeschriebene Speicherarchitektur;
2. direkte Node-Rule-Löschung;
3. In-memory Calibration-/Scaling-Cleanup;
4. explizite Media-Retention;
5. atomare Calibration Promotion/Invalidation;
6. Config-/Command-Integrität und Raw-Point-Limit;
7. versionierte allow-listed Hardware-Projektion mit Bounds und Redaction.

Kein Frontend-Pass darf eine fehlende Pass-A-Wahrheit lokal ersetzen.

### Pass A Acceptance Criteria

Diese Kriterien müssen für den Abschluss von Pass A erfüllt sein, nicht für den Dokument-Freeze:

- Node Snapshot, Inventory und Assessment einschließlich feldgenauer Observation- und Applied-Version-Korrelation sind implementiert und dokumentiert;
- tatsächliche Scheduler-/Sleep-/Safe-Mode-Fakten und erforderliche Firmware Commands funktionieren oder werden kanonisch als unsupported projiziert;
- Command Delivery, Runtime-Intent-Supersession, Generation-/Late-Ack-Guards und Remove Lifecycle sind implementiert;
- Diagnostics-/Battery-Endpunkte und die in §42 benötigten CQ-/Datenquellenänderungen sind umgesetzt;
- vereinbarte WebSocket Emitter und REST-Reconciliation sind implementiert;
- target-/resource-specific Calibration-, Retry-, Export-, Rule- und Camera-Availability folgt §33;
- API-, SQLite- und Influx-Dokumentation ist an die tatsächlich umgesetzten Shapes/Migrationen angepasst;
- Contracttests sind ausführbar und grün, einschließlich erforderlicher Schema-/CQ-/Lifecycle-Migrationen.

## 51. Implementation Order

```text
Pass A — Backend / Firmware / Realtime truth
Pass B — Shared models, hooks, action availability and reconciliation
Pass C — Node Detail shell, header and readings
Pass D — Config, Analog Scaling and Calibration
Pass E — Camera integration
Pass F — Node Info deep evidence
Pass G — strict review and browser acceptance
```

Diese Reihenfolge bleibt sinnvoll, weil Shell/Readings von Truth und Inventory abhängen, Config/Calibration einen eigenen Lifecycle besitzen, Camera zusätzliche Firmware-/Media-Grenzen hat und Node Info erst nach stabilen History-Wires vollständig werden kann. Ein Pass gilt erst als abgeschlossen, wenn seine Contracttests grün sind und seine öffentlichen Shapes dokumentiert sind.

## 52. Test Contract

Spätere Pass-A-/Implementierungsabnahme umfasst mindestens:

### Truth und Inventory

- guter und schlechter Reading-Wert verändern Trust nicht allein;
- einzelnes failed Reading → Attention;
- ein failed plus zwei never-reported → Attention;
- alle erwarteten Outputs failed → Unreliable;
- alle Measurement-States stale bei Connectivity online beziehungsweise alle unknown → Trust unknown ohne stärkeres Finding;
- `expected_count=0` löst niemals Full Measurement Failure aus;
- Never-reported → Completeness incomplete und sichtbare Row;
- Safe Mode → Unreliable ohne geratenen Reason;
- Safe Mode plus `expected_count=0` → Completeness not_applicable;
- Safe Mode plus älterer stale Inventory-Snapshot → Assessment-normalisiertes Ergebnis, keine Frontendnormalisierung;
- Runtime Unknown mit und ohne frische Readings;
- sparse Runtime-Payload aktualisiert ausschließlich tatsächlich gelieferte Facts und keinen retained sibling Value/Timestamp;
- BME-/BMP-Multi-output IDs, Metadata und Reihenfolge;
- Friendly Names/Units vor dem ersten Reading;
- stabile Order bei Statuswechsel und WebSocket Arrival;
- Camera-only/measurement-less Node kann bei ausreichender Capability-/Runtime-Evidenz reliable sein;
- Camera Waiting for first frame verändert Trust nicht allein;
- Hardware Capability `true|false|null` bleibt unterscheidbar;
- `coverage=unknown` wird weder als bekannte leere Capability noch als Requestfehler behandelt;
- Snapshot/Assessment/Inventory v13/v12/v12 sowie v13/v13/v12 → Refetch/Reconciliation, keine kombinierte Aussage;
- bekannte Applied v12 plus nicht ladbares Payload behält `applied_version=12` bei Unknown Coverage;
- unbekannte Snapshot-Identität erzeugt bei übereinstimmendem bekannten Assessment/Inventory-Paar allein keinen Mismatch;
- Reading Health wird nur für erwartete Rows mit `state=ok` als aktuell gezeigt.

### Freshness, Sleep und Config

- `sleep_schedule` und `sleep_phase` in allen Kombinationen, insbesondere expected+awake versus expected+sleeping;
- erwarteter Sleep mit/ohne `next_expected_contact_at`;
- Countdown null → `Expected now`, keine lokale stale Transition;
- Check-in overdue, aber innerhalb Hub-Grace;
- stale/offline Transition bleibt backend-owned;
- Config pending/rejected;
- Applied-vs-Desired Drift;
- fehlende/ungültige Applied Coverage.

### Actions und Workflows

- jede node-level Action-Matrix-Zelle und kombinierte Zustandspriorität;
- Calibration Availability unterscheidet mehrere `device_id`-Targets; Retry Availability unterscheidet mehrere `command_id`-Items;
- Export existiert nur im konkreten Measurement-/Range-/History-Kontext; Rule- und Timelapse-Availability bleiben in ihren kanonischen Target-Ressourcen;
- Safe-Mode Recovery Hints enthalten nur node-level IDs und erzeugen keine zweite Availability;
- Sleep Action Availability und zugänglicher Reason;
- Find sleeping → `queued_until_contact`; Find unerwartet stale/offline → blocked;
- Find dedupliziert/queued/sending/acknowledged/error; Blinking erst nach Ack;
- queued Keep Awake wird durch jüngeren Sleep-Intent terminal superseded; sent-versus-queued Ordering wird reconciled;
- OTA blocked/queued/recovery;
- Calibration Active plus gleichzeitig `calibrating|pending_apply`, per-Device Availability und atomarer Ack;
- Raw Applied/Desired Vergleich;
- Remove Retention, historische Zuordnung, Rules, Memory, Media und `node_removed`;
- Late Ack einer entfernten Generation kann keine später aktive Generation mutieren;
- physisches Gerät bleibt unreset.

### Integration und UI

- Node Detail Wire Nullability für fresh/runtime-less/camera Nodes;
- Diagnostics/Battery raw/downsampled/empty/error;
- Diagnostics/Battery Partial Points, Counter Reset/Wrap, Zielaggregation und einheitliche Response-Resolution;
- cached reliable plus fehlgeschlagener Assessment-Refetch → qualifiziert stale/unavailable mit Retry;
- initialer Tab-Roster springt nicht durch Resource Arrival; Coverage Unknown bleibt sichtbar unavailable und wird weder Default noch aktivierbar;
- später usable Readings ersetzt den aktiven Camera Tab nicht automatisch;
- dynamisch entfernter Tab/Reading erhält die festgelegte Focus-Recovery; ungültige/unavailable Deep Links normalisieren per History `replace`;
- Technical Event Pagination/Producer;
- jedes WebSocket Event invalidiert die vereinbarte Query;
- Reconnect REST-Reconciliation;
- Keyboard Tabs/Disclosures/Menüs/Dialoge;
- Focus Trap/Return und keine Nested Interactives;
- Status ohne Farbe, Availability Reason per Screenreader;
- 44-px Touch Targets;
- schmaler Viewport ohne Verlust der Kerninformation;
- Light/Dark Mode und Reduced Motion.

## 53. Freeze Checklist — criteria satisfied

Dokument-Freeze bedeutet:

> The target contract is sufficiently explicit to implement without inventing product semantics.

Er bedeutet nicht, dass Pass A bereits implementiert ist. Der Contract wurde auf `Frozen Alpha contract` gesetzt, nachdem diese Contract-Gates erfüllt wurden:

- [x] Produktentscheidungen sind geschlossen;
- [x] State Machines und Hard-State-Prioritäten sind eindeutig;
- [x] Source-of-Truth Ownership ist eindeutig;
- [x] öffentliche Wires sind vollständig genug spezifiziert;
- [x] Null-/Unknown-/Absent-/Error-Semantik ist eindeutig;
- [x] Applied-Version-/Lifecycle-/Generation-Correlation ist eindeutig;
- [x] node-level und target-/resource-specific Action Granularity ist eindeutig;
- [x] Sleep Schedule, Phase und tatsächlich angewandte Cadence besitzen eine eindeutige Zielsemantik;
- [x] Remove Lifecycle, Retention und Generation besitzen eine eindeutige beobachtbare Zielsemantik ohne erzwungene Speicherstrategie;
- [x] keine notwendige Frontend-Ersatzwahrheit verbleibt;
- [x] die technische Zielsemantik ist prinzipiell implementierbar.

Firmware Commands, Safe Mode, WebSocket Emitter, Diagnostics-/Battery-Endpunkte, CQ-Änderungen, Command Delivery, ausführbare/grüne Tests, Dokumentationsupdates und Remove-Schema-/Lifecycle-Arbeit sind ausdrücklich Pass-A-Acceptance gemäß §50 und keine Dokument-Freeze-Gates.

### Freeze result

Es verbleiben keine offenen Produktfragen oder Contract-Mehrdeutigkeiten. Alle verbleibenden TODOs beschreiben Pass-A-/Implementierungsarbeit, nicht eine vor der Implementierung neu zu treffende Produktentscheidung.

### Adversary Findings Ledger

| Finding | Freeze-Historie |
| --- | --- |
| ADR-001–ADR-022 | resolved in this Contract |
| ADR-023 | implementation guard retained: Liveness Threshold ist keine nominale Check-in-Cadence |
| ADR-024 | no contract change required |
| FR-001–FR-003 | resolved in this Contract |

---

## Anhang — Wired Camera Pass 3 (Live View, Camera Runtime State, Camera Settings)

> Stand: 2026-08-19. Ergaenzung zum eingefrorenen Contract. Sie aendert nur
> Camera-spezifische Semantik; alle uebrigen Regeln bleiben unveraendert.
>
> Vollstaendige Begruendung: [`../CAMERA_RUNTIME_CONTRACT.md`](../CAMERA_RUNTIME_CONTRACT.md).

| Herkunft | Normative Regel |
| --- | --- |
| **N** | `camera_live` ist `immediate`, sobald eine Camera konfiguriert ist, `camera_state == "ready"` gilt und der Node erreichbar ist. Die Firmware liefert `/stream`; die fruehere Projektion `blocked`/`firmware_not_supported` ist damit ueberholt. |
| **N** | `camera_live` wird nie `queued_until_contact`. Eine Live View ist ein Vorgang im Jetzt und kein spaeter zustellbarer Befehl. |
| **N** | `snapshot_request` war in Pass 3 noch nicht verfuegbar. Die juengere Pass-4-Ergaenzung unten ersetzt diese historische Regel durch den generation-bound `camera_capture`-Pfad. |
| **N** | Der Camera Tab bleibt fuer eine konfigurierte Camera in jedem Runtime State sichtbar, ausdruecklich auch bei `failed` und bei nicht erreichbarem Node. |
| **N** | Camera Runtime State und Node Connectivity sind getrennte Achsen. Ein nicht erreichbarer Node wird als offline dargestellt, nicht als defekte Camera; der zuletzt gemeldete Camera State darf nur als Historie erscheinen. |
| **N** | Gespeicherte Snapshots und Timelapses bleiben unabhaengig vom Camera Runtime State verfuegbar. Live-Verfuegbarkeit und historische Medien sind zwei verschiedene Wahrheiten. |
| **N** | `failure_code` erscheint nicht als Produkttext. Er wird in Grower-Sprache uebersetzt; der rohe Code bleibt unter technischen Details erreichbar. |
| **N** | Eine Live View startet ausschliesslich auf Nutzeraktion. Sie belegt die Camera des Nodes, solange sie offen ist. |
| **N** | Jeder Live-Fehlerzustand bietet eine Wiederholung ohne Reload. `stream_in_use` ist ein eigener, ruhiger Zustand und keine Aussage ueber einen Defekt der Camera oder des Nodes. |
| **N** | `camera_state_changed` auf `camera:{node_id}` invalidiert Node Snapshot und Assessment. Kein Camera-Event schreibt Zustand in den Client-Cache; REST bleibt Autoritaet. |
| **N** | Camera Settings (Snapshot-Intervall, Snapshot-Aufloesung, Live-Aufloesung) laufen ueber die normale Config-Revision. Kein eigener Camera-Settings-Speicher, kein direkter Schreibzugriff auf den Node. |
| **N** | Storage wird angezeigt, nicht gewaehlt: Hub-Storage ist die einzige implementierte Ablage. Legacy-Werte `sd`/`both` bleiben lesbar und werden beim Speichern normalisiert. |
| **T** | `nodes.has_camera` ist keine operative Autoritaet. Der Wert stammt aus einem `camera_module`-Feld, das die Firmware nie veroeffentlicht, und ist fuer eine echte ESP32-CAM `false`. |

### Ereignistabelle — Ergaenzung

| Event | Channel | Wirkung |
| --- | --- | --- |
| `camera_state_changed` | `camera:{node_id}` | Node Snapshot und Assessment werden invalidiert |

---

## Anhang — Wired Camera Pass 4 (Manual Snapshot und Timelapse-Haertung)

> Stand: 2026-08-19. Diese juengere Camera-Ergaenzung ersetzt nur die
> widersprechende Pass-3-Manual-Snapshot-Regel; alle anderen Frozen Regeln
> bleiben bestehen.

| Herkunft | Normative Regel |
| --- | --- |
| **N** | `snapshot_request` ist fuer eine aktuell provisionierte, konfigurierte, erreichbare und runtime-`ready` Camera `immediate`. Der Hub erzeugt genau einen generation-bound `camera_capture`-Command. |
| **N** | Live behaelt Camera-Ownership. Waehrend Live oder eines anderen Captures wird Manual Snapshot fail-fast mit `camera_busy` abgelehnt und nicht unbegrenzt gequeued. |
| **N** | Der Command-ACK `captured` bestaetigt nur Firmware-Ausfuehrung. Erst ein `stored` Snapshot mit der korrelierten `capture_id` ist sichtbarer Erfolg. REST bleibt Media-Autoritaet; Realtime invalidiert nur. |
| **N** | UI-Zustaende lauten `Take snapshot`, `Taking snapshot…`, nach Capture-ACK `Saving snapshot…`, danach neues Bild oder ruhige Fehlererklaerung mit Retry. Bestehende Medien bleiben waehrenddessen nutzbar. |
| **N** | Manual und scheduled Snapshots benutzen denselben Event-, Validierungs-, Persistenz-, REST- und `snapshot_available`-Pfad; `trigger_type` unterscheidet sie. |
| **N** | Ein Timelapse-Job pinnt seine exakt geordnete Source-Menge. Retention ueberspringt gepinnte Quellen; manuelles Loeschen liefert `snapshot_in_use`. |
| **N** | Pro Node existiert hoechstens ein `pending`/`rendering` Timelapse. Busy ist ein ruhiger Konflikt, kein Camera-Defekt. |
| **N** | Ein fehlgeschlagener Render zeigt `Timelapse couldn't be created` plus uebersetzte stabile Ursache. Raw ffmpeg stderr ist kein Produkttext. Retry erzeugt einen neuen Job. |

### Ereignistabelle — Pass 4

| Event | Channel | Wirkung |
| --- | --- | --- |
| `snapshot_available` | `camera:{node_id}` | Snapshot-Liste invalidieren; korreliertes REST-Objekt entscheidet ueber Manual-Success |
| `snapshot_fetch_failed` | `camera:{node_id}` | Snapshot-Liste/aktuellen Manual-Vorgang refetchen; REST-Fehlerkategorie anzeigen |
| `timelapse_ready` | `camera:{node_id}` | Timelapse-Liste und Detail refetchen; REST-Status entscheidet ueber Erfolg/Fehler |
