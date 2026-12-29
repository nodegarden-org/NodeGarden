# NodeGarden — Overview Contract

> [P6.4 route and presentation changes](Frontend_Information_Architecture.md#p64--living-home-and-details) apply to this contract. Earlier layout and route descriptions remain here for context.

> Status: Alpha contract
> Scope: `/` — Overview
> Purpose: Preserve the approved Overview behavior while connecting it honestly to real Hub data.

> **Authority: this document is the master Overview product authority.**
>
> [`OVERVIEW_ENTRY_STATE_CONTRACT.md`](OVERVIEW_ENTRY_STATE_CONTRACT.md) is
> **subordinate** to it, and only for first-run / entry-state staircase
> behaviour: the empty, provisioning-waiting and first-reading transitions
> before the Overview is populated. Once the Overview is populated, this
> contract governs.
>
> Where the two appear to disagree about populated-Overview semantics, this
> document wins and the other is to be corrected.
>
> Probes under `../evidence/frontend/` (private record) are historical
> evidence, never authority.

## 1. Herkunft der Entscheidungen

Jede Entscheidung in diesem Vertrag gehört zu einer von drei Kategorien:

* **Historisch bestätigt** — ausdrücklich in der eingefrorenen JSX oder im damaligen Gespräch entschieden.
* **Technisch abgeleitet** — notwendig, damit die historisch beschlossene UX mit echten Hub-Daten ehrlich funktioniert.
* **Neu entschieden** — ein damals ausdrücklich offener Punkt, der jetzt geschlossen wurde.

Diese Kennzeichnung muss auch bei den Verträgen der weiteren Seiten beibehalten werden.

## 2. Aufgabe der Overview

**Historisch bestätigt**

Die Overview ist die Grower's-Glance-Seite.

Sie beantwortet innerhalb weniger Sekunden:

> Ist alles in Ordnung, oder muss ich heute etwas tun?

Die Overview besteht inhaltlich aus:

1. dem Steward für den Zustand des gesamten Grundstücks,
2. einer Garden Card pro Garten.

Der PageHeader und die AppShell sind strukturelle Rahmenelemente, aber keine zusätzliche Zusammenfassungsebene.

## 2.1 Handlungsbedarf ab P6.2

Die [Owner-Entscheidung O01](LIVING_ASSESSMENT.md) ersetzt für den
Handlungsbedarf die alten Urteils-, Prioritäts- und Textregeln in §§3–11.
Der Steward und jede Garden Card zeigen das jeweilige `living` aus
`/api/garden-health`.
Die technischen Achsen behalten ihre Bedeutung für Details und den
Einstieg. Ihre früheren Anzeigenbeispiele dokumentieren den Altstand.
Ein gültiger offener Alarm bleibt bei Datenverlust sichtbar. Ein
fehlgeschlagener Refresh oder eine unbestätigte Hub-Verbindung erlaubt
nur ausdrücklich zuletzt bekannte Fakten. Die bestehende Reihenfolge,
die Einstiegswege und die getrennten technischen Fakten bleiben erhalten.

## 3. Zwei getrennte Achsen

**Historisch bestätigt**

Die Overview beurteilt zwei verschiedene Fragen getrennt.

### Achse 1 — Health

Health beschreibt den Zustand der **tatsächlich berichtenden und beurteilbaren Messwerte**.

Bestehende Health-Stufen:

```text
green
yellow
red
```

Bedeutung:

* `green`: Die beurteilbaren berichtenden Messwerte zeigen keine bekannte Abweichung.
* `yellow`: Mindestens eine bekannte Messwertabweichung benötigt Aufmerksamkeit.
* `red`: Mindestens eine bekannte kritische Messwertabweichung benötigt unmittelbare Aufmerksamkeit.

Health darf nicht aus Connectivity, Config Sync oder Firmwarestatus erzeugt werden.

### Health-Teilnahme eines Alerts

**Neu entschieden**

Ein offener Alert beeinflusst den aktuellen Overview-Health-Rollup nur, wenn beide Bedingungen erfüllt sind:

1. Das zugehörige Measurement wird laut Applied Config aktuell erwartet.
2. Sein aktueller Measurement State ist `ok`.

`ok` bedeutet in diesem Zusammenhang ausschließlich: Es liegt ein frischer erfolgreicher Messwert vor. `ok` sagt nicht aus, dass der Wert innerhalb eines fachlichen Zielbereichs liegt. Ein frischer pH-Wert außerhalb des Zielbereichs hat deshalb gleichzeitig:

```text
Measurement State: ok
Health: yellow oder red
has_assessable_measurements: true
```

Wechselt ein Measurement zu `stale`, `failed` oder `unknown`, bleibt sein Alert Event im Alert Lifecycle offen, beeinflusst den aktuellen Overview-Health-Rollup aber nicht mehr. Die fehlende Beurteilbarkeit erscheint stattdessen auf der Completeness-Achse.

Ein Alert auf einem Measurement, das nicht mehr Teil der Applied Config ist, beeinflusst den aktuellen Overview-Health-Rollup ebenfalls nicht.

Die Health-Ableitung lautet damit:

```text
kein erwartetes Measurement mit State ok
→ Health nicht beurteilbar

mindestens ein erwartetes Measurement mit State ok
und kein rollup-relevanter Alert
→ green

mindestens ein rollup-relevanter Alert
→ yellow oder red gemäß vorhandener Alert-Severity-Regel
```

Alert-Auflösung und Lifecycle-Reconciliation gehören in den kanonischen
[Alert Lifecycle Contract](ALERT_LIFECYCLE_CONTRACT.md). Dieser
Overview-Vertrag führt keinen zusätzlichen Alert-Zustand ein und verändert
die dort eingefrorene Lifecycle-Semantik nicht.

### Achse 2 — Completeness

Completeness beschreibt:

> Berichten alle erwarteten Teile des Gartens ausreichend, damit NodeGarden den Gesamtzustand beurteilen kann?

Completeness berücksichtigt:

* `online`
* `stale`
* `offline`
* `unknown`
* erwartete Messungen, die noch nie berichtet haben
* erwartete Messungen mit `stale`, `failed` oder `unknown`

Completeness ist nicht dasselbe wie Health.

Ein Garten kann gleichzeitig haben:

```text
Health: green
Completeness: unvollständig
```

Das bedeutet:

> Alles, was NodeGarden aktuell beurteilen kann, sieht ruhig aus. Ein Teil des Gartens meldet jedoch nicht zuverlässig.

### Keine neuen Backend-Enums vorab

**Neu entschieden**

Dieser Vertrag führt noch keine neuen öffentlichen Backendstatus wie `partial`, `unavailable` oder `quiet` ein.

Die konkreten API-Feldnamen und Antwortformen werden erst nach einer rein lesenden Prüfung des vorhandenen Backendvertrags bestimmt.

Das Zwei-Achsen-Prinzip ist verbindlich. Die technische Form seiner Übertragung ist noch zu entwerfen.

## 4. Zustandsdarstellung

### 4.1 Vollständig ruhig

Voraussetzungen:

* Health ist `green`.
* Alle erwarteten Systeme und Messungen berichten ausreichend.
* Keine relevante Messung ist `stale`, `failed` oder `unknown`.
* Keine relevante Coverage-Lücke besteht.

Garden Card:

```text
Pill: Everything looks steady
Keine Problemzeile
Freshness: Updated X ago
```

Steward:

```text
Headline: Your plants are doing great
Pill: Everything looks steady
Supporting copy: Nothing needs you right now.
```

Die warme Formulierung ist zulässig, weil NodeGarden in diesem Zustand alle erwarteten überwachten Teile beurteilen kann.

### 4.2 Health grün, ein System meldet nicht

**Historisch bestätigt, Copy präzisiert**

Health bleibt für die berichtenden Teile grün.

Die Garden Card darf jedoch nicht behaupten, dass **alles** ruhig sei.

Garden Card:

```text
Pill: The rest looks steady
Completeness line: Climate system isn't checking in.
Freshness: Updated X ago
```

Die Completeness-Zeile ist:

* grau,
* mit einem passenden Connectivity-Icon,
* sichtbar, aber ruhiger als ein Health-Alarm.

Der Steward bleibt ruhig und ehrlich:

```text
Headline: Your gardens are calm
Supporting copy:
Climate in Greenhouse isn't checking in — the rest looks fine.
```

Partielle Stille kapert nicht die ruhige Hauptaussage, darf aber niemals verschwiegen werden.

### 4.3 Health grün, mehrere Systeme melden nicht

**Historisch bestätigt, Pluralform neu präzisiert**

Garden Card:

```text
Pill: The rest looks steady
Completeness line:
Climate system and 2 more systems aren't checking in.
```

Regel:

* Das erste betroffene System wird namentlich genannt.
* Weitere betroffene Systeme werden als Anzahl ergänzt.
* Keine lange Namensliste auf der Overview.

Generisches Muster:

```text
{First system} system and {remaining count} more systems aren't checking in.
```

Bei genau zwei Systemen:

```text
Climate system and 1 more system aren't checking in.
```

Steward über mehrere Systeme:

```text
{First system} in {Garden} and {remaining count} more systems
aren't checking in — the rest looks fine.
```

Details darüber, welche weiteren Systeme betroffen sind, gehören auf Garden Detail.

### 4.4 Ganzer Garten ohne Kontakt

**Historisch bestätigt**

Wenn kein relevanter provisionierter Node eines gesamten Gartens mehr Kontakt hat, wird keine grüne Health-Pille gezeigt. Dieser Zustand beschreibt tatsächlichen Kontaktverlust; er ist nicht allein daraus abzuleiten, dass kein Measurement den State `ok` besitzt.

Garden Card:

```text
Pill: No contact
Reason:
Hasn't reported in X — can't confirm it's okay.
Freshness:
Last seen X ago
```

Visuelle Darstellung:

* grau,
* eigener Offline-/No-contact-Zustand,
* leicht verstärkte graue Kante beziehungsweise Wash,
* keine gelbe oder rote Problemkarte.

Steward:

```text
Headline:
Greenhouse has gone quiet

Supporting copy:
No contact for X. Can't confirm it's okay.
```

Bei mehreren vollständig stillen Gärten:

```text
Headline:
2 gardens have gone quiet
```

Ein Kontaktverlust ist kein bewiesener Pflanzenalarm. Deshalb ist er grau und nicht automatisch rot.

### 4.5 Nodes erreichbar, Readings nicht beurteilbar

**Neu entschieden**

Sind relevante Nodes erreichbar, aber kein erwartetes Measurement besitzt aktuell den State `ok`, ist Health nicht beurteilbar. Dieser Zustand darf nicht als `No contact` formuliert werden.

Garden Card:

```text
Pill: Readings unavailable
```

Die sichtbare Begründung folgt dem kanonischen Completeness-Grund, beispielsweise einem failed, nie gemeldeten, stale oder unknown Measurement.

Die Unterscheidung ist verbindlich:

```text
kein relevanter Node-Kontakt
→ No contact

Nodes erreichbar, aber kein erwartetes Measurement mit State ok
→ Readings unavailable
```

Ein technisches `health.status: null` bestimmt diese Copy nicht allein. Connectivity und `has_assessable_measurements` müssen aus derselben kanonischen Backend-Ableitung mitgeliefert werden.

### 4.6 Warning und Danger

**Historisch bestätigt**

Bekannte Health-Probleme haben Vorrang vor Completeness-Lücken.

Reihenfolge der Steward-Priorität:

```text
bekannter Health-Alarm
→ ganzer Garten ohne Kontakt
→ teilweise fehlende Systeme
→ vollständig ruhig
```

Warning:

```text
Headline: Something needs a look
Pill: N warnings to review
```

Danger:

```text
Headline: We need your attention
Pill: N critical alerts are open
```

Singularformen werden grammatikalisch angepasst.

Danger erhält mehr visuelles Gewicht als Warning.

Wenn gleichzeitig ein Health-Alarm und eine Completeness-Lücke bestehen:

* Der Health-Alarm führt die Steward-Aussage.
* Die Completeness-Lücke bleibt auf der betroffenen Garden Card sichtbar.
* Sie darf nicht verschwinden oder in den Health-Grund eingerechnet werden.

## 5. `Healthy` als technische Bezeichnung

**Neu entschieden**

Der technische Produktzustand heißt nicht pauschal `Healthy`.

NodeGarden kann überwachte Bedingungen beurteilen, aber nicht die vollständige biologische Gesundheit einer Pflanze garantieren.

Deshalb:

* interne Zustände bleiben `green`, `yellow`, `red` beziehungsweise später ein neutraler `ok`-Begriff,
* die UI verwendet warme, aber begrenzte Formulierungen,
* `Everything looks steady` ist nur bei vollständiger Beurteilbarkeit zulässig,
* bei partieller Completeness lautet die scoped Formulierung `The rest looks steady`.

Die historische Pill `Healthy` wird nicht als kanonische Alpha-Copy übernommen.

## 6. Erwartete Messungen und fehlende Daten

**Technisch abgeleitet**

Connectivity eines Nodes reicht nicht aus, um Completeness vollständig zu bestimmen.

Beispiel:

```text
Applied config:
- pH
- EC

Aktuelle Daten:
- pH vorhanden
- EC hat noch nie berichtet

Node connectivity:
- online
```

Der Node ist online, aber der Garten ist nicht vollständig beurteilbar.

Deshalb muss der Hub vergleichen:

```text
erwartete Messungen aus der applied config
gegen
vorhandene aktuelle Messzustände
```

Verbindliche Regeln:

* Applied Config bestimmt, welche Messungen erwartet werden.
* Alert-Regeln bestimmen niemals, welche Messungen existieren.
* Eine erwartete Messung ohne jemals empfangenen Wert ist nicht `green`.
* `stale`, `failed` und `unknown` beeinflussen Completeness.
* Eine leere Menge vorhandener Messwerte darf nicht automatisch zu `green` gefaltet werden.
* Multi-Output-Geräte müssen über ihre kanonisch erwarteten Measurement Outputs aufgelöst werden.
* Die Overview rekonstruiert diese Logik nicht selbst aus verschiedenen APIs.
* Der Hub beziehungsweise ein einziger kanonischer Backend-Adapter liefert die ehrliche Garden-Beurteilung.

### Assessability

**Neu entschieden**

`has_assessable_measurements = true`, sobald mindestens ein laut Applied Config erwartetes Measurement einen frischen erfolgreichen Messwert und damit Measurement State `ok` besitzt.

Die Health-Farbe dieses Measurements ändert seine Assessability nicht. Ein frischer erfolgreicher Wert kann einen Threshold verletzen und damit Health `yellow` oder `red` erzeugen, während `has_assessable_measurements` weiterhin `true` bleibt.

Nur wenn kein erwartetes Measurement aktuell den State `ok` besitzt, gilt:

```text
has_assessable_measurements = false
health.status = null
```

`health.status: null` allein unterscheidet nicht zwischen `No contact` und `Readings unavailable`; dafür müssen Connectivity und der kanonische Completeness-Grund gemeinsam ausgewertet werden.

Diese Measurement-Inventarliste soll später auch die Reading-Zeilen auf Node Detail speisen.

## 7. Connectivity-Zustände bleiben getrennt

**Technisch abgeleitet**

Die folgenden Zustände dürfen im Frontend nicht zu einem gemeinsamen Zustand `offline` zusammengelegt werden:

```text
stale
offline
unknown
```

Bedeutung:

* `stale`: Ein erwarteter Check-in ist verspätet.
* `offline`: Die vertragliche Offline-Schwelle wurde überschritten.
* `unknown`: Der Hub kann den Zustand mangels ausreichender Vertragsgrundlage nicht sicher berechnen.

Die Overview darf diese Zustände visuell zusammenhängend grau behandeln, muss sie aber semantisch und in Detailtexten unterscheiden.

### Priorität der Completeness-Gründe

**Neu entschieden**

Der kanonische sichtbare Completeness-Grund wird in folgender Reihenfolge gewählt:

1. ganzer Garten ohne Kontakt,
2. vollständiges System meldet nicht,
3. offline Node mit verlorener Coverage,
4. Measurement `failed`,
5. erwartetes Measurement hat noch nie berichtet,
6. Measurement oder Node `stale`,
7. `unknown`.

Bei mehreren vollständig stillen Systemen wird das erste System namentlich genannt; weitere werden als Anzahl zusammengefasst:

```text
Climate system and 2 more systems aren't checking in.
```

Innerhalb derselben fachlichen Priorität gilt der deterministische Tie-Break:

1. Garden `display_order`,
2. Garden `created_at`,
3. stabile Systemreihenfolge beziehungsweise Systemname,
4. Node-ID,
5. Measurement-ID.

## 8. Daten- und Verantwortungsgrenzen

### Backend beziehungsweise kanonischer Adapter

Verantwortlich für:

* Health der berichtenden Messungen,
* erwartete Measurement-Inventarliste,
* Measurement Coverage,
* Connectivity-Zusammenfassung,
* kanonischen schlimmsten Zustand,
* kanonischen sichtbaren Grund,
* Aggregation auf System- und Garden-Ebene.

### React-Overview

Verantwortlich für:

* Darstellung des gelieferten Vertrags,
* grammatikalische Singular-/Pluralformen,
* Page-Komposition,
* Routing zu Garden Detail,
* Loading-, Error- und Reconciliation-Zustände.

Die React-Overview darf nicht:

* Health erneut aus Alerts, Config Sync und Connectivity mischen,
* eigene Liveness-Schwellen berechnen,
* erwartete Measurements aus Driverwissen rekonstruieren,
* einen zweiten konkurrierenden Rollup erzeugen,
* Status und sichtbaren Grund aus unterschiedlichen Priorisierungen zusammensetzen.

Status und Grund müssen aus derselben kanonischen Ableitung stammen.

## 9. Garden-Card-Reihenfolge

**Neu entschieden; historisch offen**

Garden Cards behalten eine stabile räumliche Reihenfolge:

1. `gardens.display_order`
2. stabiler Fallback über `created_at`

Keine Sortierung nach:

* Health,
* Connectivity,
* Alertanzahl,
* Nodeanzahl,
* Freshness,
* Dringlichkeit.

Der Steward trägt die globale Dringlichkeit. Die Garden Card trägt die lokale Gewichtung.

Cards dürfen bei einem Statuswechsel nicht ihre Position wechseln.

## 10. Inhaltsinvarianten

Auf der Overview gibt es:

* keine Node-Zähler,
* kein `N/M online`,
* keine permanente globale Alert-Zusammenfassung,
* keine Config-Sync-Warnungen,
* keine Firmwarewarnungen,
* keine direkten Node-Links,
* keine Sensorwerte,
* keine Sparklines,
* keine technische ChipRow als Ersatz für entfernte Inhalte,
* keine Wiederholung derselben Aussage in Header, Steward und Card.

Die Garden Card ist die Tür zu Garden Detail.

Technische Diagnose und direkte Node-Triage beginnen eine Ebene tiefer.

## 11. Empty States

**Historisch bestätigt**

Die eingefrorene Empty-State-Treppe bleibt Teil des Overview-Vertrags.

Die Overview unterscheidet mindestens:

* frisch installiert, noch kein Garten beziehungsweise keine Nodes,
* Garten vorhanden, aber noch keine provisionierten Nodes,
* Nodes vorhanden, aber noch keine beurteilbaren Messungen,
* erste echte Messung eingetroffen,
* normaler bevölkerter Zustand.

Diese Zustände dürfen nicht auf einen einzigen generischen Empty State reduziert werden.

Die genaue Implementierung wird in einem separaten Recovery-Brief behandelt.

## 12. Zu schützende Integrationsverbesserungen

Bei der Wiederherstellung bleiben erhalten:

* echte API-Anbindung,
* eine aktive kanonische Tokenquelle,
* Shared AppShell und echtes Routing,
* Reduced Motion,
* mobile Einspalten-Darstellung,
* Keyboard-, Focus- und ARIA-Unterstützung,
* strukturelle Loading- und Error-Gates,
* WebSocket-/REST-Reconciliation,
* echte relative Freshness,
* Dark-Mode-Tokens,
* keine Schatten auf ruhenden Cards.

Die eingefrorene JSX ist eine Produkt- und Kompositionsreferenz, keine Datei zum Zurückkopieren.

## 13. Vorgehen bei weiteren Seiten

**Neu entschieden**

Vor der Bearbeitung jeder weiteren Seite werden immer drei Quellen zusammengeführt:

1. die eingefrorene JSX-Fassung unter `docs/JSX/`,
2. der damalige zugehörige Claude-Chat mit den bereits geklärten Entscheidungen,
3. aktuelle IA-, Design-, API- und Backendverträge.

Vor jeder Implementierung entsteht ein Decision Ledger:

| Entscheidung                    | Herkunft                                     | Status                |
| ------------------------------- | -------------------------------------------- | --------------------- |
| damalige Gesprächsentscheidung  | historisch bestätigt                         | übernehmen            |
| eindeutig in JSX abgebildet     | historisch bestätigt oder indirekt ableitbar | prüfen                |
| technisch für echte Daten nötig | technisch abgeleitet                         | dokumentieren         |
| früher offen                    | neu zu entscheiden                           | Nutzerentscheidung    |
| widerspricht aktuellem Vertrag  | Konflikt                                     | nicht selbst auflösen |

Kein Agent darf eine bereits geklärte Seitenfrage neu entwerfen, nur weil sie bisher nicht in einem Repository-Dokument stand.
