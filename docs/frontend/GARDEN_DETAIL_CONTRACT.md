# NodeGarden — Garden Detail Contract

> [P6.4 route and presentation changes](Frontend_Information_Architecture.md#p64--living-home-and-details) apply to this contract. Earlier layout and route descriptions remain here for context.

> Status: Frozen Alpha contract
>
> Route: `/gardens/:gardenId`
>
> Stand: 2026-08-04
>
> Scope: Produkt, Daten, Interaktion, Integration, Accessibility und visuelle Grenzen der Garden-Detail-Seite

Dieser Vertrag ersetzt keine historischen Quellen und ändert den eingefrorenen Overview-Vertrag nicht. Er schließt die in `GARDEN_DETAIL_RECOVERY_PROBE.md` (private record) und `GARDEN_DETAIL_BACKEND_CONTRACT_PROBE.md` (private record) untersuchten Garden-Detail-Fragen (historische Evidenz, kein Vertrag).

## Herkunftskennzeichnung und Normsprache

Jede normative Regel trägt eine Herkunft. In Tabellen gilt die Kennzeichnung der Spalte **Herkunft** für die gesamte Zeile; eine Kennzeichnung unmittelbar vor einem Regelblock gilt für den vollständigen Block.

| Kürzel | Bedeutung |
|---|---|
| **H** | historisch bestätigt |
| **V** | aus aktuellem Vertrag übernommen |
| **T** | technisch abgeleitet |
| **N** | neu entschieden |
| **D** | bewusst deferred |

`muss`, `darf`, `darf nicht`, `nur`, `bleibt` und `ist` sind normativ. Beispiele erläutern die Norm, erweitern sie aber nicht stillschweigend.

## 1. Rolle in der Informationsarchitektur

| Herkunft | Normative Regel |
|---|---|
| **H** | Die Informationsarchitektur bleibt `Overview → Garden Detail → Node Detail`. |
| **H** | Garden Detail dekomprimiert den Garden-Rollup in die einzelnen Urteile seiner Systeme. |
| **H** | Die Seite ist näher als Overview und weiter entfernt als Node Detail: Garden Detail entspricht dem Lesen auf Systemebene. |
| **H** | Garden Detail ist eine A→B-Naht mit klarer A-Dominanz. B dient hier nur der Triage zur Quelle. |
| **V** | Garden Detail ist keine Measurement-Evidenzseite. Werte, Kurven, Threshold-Bänder und technische Ursachenanalyse gehören auf Node Detail. |
| **H** | Es gibt keine System-Detail-Seite. Es wird weder eine Systemroute noch ein indirekter Ersatzscreen eingeführt. |
| **H** | Das System ist das inhaltliche Hauptobjekt: eine räumlich/funktional zusammengehörende Growing Method mit ihren Nodes. |

## 1.1 Handlungsbedarf ab P6.2

**[Owner O01](LIVING_ASSESSMENT.md)** ersetzt für das Nutzerurteil die
alten Achsenkombinationen und Texte in §§2–8, 10–11 und 20. Garten,
System und Node-Zeilen einschließlich direkter Garden Nodes verwenden
jeweils ihr eigenes `living` aus derselben Garden-Health-Antwort.
Die primäre Erklärung kann eine zusätzliche Datenlücke und die Anzahl
offener handlungsrelevanter Episoden begleiten. Die Quellverlinkung
benötigt weiterhin eine belegte Node-ID. Topologie, Kamerazugriff,
Zeitangaben und Setup bleiben eigene Fakten. Ein veralteter Stand ist
ausdrücklich als zuletzt bekannt zu kennzeichnen. Eine fehlende
Bewertung kann kein positives Urteil begründen.

## 1.2 Messkontexte im P6.3-Kandidaten

**T/D** Der heutige Pfad bleibt Garden Detail → Node Detail → Readings.
Der P6.3-Kandidat prüft die Elternkontexte isoliert. Eine künftige
Einbindung muss `ReadingsBoard` in den bestehenden Router-, Theme-,
Query- und WebSocket-Kontext einsetzen. Sie liefert `scope` mit
`kind` (garden oder system) und `id` sowie je zugehörigem Node die
abgeglichenen Daten aus `useNodeDetailState` als `BoardSource`.
Dazu gehören Snapshot, bestätigtes Measurement Inventory, angewandte
Konfiguration für die Intervallangabe und `livingCurrent` als `current`.
Die Elternseite verantwortet die vollständige Node-Auswahl, Lade- und
Fehlerzustände sowie Live-Abonnements aller beteiligten Nodes.

**T** Garden umfasst die Nodes seiner Systeme und die direkt dem Garten
zugeordneten Nodes. System umfasst nur Nodes mit seiner System-ID. Die
Gruppierung erfolgt im Garten nach System und direktem Node, im System
nach Node. Der Schlüssel enthält Node- und Measurement-ID. Der
[Node-Vertrag §§20–22](NODE_DETAIL_CONTRACT.md) regelt Focus und Compare.
Es entstehen hier keine neue Route und keine Messfläche im Garden Detail.

## 2. Garden-Level-Komposition

**H — historisch bestätigt**

- Die Seite hat keinen zweiten Steward.
- Der Page Header ist die einzige Garden-Zusammenfassung auf dieser Seite.
- Das Breadcrumb bildet den Weg `Overview › {Garden name}` ab.

**N — neu entschieden**

Der kompakte Garden Header enthält in dieser Hierarchie:

1. semantisches Breadcrumb;
2. Garden Name;
3. Garden Description, nur wenn sie nicht leer ist;
4. Systemanzahl;
5. organisatorische Anzahl aller sichtbaren Nodes aus `garden.nodes`;
6. organisatorische Anzahl aller sichtbaren gardenweiten Nodes aus `garden.nodes`, nur wenn größer null;
7. Freshness aus `garden.last_contact_at`;
8. Garden Health;
9. getrennte Garden Completeness;
10. Garden-Action-Menü.

**V — aus aktuellem Vertrag übernommen**

- Health und Completeness sind zwei getrennte Achsen.
- Ein bekannter Health-Alarm führt. Eine gleichzeitige Completeness-Abweichung bleibt als separate, visuell ruhigere Aussage sichtbar.
- Vollständige Completeness erhält keine permanente Normalzeile.
- `generated_at` darf nicht als sichtbare Freshness verwendet werden.
- Legacy-`status` darf keine der beiden Achsen ersetzen oder überschreiben.

### 2.1 Header-Zählregeln

| Herkunft | Wert | Singular | Plural | Sichtbarkeit |
|---|---|---|---|---|
| **T** | `garden.systems.length` | `1 system` | `{n} systems` | immer, auch `0 systems` |
| **N** | `garden.nodes.length` | `1 node` | `{n} nodes` | immer; enthält sichtbare Onboarding-Nodes |
| **N** | Zahl der `garden.nodes` mit `system_id = null` | `1 garden-wide node` | `{n} garden-wide nodes` | nur bei `n > 0`; enthält sichtbare Onboarding-Nodes |

**N — neu entschieden:** Diese sichtbaren Zahlen sind organisatorische Topology-Counts. Sie werden ausschließlich aus den Node-Summaries in `GET /api/gardens/{garden_id}` bestimmt und nicht aus der separaten `/api/nodes`-Response nachgezählt. Sie dürfen nicht als Health- oder Completeness-Teilnehmercounts interpretiert werden. `/api/garden-health` berücksichtigt weiterhin ausschließlich provisionierte Nodes. Die Bezeichnung `unassigned` erscheint nicht in der UI.

### 2.2 Freshness-Copy

| Herkunft | Kanonischer Fakt | Sichtbare Form |
|---|---|---|
| **V** | `last_contact_at` vorhanden, kein vollständiger Kontaktverlust | `Updated {relative time}` |
| **H** | kanonischer No-contact-Grund und `last_contact_at` vorhanden | `Last seen {relative time}` |
| **N** | `last_contact_at = null`, aber provisionierte Nodes existieren | `No contact yet` |
| **N** | keine provisionierten Nodes | keine technische Freshness; Empty-State-Copy führt |

**T — technisch abgeleitet:** Relative Zeit wird gegen die aktuelle Clientzeit dargestellt. Sie wird weder gegen `generated_at` noch aus Latest Readings berechnet.

## 3. Garden-Header-Zustände

### 3.1 Vollständige Zustandsmatrix

| Herkunft | Kanonische Bedingung | Führendes Verdict | Health-Grund | Completeness-Zeile |
|---|---|---|---|---|
| **V** | `health.status=green` und `completeness.is_complete=true` | `Everything looks steady` | keine | keine |
| **V** | `health.status=yellow` | Health-Verdict `Attention` | exakt `health.primary_reason.message` | nur bei Abweichung separat darunter |
| **V** | `health.status=red` | Health-Verdict `Critical` | exakt `health.primary_reason.message` | nur bei Abweichung separat darunter |
| **V** | `health.status=green` und Completeness unvollständig | `The rest looks steady` | keine | kanonischer Completeness-Grund |
| **V** | Health-Problem und Completeness unvollständig | Health-Verdict | Health-Grund zuerst | Completeness-Grund ruhiger danach |
| **N** | `health.status=null`, Grund `garden_no_contact` | `No contact` | keine grüne Aussage | kanonischer Completeness-Grund |
| **N** | `health.status=null`, belegtes Never-reported ohne Unknown Coverage | `Waiting for readings` | keine | kanonischer Never-reported-Grund |
| **V** | `health.status=null`, provisionierte Nodes, keine beurteilbaren Measurements, kein No contact/Waiting | `Readings unavailable` | keine | kanonischer spezifischer Grund |
| **N** | keine Systeme, keine provisionierten Nodes, aber mindestens ein garden-assigned Onboarding-Node | `Setup in progress` | keine | keine synthetische Coverage-Zeile; Onboarding-Zeilen bleiben sichtbar |
| **N** | keine zugeordneten Nodes | `No nodes yet` beziehungsweise vollständiger Garden-Empty-State | keine | keine synthetische Coverage-Zeile |

**V — aus aktuellem Vertrag übernommen**

- `Everything looks steady` ist nur bei vollständiger Beurteilbarkeit zulässig.
- `The rest looks steady` ist nur zulässig, wenn Health `green` und Completeness unvollständig ist.
- Bei `health.status = null` darf keine grüne Behauptung erscheinen.
- No contact, Readings unavailable, Waiting for readings und No nodes yet bleiben getrennte Zustände.
- Health-Zustand, Health-Grund und Health-Counts müssen aus demselben kanonischen Health-Finding stammen.

### 3.2 Health-Counts und Grammatik

| Herkunft | Feld | Singular | Plural |
|---|---|---|---|
| **V** | `health.alert_counts.critical` | `1 critical alert is open` | `{n} critical alerts are open` |
| **V** | `health.alert_counts.warning_or_error` | `1 warning to review` | `{n} warnings to review` |

**T — technisch abgeleitet**

- Counts sind unterstützende Garden-Header-Information, nicht Ersatz für Verdict oder Grund.
- Bei `red` wird der Critical-Count zuerst genannt. Ein gleichzeitig vorhandener Warning/Error-Count darf leiser ergänzt werden.
- Bei `yellow` darf ausschließlich `warning_or_error` verwendet werden.
- Der Client darf Counts nicht aus Alert Events nachzählen.
- Source-Node-Triage ist nur vorhanden, wenn `health.primary_reason.node_id` gesetzt ist, und führt dann zu `/nodes/{node_id}`.

## 4. System Grid

| Herkunft | Normative Regel |
|---|---|
| **H** | Systeme sind die visuellen und inhaltlichen Hauptobjekte der Seite. |
| **V** | System Cards erscheinen exakt in der Reihenfolge von `GET /api/gardens/{garden_id}`. |
| **T** | Der aktuelle Endpoint liefert damit Name aufsteigend; der Client sortiert nicht erneut. |
| **V** | Es gibt keine Sortierung nach Health, Completeness, Alertzahl, Nodezahl, Freshness oder Dringlichkeit. |
| **V** | Auf schmalen Viewports erscheint eine Spalte. |
| **V** | Zwei oder mehr Spalten sind nur zulässig, wenn der verfügbare Raum eine gute Card-Breite trägt. |
| **V** | Das Grid reflowt in die verfügbare Breite und verwendet keine historische feste 1160-px-Dashboardinsel. |
| **V** | Aktuelle Layout-, Spacing-, Radius- und Breakpoint-Tokens haben Vorrang vor historischen JSX-Werten. |

## 5. System Card

### 5.1 Verbindliche Struktur

| Herkunft | Element | Regel |
|---|---|---|
| **H** | Camera Thumbnail | optional und dem Verdict untergeordnet |
| **H** | System Name | führende Identität der Card |
| **V** | Health Verdict | ausschließlich aus `system.health.status` |
| **V** | Health Reason | ausschließlich aus `system.health.primary_reason` |
| **H** | Source-Triage | nur bei vorhandener Reason-Node-Referenz |
| **V** | Completeness | separate leise Abweichung, bei Normalzustand verborgen |
| **V** | Freshness | ausschließlich `system.last_contact_at` |
| **H** | Node Count | echter Disclosure-Button |
| **H** | Node List | inline aufklappbar; keine Systemseite |
| **H** | System Actions | `⋯`-Menü neben dem Verdict |

**H — historisch bestätigt**

- Die Card als Ganzes ist kein Link.
- Grund/Source, Node-Zeile und Camera Thumbnail sind getrennte Interaktionsziele.
- Node Disclosure ersetzt eine System-Detail-Route.

**V — aus aktuellem Vertrag übernommen**

Nicht enthalten sind:

- konkrete Measurement-Werte oder Units;
- Graphen oder Sparklines;
- Threshold-Bänder;
- technische Measurement-Chips;
- Config Sync;
- Firmware-, Board- oder Diagnoseevidenz;
- permanente technische Beweiszeilen;
- eine eigene Systemroute.

### 5.2 Node-Zählung in der Card

**N — neu entschieden**

- Der Disclosure-Count entspricht der Zahl der `garden.nodes`, deren `system_id` der ID dieses Systems entspricht; sichtbare Onboarding-Nodes sind eingeschlossen.
- Der Disclosure-Count wird nicht aus der separaten `/api/nodes`-Response nachgezählt.
- Singular ist `1 node`; Plural und Nullform sind `{n} nodes`.
- Der Count ist Navigation/Disclosure und darf nicht als provisionierter Health-Teilnehmercount interpretiert werden.

## 6. System-Card-Zustände

### 6.1 Vollständige Achsenmatrix

| Herkunft | Health | Completeness | Führende Copy | Zweite Aussage |
|---|---|---|---|---|
| **V** | `green` | vollständig | `Everything looks steady` | keine Completeness-Normalzeile |
| **V** | `yellow` | vollständig | `Attention` + Health-Grund | keine |
| **V** | `red` | vollständig | `Critical` + Health-Grund | keine |
| **V** | `yellow`/`red` | unvollständig | Health-Verdict und Health-Grund | kanonischer Completeness-Grund, leiser |
| **V** | `green` | unvollständig | `The rest looks steady` | kanonischer Completeness-Grund |
| **N** | `null` | No contact | `No contact` | kanonischer Grund und Last-seen-Freshness |
| **N** | `null` | Never reported, kanonisch belegt | `Waiting for readings` | Singular-/Plural-Copy aus Abschnitt 11.2 |
| **V** | `null` | stale/failed/unknown/offline | spezifischer Completeness-Zustand | `primary_reason.message` |
| **N** | `null` | leerer provisionierter Scope | `No nodes yet` beziehungsweise `Setup in progress` | Empty-State-Copy aus Abschnitt 11 |

**V — aus aktuellem Vertrag übernommen**

- Health-Verdict und Health-Reason müssen aus derselben kanonischen System-Health-Achse stammen.
- Ein Health-Grund ist nur klickbar, wenn `system.health.primary_reason.node_id` nicht null ist.
- Eine Completeness-Abweichung wird nie in Health eingefaltet.
- `No contact`, `stale`, `failed`, `unknown`, `never reported` und ein leerer organisatorischer Scope bleiben semantisch getrennt.
- `Healthy`, `All readings in range` und `No open alerts` sind verboten.

### 6.2 Completeness-Reason-Matrix

| Herkunft | `primary_reason.type` | Begrenzte Zustandsbezeichnung | Source-Link |
|---|---|---|---|
| **V** | `system_no_contact` | `No contact` | nur bei `node_id` |
| **V** | `offline_node` | `Node offline` | betroffener `node_id` |
| **V** | `measurement_failed` | `Reading failed` | betroffener `node_id` |
| **N** | `measurement_never_reported`, ohne Unknown Coverage | `Waiting for readings` | betroffener `node_id` |
| **V** | `measurement_stale` oder `node_stale` | `Readings stale` | betroffener `node_id` |
| **V** | `measurement_unknown`, `node_unknown` oder Applied-Coverage-`unknown` | `Readings unavailable` | nur bei `node_id` |
| **N** | Empty-Scope-`unknown` ohne provisionierte Nodes | `No nodes yet` | keiner |

**T — technisch abgeleitet:** Die Zustandsbezeichnung darf den kanonischen `primary_reason.message` begleiten, aber nie einen anderen Grund ersetzen oder aus Counts neu bestimmen.

## 7. Reason-Referenzen

**V — aus aktuellem Vertrag übernommen**

Die additive Reason-Shape bleibt unverändert:

```text
type
message
garden_id
garden_name
system_id
system_name
node_id
node_name
measurement_id
state
connectivity_status
severity
```

**N — neu entschieden**

- `garden_no_contact` befüllt `node_id` und `node_name` nur, wenn der Garden genau einen provisionierten Node besitzt.
- `system_no_contact` befüllt die Node-Felder nur, wenn genau ein System vom Finding bezeichnet wird und dieses genau einen provisionierten Node besitzt.
- Bei gruppierten Systemen, mehreren Nodes oder sonst mehrdeutiger Source bleiben die Node-Felder null.
- Es wird nie ein beliebiger erster Node gewählt.
- Garden- und Systemreferenz bleiben zum Finding-Scope passend; ein garden-wide Source Node behält `system_id = null`.

## 8. Node Disclosure

### 8.1 Inhalt und Navigation

| Herkunft | Normative Regel |
|---|---|
| **H** | Der Disclosure bleibt inline in der System Card. |
| **N** | Der Node Name führt jede Zeile. |
| **N** | Eine leise Connectivity-/Freshness-Aussage darf aus den direkten Node-List-Feldern erscheinen. |
| **N** | Ein Kameranode darf als sekundäre Rolle ausschließlich `Camera` tragen. |
| **N** | Bei `provisioning_state=provisioned` führt die ganze Node-Zeile zu `/nodes/{node_id}`. |
| **N** | Bei `provisioning_state=onboarding` oder `discovered` führt die ganze Node-Zeile zu `/onboarding/{node_id}`. |
| **N** | Ein separater Camera-Zugang erscheint nur bei einem provisionierten Node mit `camera_capable=true` und führt zu `/nodes/{node_id}/camera`. |
| **N** | Camera-Capability kommt ausschließlich aus `camera_capable` (BoardProfile). Das Legacy-Discovery-Flag `has_camera` ist bei einer echten ESP32-CAM `false` und ist keine Capability-Wahrheit. |
| **V** | Es wird keine Capability-Zusammenfassung aus Desired Config, Latest Readings, Driverwissen oder Hardwareprofilen erzeugt. |
| **N** | Boardnamen sind keine primäre Nutzererklärung und werden in dieser Zeile nicht als Rollen-Copy verwendet. |

### 8.2 Accessibility des Disclosure

**N — neu entschieden**

- Der Toggle ist ein echtes `button`-Element.
- Er besitzt `aria-expanded` und `aria-controls` auf die stabile ID der Node-Liste.
- Sein Accessible Name enthält Systemname, Anzahl und Aktion, zum Beispiel `Show 3 nodes in NFT` beziehungsweise `Hide 3 nodes in NFT`.
- Er besitzt einen sichtbaren tokenbasierten Focus Ring.
- Node-Zeile und separater Camera-Button werden nicht als verschachtelte interaktive Elemente implementiert.

## 9. Camera Thumbnail

### 9.1 Eligibility und Read

**N — neu entschieden**

Ein Thumbnail ist nur zulässig, wenn genau ein Node alle Bedingungen erfüllt:

```text
node.system_id = system.system_id
AND node.provisioning_state = provisioned
AND node.camera_capable = true
AND mindestens ein stored Snapshot existiert
```

Nur dann wird gelesen:

```http
GET /api/nodes/{node_id}/camera/snapshots?fetch_status=stored&limit=1
```

### 9.2 Zustandsmatrix

| Herkunft | Kamerakandidaten | Snapshotzustand | Ergebnis |
|---|---:|---|---|
| **N** | 0 | beliebig | kein Request, kein Thumbnail, kein Platzhalter |
| **N** | 1 | mindestens ein `stored` | neuesten gespeicherten Snapshot zeigen |
| **N** | 1 | kein `stored` | kein Thumbnail und kein reservierter Platz |
| **N** | 1 | nur `pending_fetch`, `fetch_failed` oder `pruned` | kein Thumbnail |
| **N** | >1 | beliebig | kein Snapshot-Request, keine Auswahl, kein Thumbnail |
| **N** | 1, aktuell offline | alter Snapshot ist `stored` | alter Snapshot darf sichtbar bleiben |
| **T** | 1 | Image-Endpoint liefert Fehler | Fehler bleibt auf Bildfläche begrenzt; Card-Achsen bleiben |

**N — neu entschieden**

- Die Auswahl ist deterministisch; eine zufällige oder erste Kamera ist verboten.
- Das Thumbnail führt zu `/nodes/{node_id}/camera`.
- Camera bleibt dem Systemverdict visuell untergeordnet.
- Im aktuellen Scope wird kein Camera-Batchendpoint eingeführt.

## 10. Garden-wide Nodes

**H — historisch bestätigt**

Nodes mit `system_id = null` erscheinen in einem unteren, flacheren Tier mit exakt:

```text
Garden-wide nodes
Nodes that watch the whole garden, not one system.
```

**N — neu entschieden**

- Garden-wide Nodes bleiben visuell ruhiger als System Cards.
- Sie werden keinem System zugeschlagen.
- Sie werden weder als Fehler noch als `Unassigned` markiert.
- Eine ganze Zeile folgt denselben provisioning-abhängigen Navigationsregeln wie das System-Disclosure: provisioniert führt zu Node Detail, Onboarding/Discovered zum Onboarding-Wizard.
- Ein separater Camera-Zugang folgt denselben Eligibility-Regeln wie im System-Disclosure und ist damit nur für provisionierte Camera Nodes verfügbar.
- Das Frontend erfindet keine Warnung darüber, ob die Zuordnung absichtlich oder Folge eines Systemdeletes ist.

**V — aus aktuellem Vertrag übernommen**

- Provisionierte garden-wide Nodes zählen vollständig in Garden Health und Garden Completeness.
- Diese Teilnahme wird ausschließlich vom Garden-Health-Backend geliefert, nicht im Garden-wide Tier aggregiert.

## 11. Empty States

### 11.1 Vollständige Empty-/Setup-Matrix

| Herkunft | Kanonische Bedingung | Headline | Supporting Copy | Aktion(en) |
|---|---|---|---|---|
| **N** | keine Systeme und keine zugeordneten Nodes (`garden.nodes=[]`) | `This garden is ready` | `Add a node to start monitoring it.` / `You can create systems now or organize your nodes later.` | primär `Add your first node`; sekundär `New system` |
| **N** | keine Systeme, keine provisionierten Nodes, mindestens ein garden-assigned Onboarding-Node | `Setup in progress` | Singular/Plural aus Abschnitt 11.2 | relevante garden-wide Onboarding-Zeilen bleiben sichtbar |
| **N** | keine Systeme, aber provisionierte garden-wide Nodes | `No systems yet` | `Systems group nodes that work together in one growing setup.` | `New system`; Garden-wide Tier bleibt sichtbar |
| **N** | System ohne provisionierte und ohne zugeordneten Onboarding-Node | `No nodes yet` | `This system is ready for its first node.` | `Add node` |
| **N** | System nur mit genau einem Onboarding-Node | `Setup in progress` | `This node is still being provisioned.` | Disclosure zum Node; kein Monitoring-Verdict |
| **N** | System mit mehreren ausschließlich Onboarding-Nodes | `Setup in progress` | `{n} nodes are still being provisioned.` | Disclosure; Singular-/Pluralregel unten |
| **N** | provisioniert, Applied Config gültig, erwartete Measurements noch nie berichtet, Unknown Coverage `0` | `Waiting for readings` | Waiting-Singular/Plural aus Abschnitt 11.2 | Source Node, wenn referenziert |
| **V** | frühere Daten jetzt stale/failed/unknown/offline | kein Waiting-State | kanonischer spezifischer Completeness-Grund | Source Node nur aus Reason |
| **N** | gemischte aktive, leere und wartende Systeme | kein globaler Ersatz-Empty-State | jede Card zeigt ihren eigenen Zustand | alle Cards bleiben gleichzeitig sichtbar |

### 11.2 Singular-/Pluralregeln

| Herkunft | Kontext | Singular | Plural |
|---|---|---|---|
| **N** | Garden Setup | `Your node is still being provisioned.` | `{n} nodes are still being provisioned.` |
| **N** | System Setup | `This node is still being provisioned.` | `{n} nodes are still being provisioned.` |
| **N** | Waiting in Garden oder System | `Your node is set up — waiting for its first reading.` | `{n} nodes are set up — waiting for their first readings.` |
| **N** | Systemdelete | `1 node becomes garden-wide.` | `{n} nodes become garden-wide.` |
| **N** | direkte Rules | `1 direct system rule will be deleted.` | `{n} direct system rules will be deleted.` |
| **N** | Organisationscounts | `1 system` / `1 node` / `1 garden-wide node` | `{n} systems` / `{n} nodes` / `{n} garden-wide nodes` |

**T — technisch abgeleitet**

- Ein Empty State wird nur aus expliziter Topology, Provisioning und kanonischer Completeness erkannt.
- Ein fehlgeschlagener oder noch ladender Request ist niemals ein Empty State.
- Ein System ohne provisionierte Nodes ist niemals `No contact`.
- Waiting for readings ist nur bei `measurement_never_reported`, gültiger erwarteter Inventory-Basis und `unknown_node_coverage_count=0` zulässig.
- Für die Waiting-Grammatik wird ausschließlich die Zahl der `garden.nodes` mit `provisioning_state=provisioned` im relevanten Garden beziehungsweise System verwendet. Diese Zahl klassifiziert den Zustand nicht; die Waiting-Klassifikation stammt ausschließlich aus den kanonischen Completeness-Fakten und `unknown_node_coverage_count=0`.

## 12. Add-Node-Onboarding-Kontext

**N — neu entschieden**

Garden-Level-Aktion:

```text
/onboarding?garden_id={gardenId}
```

System-Level-Aktion:

```text
/onboarding?garden_id={gardenId}&system_id={systemId}
```

**N — neu entschieden**

- Die Query bleibt auf dem Weg Page → Wizard → Back erhalten.
- Garden-ID wird einmalig gegen die aktuelle Garden-Liste validiert.
- System-ID wird nur übernommen, wenn sie zum validierten Garden gehört.
- Nutzer dürfen jede Vorbelegung ändern.
- Ungültige, fremde oder gelöschte IDs werden ignoriert und erzeugen keinen kaputten Wizard.
- Ein späterer Query-Refetch überschreibt keine bewusste Nutzerauswahl.
- Der bestehende Backend-PATCH bleibt die letzte Integritätsgrenze bei einem Delete-Race.
- Normale Onboarding-Aufrufe ohne Query funktionieren unverändert.
- Es gibt keinen eigenen Garden-Detail-Provisionierungsflow.

## 13. Garden Actions

### 13.1 Menü und Platzierung

**H — historisch bestätigt**

Das Garden-Header-Menü `⋯` enthält:

1. `Rename`;
2. `Edit description`;
3. `New system`;
4. `Alert rules…`;
5. `Delete garden`.

Garden Actions erscheinen nicht auf der Overview Garden Card.

### 13.2 Rename und Description

| Herkunft | Regel |
|---|---|
| **H** | Rename und Description verwenden die bestehende Garden-PATCH-API. |
| **N** | Description ist Freitext; leere oder nur aus Whitespace bestehende Eingabe wird als `null` gespeichert. |
| **N** | Validierungs- oder Konfliktfehler erscheinen am geöffneten Editor und schließen ihn nicht. |
| **V** | Nach Erfolg werden Topology und alle namensabhängigen Queries reconciliert. |

### 13.3 Garden Delete

**N — neu entschieden**

- Garden Delete ist bei zugeordneten Nodes blockiert; ein normaler Confirm darf in diesem Zustand nicht vorgeben, der Delete könne gelingen.
- Bei mindestens einem anderen Garden bietet der Flow an, alle zugeordneten Nodes in einen ausgewählten Garden zu verschieben.
- Move-all umfasst jeden Node mit `garden_id` des Source Gardens, unabhängig vom Provisioning State.
- Für jeden erfolgreich verschobenen Node wird `garden_id` auf den gewählten Target Garden und `system_id` auf `null` gesetzt.
- Systemzuordnungen werden weder nach Namen gematcht noch im Target Garden neu erzeugt.
- Measurements und History bleiben unverändert; erfolgreich verschobene Nodes sind im Target Garden garden-wide.
- Erst wenn im Source Garden null Nodes verbleiben, darf Garden Delete ausgeführt werden.
- Ohne anderen Garden fordert der Flow ehrlich dazu auf, zuerst einen Garden anzulegen oder die Nodes aus dem Hub zu entfernen.
- Ein leerer Garden darf zusammen mit seinen Systemen gelöscht werden.
- Ein Teilfehler beim Verschieben lässt den Source Garden bestehen, zeigt sowohl die erfolgreich verschobene als auch die verbleibende Zahl und darf keinen Delete vortäuschen.
- Dieser Vertrag führt keinen neuen Bulkendpoint ein.

## 14. System Actions

**H — historisch bestätigt**

Das System-Card-Menü `⋯` steht neben der Verdict-Pill und enthält ausschließlich:

1. `Rename`;
2. `Alert rules…`;
3. `Delete system`.

**N — neu entschieden**

- System hat keine Description-, Move- oder Find-Aktion.
- Rename bleibt inline beziehungsweise cardnah.
- Ein `409` oder anderer Rename-Fehler erscheint sichtbar an genau der bearbeiteten Card.
- Power-Actions bleiben verfügbar, bilden aber keine permanente Action-Zeile.

## 15. System Delete

### 15.1 Atomare Semantik

**N — neu entschieden**

Innerhalb einer einzigen SQLite-Transaktion gilt diese Reihenfolge:

1. OPEN Episodes direkter Rules mit
   `scope_type='system' AND scope_id=:system_id` als `rule_deleted` schließen;
2. diese direkten Rules löschen;
3. System löschen;
4. Nodes durch vorhandenes `ON DELETE SET NULL` garden-wide werden lassen.

**N — neu entschieden**

- Measurements bleiben unverändert.
- Alert Episodes und ihre Historie bleiben erhalten.
- OPEN Episodes direkter gelöschter System-Rules werden vor oder atomar mit
  der Rule-Löschung geschlossen; der Closure-Grund ist `rule_deleted` und
  behauptet keine physische Normalisierung.
- `alert_events.alert_rule_id` darf für die erhaltene Historie nach der
  Rule-Löschung null werden.
- Systemdelete darf kein OPEN orphan beziehungsweise stranded Episode
  hinterlassen. Es emittiert nur die wahrheitsgemäße administrative
  Lifecycle-Transition gemäß
  [Alert Lifecycle Contract](ALERT_LIFECYCLE_CONTRACT.md).
- Erfolg bleibt `204 No Content`; Wiederholung und falsche Garden/System-Paarung liefern `404`.
- Ein Teilfehler rollt Rules, System und Node-Zuordnungen gemeinsam zurück.

### 15.2 Preflight-Dialog

| Herkunft | Kanonische Quelle | Sichtbare Konsequenz |
|---|---|---|
| **T** | gefilterte Node-Liste | Anzahl betroffener Nodes |
| **N** | geschlossene Delete-Semantik | Nodes werden garden-wide |
| **T** | `GET /api/alerts/rules?scope_type=system&scope_id={id}` | Anzahl direkt gelöschter System-Rules, aktiv und deaktiviert |
| **N** | Delete-Vertrag | Measurements und Alert History bleiben |

**T — technisch abgeleitet:** Der Preflight zählt keine geerbten globalen, Garden- oder Node-Rules. Seine Zahl ist ein Read-Snapshot; die Delete-Transaktion löscht den beim Commit tatsächlich vorhandenen direkten Rule-Bestand.

## 16. Globaler Rule Editor

**N — neu entschieden**

- Settings, Garden, System und Node verwenden genau einen gemeinsamen Rule Editor.
- Garden- und System-Aufrufe setzen nur den Startkontext.
- Der sichtbare Startfilter lautet `Reaching {scope name}`.
- Der Filter ist entfernbar; danach erscheint dieselbe globale Rule-Ressource, kein zweiter Editor.
- Ein neues Rule-Formular wird mit dem Aufruf-Scope vorausgefüllt.
- Eine neue, noch nicht gespeicherte Rule darf ihren Scope vor der Erstellung ändern.
- Der Scope einer bestehenden persistierten Rule ist im Alpha-Vertrag unveränderlich.
- Das Verschieben einer Rule in einen anderen Scope erfordert zuerst das Erstellen der Ersatz-Rule und danach das Löschen der alten Rule.
- Alle anderen vom bestehenden Rule-PATCH-Vertrag unterstützten editierbaren Felder bleiben bearbeitbar.
- Zulässige Scopes sind ausschließlich `global`, `garden`, `system`, `node`.
- Measurement ist kein Scope; `measurement_id` bleibt ein Feld der Rule.
- Rules, Alert Events, Health und Impact Preview bleiben getrennte Ressourcen und Queryfamilien.
- Geerbte beziehungsweise erreichende Rules dürfen nicht verschwinden, nur weil ihr direkter Scope unterhalb des Aufrufkontexts liegt.

## 17. Rule Impact Preview

### 17.1 Endpoint und Shape

**N — neu entschieden**

```http
POST /api/alerts/rules/impact-preview
Content-Type: application/json

{
  "scope_type": "system",
  "scope_id": "s_123",
  "measurement_id": "ec_1"
}
```

```json
{
  "total_provisioned_nodes": 3,
  "matched_node_count": 2,
  "unknown_config_node_count": 1
}
```

### 17.2 Semantik und Validierung

| Herkunft | Normative Regel |
|---|---|
| **N** | Match ist ein provisionierter Node im Scope, dessen tatsächlich Applied Config die exakte `measurement_id` erwartet. |
| **N** | Desired Config und Latest Readings nehmen nicht an der Berechnung teil. |
| **N** | Der Endpoint greift nicht auf Influx zu. |
| **N** | Ein nie berichtetes, Applied-erwartetes Measurement zählt als Match. |
| **N** | Missing/Invalid Applied Config erhöht `unknown_config_node_count`. |
| **N** | Eine gültige Applied Config ohne die ID ist ein bekannter Nichttreffer. |
| **N** | Discovered und Onboarding Nodes zählen nicht. |
| **N** | `global` verlangt `scope_id=null`; andere Scopes verlangen eine existierende ID. |
| **N** | Ungültiger Scope, ungültiges Measurement oder ungültige/nicht vorhandene Scope-ID liefert `422`. |
| **N** | Ein gültiger leerer Scope liefert `200` mit drei Null-Counts. |

**T — technisch abgeleitet**

Die Implementierung extrahiert den Applied-Config-Teil des bestehenden Inventory Builders als gemeinsamen Helper und verwendet dieselbe kanonische Device→Measurement-Ableitung. Der Client rekonstruiert kein Expected Inventory.

## 18. Realtime-Vertrag

### 18.1 Garden-Kanal

**N — neu entschieden**

Der globale Low-Volume-Kanal heißt:

```text
gardens
```

Er trägt:

```text
garden_created
garden_updated
garden_removed
system_created
system_updated
system_removed
```

| Herkunft | Event | Minimaler Payload |
|---|---|---|
| **N** | `garden_created` | `garden_id` |
| **N** | `garden_updated` | `garden_id`, `updated_fields` |
| **N** | `garden_removed` | `garden_id` |
| **N** | `system_created` | `garden_id`, `system_id` |
| **N** | `system_updated` | `garden_id`, `system_id`, `updated_fields` |
| **N** | `system_removed` | `garden_id`, `system_id` |

**N — neu entschieden:** `updated_fields` enthält ausschließlich geänderte öffentliche Feldnamen. Garden-/Systemevents enthalten keine Verdicts, Completeness oder voraggregierte Counts.

### 18.2 Rule-Events

**N — neu entschieden**

Der bestehende Kanal `alerts` erhält:

```text
alert_rule_created
alert_rule_updated
alert_rule_removed
```

**N — neu entschieden:** Jeder Payload enthält `alert_rule_id`, `scope_type` und `scope_id`; bei globalen Rules ist `scope_id=null`.

### 18.3 Systemdelete und Node-Patch

**N — neu entschieden**

- Systemdelete emittiert erst nach Commit je gelöschter direkter Rule ein `alert_rule_removed`.
- Systemdelete emittiert nach Commit je dadurch geschlossener OPEN Episode die
  kanonische Alert-Closure-Transition mit Grund `rule_deleted`.
- Er emittiert je garden-wide gewordenem Node ein `node_updated`.
- Er emittiert danach beziehungsweise unabhängig davon `system_removed`.
- Frontendkorrektheit darf von keiner Eventreihenfolge abhängen.
- `PATCH /api/nodes/{node_id}` emittiert das bereits dokumentierte `node_updated` nach Commit tatsächlich.
- Lokale Mutationen invalidieren sofort; WebSocket reconciliert andere Tabs und externe Schreiber.
- WebSocket-Payloads transportieren Fakten und IDs, berechnen aber keine fachlichen Zustände.

## 19. Query-Reconciliation

### 19.1 Queryfamilien

| Kürzel | Familie |
|---|---|
| T | Garden Topology/Detail |
| H | Garden Health |
| N | Node Lists |
| R | Rule Lists |
| P | Rule Impact Preview |
| C | Camera Snapshots |

### 19.2 Verbindliche Invalidierungsmatrix

| Herkunft | Event/Änderung | T | H | N | R | P | C |
|---|---|---:|---:|---:|---:|---:|---:|
| **T** | Garden created/removed | ja | ja | bei Remove ja | ja für Scope-Namen/Existenz | ja für Scope-Existenz | nein |
| **T** | Garden name updated | ja | ja | ja | ja | nein | nein |
| **T** | Garden description updated | ja | nein | nein | nein | nein | nein |
| **T** | System created | ja | ja | nein | Scope-Auswahl neu | Scope-Auswahl neu | nein |
| **T** | System name updated | ja | ja | ja | ja | nein | nein |
| **T** | System removed | ja | ja | ja | ja | ja | nein |
| **T** | Node assignment/move | ja für alte/neue Gardens | ja | ja | Reaching-Filter | ja | nein |
| **T** | Node provisioned | ja | ja | ja | Reaching-Filter | ja | bedingter Query-Mount |
| **T** | Node connectivity changed | ja | ja | ja | nein | nein | nein |
| **T** | Sensor reading/error | nein | ja | ja für Runtime/Freshness | nein | nein | nein |
| **T** | Alert triggered/resolved | nein | ja | nein | nein | nein | nein |
| **T** | Rule created/updated/removed | nein | ja, falls Lifecycle-Reconciliation eine OPEN Episode schließt | nein | ja | neuer Input-Key beziehungsweise Scope | nein |
| **T** | Applied Config bestätigt/geändert | nein | ja | ja | nein | ja | nein |
| **T** | Snapshot available | nein | nein | nein | nein | nein | betroffener Node |

**V — aus aktuellem Vertrag übernommen**

- Garden Health behält den 30-Sekunden-Refetch für zeitbasierte Staleness.
- Garden Detail abonniert `camera:{node_id}` nur für aktuell eindeutige provisionierte Kamerakandidaten.
- WebSocket-Reconnect invalidiert als Sicherheitsnetz alle aktiven Queries.
- Invalidierung löst Reads aus; sie erzeugt keine Health-, Completeness- oder Impact-Berechnung im Client.

## 20. Daten- und Fehlergrenzen

### 20.1 Erlaubte Autoritäten

| Herkunft | Oberflächenfakt | Ausschließliche Quelle |
|---|---|---|
| **V** | Garden-Identität, Description, Systemmenge/-reihenfolge, Header-Counts | `GET /api/gardens/{garden_id}` |
| **V** | Garden-/System-Health, Completeness, Reasons, Alert-Counts, Freshness | `GET /api/garden-health` |
| **T** | Node Disclosure, Provisioning, direkte Connectivity/Freshness, Camera Eligibility | `GET /api/nodes?garden_id=...` |
| **N** | optionales Camera-Bild | Snapshot-List- und Image-API |
| **N** | Rules und direkter System-Rule-Delete-Count | Rules API |
| **N** | Applied-Reichweite | Rule Impact Preview |

### 20.2 Verbotene Ersatzquellen

| Herkunft | Verbot |
|---|---|
| **V** | Alert Events dürfen Garden-/System-Health weder bestimmen noch nachzählen. |
| **V** | Node Connectivity darf nicht zu Health gefaltet werden. |
| **V** | Latest Readings dürfen weder Expected Inventory noch Impact bestimmen. |
| **V** | Desired Config darf Applied Config nicht ersetzen. |
| **V** | Config Sync, Firmware, Boardprofile und Legacy-`status` dürfen aktuelle Achsen nicht überschreiben. |
| **V** | `generated_at` darf keine sichtbare Freshness vortäuschen. |
| **T** | Fehlende Systeme oder Health-Objekte dürfen nicht über Namen, Index oder lokale Worst-of-Logik rekonstruiert werden. |

### 20.3 Loading-/Error-/Empty-Matrix

| Herkunft | Grenze | Loading | Error | Empty |
|---|---|---|---|---|
| **N** | Garden Topology | Seitenstruktur-Skeleton ohne Statusclaim | blockierender Seitenfehler mit Retry; `404` als nicht vorhanden | nur erfolgreiche leere Response darf Empty auslösen |
| **N** | Garden Health | Achsen-Platzhalter ohne grün/ruhig | sichtbarer begrenzter Achsenfehler mit Retry; kein Legacy-Fallback | `status=null` ist kein Request-Empty |
| **N** | Node List | organisatorische Counts bleiben aus Garden Topology sichtbar; Node-Zeilen sind pending; Camera unterdrücken | Node-Zeilen/Camera als nicht verfügbar begrenzen; Topology-Counts und Header-Achsen bleiben | nur erfolgreiche `items=[]` begrenzt die darstellbaren Detailzeilen; organisatorische Leere kommt aus Garden Topology |
| **N** | Snapshot | Thumbnail bleibt abwesend; kein reservierter Platz | nur Thumbnail entfällt | erfolgreiche leere Stored-Liste = kein Thumbnail |
| **N** | Rules | Editor/Preflight zeigt Loading | auf Editor/Dialog begrenzt, Retry möglich | erfolgreiche leere Liste = 0 Rules |
| **N** | Impact Preview | Reach-Result als pending, Save nicht mit falschem `0` beweisen | auf Preview begrenzt und sichtbar; kein Latest-Fallback | gültiger Scope mit Null-Counts ist ein Ergebnis, kein Fehler |

### 20.4 Join- und Race-Regeln

**T — technisch abgeleitet**

- Garden-, System- und Node-Daten werden ausschließlich über `garden_id`, `system_id` und `node_id` verbunden.
- Garden Topology ist die Render-Autorität für Systemmenge und Reihenfolge.
- Ein Topology-System ohne Health-Gegenstück zeigt Achsen nicht verfügbar und triggert Reconciliation; es erhält keinen lokalen Status.
- Ein nur in Health vorhandenes System wird nicht gerendert und triggert Reconciliation.
- Teilreads bleiben unabhängig: Snapshot-, Rule- oder Node-Fehler dürfen nicht den kanonisch geladenen Healthzustand löschen.

## 21. Accessibility

| Herkunft | Normative Regel |
|---|---|
| **V** | Breadcrumb ist ein semantisches `nav` mit zugänglicher Bezeichnung. |
| **V** | Menüs, Toggles und Aktionen sind echte Buttons; Links werden nur für Navigation verwendet. |
| **V** | Dialoge besitzen Initial Focus, Focus Trap, Escape-Verhalten und Focus Return zum Auslöser. |
| **N** | Disclosures besitzen `aria-expanded` und `aria-controls`. |
| **V** | Status wird nie nur über Farbe vermittelt. |
| **N** | Verdict und sein Grund sind programmatisch über Beschriftung beziehungsweise `aria-describedby` verknüpft. |
| **V** | Touchziele erreichen im Touchkontext mindestens 44 px. |
| **V** | Alle interaktiven Elemente besitzen sichtbare tokenbasierte Focus Rings. |
| **V** | Verschachtelte interaktive Elemente sind verboten. |
| **V** | `prefers-reduced-motion` wird respektiert. |
| **V** | Light- und Dark-Mode-Kontrast werden mindestens gegen WCAG AA geprüft. |

## 22. Styling

| Herkunft | Normative Regel |
|---|---|
| **V** | Aktuelle Design Tokens haben Vorrang vor jedem historischen JSX-Wert. |
| **V** | Resting Cards verwenden keine Shadows; Borders strukturieren die Ebene. |
| **N** | Garden Detail führt keine globale CSS-Neugestaltung ein. |
| **V** | Dashboard-/Grid-Flächen erhalten kein historisches hard-coded Max-width. |
| **H** | Camera bleibt kleiner und visuell dem Verdict untergeordnet. |
| **V** | Completeness ist sichtbar, aber ruhiger als Health. |
| **H** | Garden-wide Tier ist niedriger, flacher und ruhiger als System Cards. |
| **N** | Garden-/System-Power-Actions liegen in Menüs und dominieren den Resting State nicht. |
| **V** | Dark Mode verwendet Token-Surfaces und Borders, keine hard-coded hellen/dunklen Farben. |
| **V** | Motion dient nur Kontinuität oder echter Liveness, nie dekorativer Dringlichkeit. |

## 23. Deferred

| Herkunft | Bewusst nicht Teil dieser Recovery |
|---|---|
| **D** | physische Wasserflussdarstellung |
| **D** | Reservoir-/Pumpen-/Flusskantenmodell |
| **D** | Primary-Camera-Auswahl |
| **D** | mehrere Camera Thumbnails pro System |
| **D** | öffentliche per-Measurement-Inventarliste |
| **D** | neue System-Detail-Route |
| **D** | echte rollenbasierte Node-Capability-Zusammenfassung |
| **D** | Unterscheidung bewusst garden-wide versus versehentlich unassigned |

**D — bewusst deferred:** Deferred Punkte dürfen nicht durch Frontend-Heuristiken, Fixtures, Namen oder neue lokale Felder vorweggenommen werden.

## 24. Implementierungsreihenfolge und Testmatrix

### 24.1 Pass A — Backend und Realtime

**N — neu entschieden**

Reihenfolge:

1. eindeutige No-contact-Reason-Node-Referenzen;
2. Systemdelete plus direkte Rules;
3. Applied-Config-Impact-Preview;
4. Garden-/System-/Rule-Events;
5. tatsächlicher `node_updated`-Emit;
6. Backendtests sowie API-/SQLite-Dokumentation.

| Herkunft | Testfall | Erwartung |
|---|---|---|
| **N** | Warning/Critical auf globaler, Garden-, Systemebene | Reason verweist auf Source Node; Status/Reason gleiches Finding |
| **N** | stale/failed/unknown/never reported | betroffener Node und passende nullable Felder |
| **N** | Garden No contact mit 1 versus mehreren Nodes | Node-Referenz nur im eindeutigen Fall |
| **N** | System No contact mit 1 Node, mehreren Nodes, mehreren Systemen | keine beliebige Source |
| **N** | Systemdelete ohne/mit 1/mit mehreren Rules | `204`, direkte Rules weg, andere Scopes erhalten |
| **N** | Systemdelete mit Nodes und Events | Nodes garden-wide; betroffene OPEN Episodes administrativ geschlossen; Events erhalten; Rule-FK null; Measurements unberührt |
| **N** | SQL-Teilfehler | vollständiger Rollback |
| **N** | Wiederholter/falsch gepaarter Delete | `404` |
| **N** | offenes Event einer direkten System-Rule nach Systemdelete | sofort geschlossen; Grund `rule_deleted`; Historie erhalten; kein OPEN orphan |
| **N** | Impact in allen vier Scopes | nur provisionierte Scope-Nodes |
| **N** | Applied vs. Desired und nie berichtet | Applied gewinnt; nie berichtet matcht |
| **N** | Missing/Invalid Applied | Unknown-Count, kein stiller Nichttreffer |
| **N** | Preview bei Influx-Ausfall | funktioniert ohne Influx |
| **N** | Garden/System/Rule CRUD | exakt vereinbarte Events erst nach Commit |
| **N** | Systemdelete Events | Closure-, Rule-, Node- und Systemevents vollständig; Reihenfolge irrelevant |
| **N** | Node PATCH | `node_updated` wird tatsächlich emittiert |

### 24.2 Pass B — Shared Integrationen

**N — neu entschieden**

Reihenfolge:

1. globaler Rule Editor;
2. Impact Preview;
3. Onboarding Query Context;
4. Reconciliation-Map;
5. gemeinsame Tests für Settings, Node Config und Garden Detail.

| Herkunft | Testfall | Erwartung |
|---|---|---|
| **N** | Editor aus Settings/Garden/System/Node | ein gemeinsamer Editor, korrekter Startfilter |
| **N** | Startfilter entfernen | globale Rule-Ressource sichtbar |
| **N** | neues, ungespeichertes Formular | Aufruf-Scope vorausgefüllt und vor Create änderbar |
| **N** | bestehende persistierte Rule | Scope unveränderlich; andere unterstützte Felder bleiben editierbar |
| **N** | Rule in anderen Scope verschieben | Ersatz-Rule erstellen, danach alte Rule löschen |
| **N** | Scope-Auswahl für neue Rule | nur global/garden/system/node; kein Measurement-Scope |
| **N** | Garden-/System-Reaching | untergeordnete erreichende Rules bleiben sichtbar |
| **N** | Preview pending/error/unknown | kein falsches `0`, kein Latest-Fallback |
| **N** | Onboarding Garden-only | gültige Vorbelegung und änderbar |
| **N** | Onboarding Garden+System | System nur bei Zugehörigkeit |
| **N** | ungültige/gelöschte/fremde IDs | ignoriert; Wizard benutzbar |
| **N** | Page→Wizard→Back | Query erhalten |
| **N** | Query-Refetch nach Nutzerauswahl | Auswahl nicht überschrieben |
| **N** | lokale Mutation plus zweiter Tab | sofort lokal, anschließend per WS reconciliert |
| **N** | Reconnect | alle aktiven Queries invalidiert |

### 24.3 Pass C — Garden Detail UI

**N — neu entschieden**

Reihenfolge:

1. kanonische Achsen und Header;
2. System Cards;
3. Camera Thumbnail;
4. Node Disclosure;
5. Garden-wide Tier;
6. Actions und Empty States;
7. lokale Contracttests und visuelle Abnahme.

| Herkunft | Testfall | Erwartung |
|---|---|---|
| **N** | ruhig+vollständig | `Everything looks steady`; keine Completeness-Zeile |
| **N** | Health-Problem | kanonischer Verdict/Reason/Count; Triage nur mit Node-ID |
| **N** | Health plus Completeness | Health zuerst, Completeness separat |
| **N** | Health green plus Gap | `The rest looks steady` plus Gap |
| **N** | No contact/Waiting/unavailable/empty | getrennte Copy, keine grüne Behauptung |
| **N** | Header- und Card-Counts mit Onboarding-Nodes | Counts bleiben aus `garden.nodes` untereinander reconcilable; Health-Teilnahme bleibt provisioniert-only |
| **N** | Garden ohne Systeme, provisioniert `0`, Onboarding `1`/`>1` | `Setup in progress`; Singular-/Plural-Copy; garden-wide Onboarding-Zeilen sichtbar; kein `This garden is ready` |
| **N** | Garden Waiting mit 1/>1 provisionierten Nodes | korrekte Waiting-Singular-/Plural-Copy; Klassifikation nur aus Completeness und Unknown Coverage `0` |
| **N** | System Waiting mit 1/>1 provisionierten Nodes | korrekte Waiting-Singular-/Plural-Copy; Klassifikation nur aus Completeness und Unknown Coverage `0` |
| **N** | stabile Systemreihenfolge | exakt Garden-Endpoint, keine Urgency-Sortierung |
| **N** | mixed systems | aktive, kritische, leere und wartende Cards gleichzeitig |
| **N** | 0/1/>1 Kameras und 0/1 Stored Snapshot | Thumbnail exakt gemäß Matrix; keine Zufallsauswahl |
| **N** | Offline-Kamera mit Stored Snapshot | altes Bild bleibt zulässig |
| **N** | provisionierte Node-Zeile in System/Garden-wide | Navigation nach `/nodes/{node_id}` |
| **N** | Onboarding-/Discovered-Zeile in System/Garden-wide | Navigation nach `/onboarding/{node_id}`; kein Camera-Zugang |
| **N** | Disclosure | inline, Topology-Count/ARIA/Focus korrekt, Node- und Camera-Navigation getrennt |
| **N** | garden-wide Nodes | unteres ruhiges Tier; kein `Unassigned`; Provisioning-Navigation korrekt |
| **N** | alle Empty States | exakte Copy und CTAs; Requestfehler nie als Empty |
| **N** | Garden-/System-Menus | vollständige exakte Actionsets; keine permanente Action-Zeile |
| **N** | Delete-Dialoge | Folgen, Counts, Fehler und Success ehrlich |
| **N** | Garden Move-all mit gemischten Provisioning States | jeder Source-Garden-Node wechselt zum Target Garden mit `system_id=null`; keine Zuordnung per Systemname; Measurements/History unverändert |
| **N** | Garden Move-all vollständig erfolgreich | alle verschobenen Nodes im Target garden-wide; Delete erst nach Source-Count `0` |
| **N** | Garden Move-all teilweise fehlgeschlagen | Source Garden bleibt; moved und remaining Counts korrekt; kein Delete |
| **N** | unabhängige Requestfehler | Fehler bleibt an seiner Grenze; keine Ersatzaggregation |
| **N** | schmal/breit/touch | 1→mehr Spalten, 44-px-Ziele, kein hard-coded Island |
| **N** | Tastatur/Screenreader | Breadcrumb, Menüs, Dialoge, Disclosure und Reasons bedien-/hörbar |
| **N** | Light/Dark/Reduced Motion | Tokenkontrast, keine resting shadows, reduzierte Animation |
| **N** | Quellcode-Guard | keine Health-/Completeness-Aggregation aus Events, Nodes, Latest, Config oder Legacy-Status |

### 24.4 Freeze-Gate

**N — neu entschieden**

Der Garden-Detail-Contract gilt mit dieser Datei als produktseitig eingefroren. Produktcode darf erst in Pass A beginnen. Ein Pass gilt erst als abgeschlossen, wenn seine Contracttests grün sind, seine neuen öffentlichen Shapes dokumentiert sind und kein späterer Pass die Verantwortungsgrenzen eines früheren Passes umgeht.
