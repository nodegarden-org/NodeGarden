# Overview Entry-State Contract

> The [P6.6 candidate note](FIRST_EXPERIENCE.md) records proposed changes to entry, placement, setup recovery and the first-data handoff. Earlier qualification below retains its original scope.

> [P6.4 route and presentation changes](Frontend_Information_Architecture.md#p64--living-home-and-details) apply to this contract. Earlier layout and route descriptions remain here for context.

Stand: 2026-08-03

> **Authority: subordinate to
> [`OVERVIEW_CONTRACT.md`](OVERVIEW_CONTRACT.md), which is the master Overview
> product authority.**
>
> This document is authoritative for one thing only: the first-run /
> entry-state staircase — empty, provisioning-waiting and first-reading
> transitions before the Overview is populated. It does not change the
> semantics of a populated Overview, and where it appears to, the master
> contract wins.
>
> Probes under `../evidence/frontend/` (private record) are historical
> evidence, never authority.

Dieser Vertrag friert den First-Run-, Empty-, Provisioning-Waiting- und First-reading-Übergang der Overview ein. Er ergänzt `OVERVIEW_CONTRACT.md`, ohne die Semantik der bereits bevölkerten Overview zu verändern. `docs/JSX/OverviewEmptyStates(2).jsx` ist die kanonische historische Kompositionsreferenz; sie wird weder importiert noch als Produktlogik übernommen.

## Entscheidungsherkunft

Jede normative Regel ist mit einer dieser Herkunftsmarkierungen versehen:

- **[historisch bestätigt]** — in der freigegebenen historischen Referenz oder Informationsarchitektur belegt.
- **[technisch abgeleitet]** — aus den heute vorhandenen APIs, Routen, Zuständen oder Events abgeleitet.
- **[neu entschieden]** — mit diesem Vertrag verbindlich festgelegt.
- **[bewusst deferred]** — ausdrücklich aus der Alpha-Implementierung ausgeklammert und nicht durch einen Fallback zu ersetzen.

## 1. Historische Zustandsfolge

**[historisch bestätigt]** Die Overview bildet diese Zustandsfolge ab:

```text
First Run
→ Nothing Yet
→ Dormant Garden
→ Waiting
→ Reward
→ Settled Overview
```

**[neu entschieden]** Die Folge beschreibt die Overview vor und nach dem Onboarding. Die Overview implementiert nicht den eigentlichen Onboarding-Wizard.

**[technisch abgeleitet]** Die dauerhaften Stufen werden aus kanonischen Backenddaten rekonstruiert. Nur der Reward ist ein live beobachteter, vorübergehender Übergang.

**[technisch abgeleitet]** Die Einstiegskomposition gilt für den whole-system-scoped Einstieg. Ein einzelner leerer oder wartender Garden neben bereits bevölkerten Gardens ersetzt nicht die normale globale Overview-Komposition; er wird innerhalb der aktuellen bevölkerten Overview als eigener Garden-Zustand dargestellt.

## 2. First Run

**[historisch bestätigt]** First Run erscheint ohne AppShell.

**[historisch bestätigt]** Marke, Headline `Welcome.`, Welcome-Copy und die echte Setup-Entscheidung folgen der eingefrorenen Referenz.

**[historisch bestätigt]** Absence of data is a starting state, not an error. First Run verwendet deshalb weder Fehlersemantik noch technische Warncopy.

**[neu entschieden]** Der Abschluss des First Run wird einmal pro Hub persistiert. Der bevorzugte kanonische Fakt ist `first_run_completed_at` oder ein semantisch gleichwertiger hubweiter Setup-State.

**[neu entschieden]** Browser-`localStorage` ist keine kanonische Quelle für den First-Run-Zustand. Ein browserlokaler Wert darf einen hubweiten Backendfakt weder ersetzen noch überstimmen.

**[neu entschieden]** Sobald bereits mindestens ein Garden oder mindestens ein provisionierter Node existiert, wird First Run unabhängig vom gespeicherten First-Run-Fakt übersprungen. Bestehende reale Topologie hat Vorrang vor der Welcome-Darstellung.

**[neu entschieden]** Bei leerer Topologie erscheint First Run nur, solange der hubweite Abschlussfakt noch nicht gesetzt ist. Ist der Fakt gesetzt, führt dieselbe leere Topologie zu `Nothing Yet`.

**[neu entschieden]** Die Wahl von `Set up my garden` markiert First Run als abgeschlossen und öffnet anschließend die normale AppShell. Innerhalb der Shell folgt bei weiterhin leerer Topologie `Nothing Yet`.

**[technisch abgeleitet]** Weil `/` heute innerhalb der AppShell liegt, muss die spätere Implementierung den First-Run-Fork vor beziehungsweise an der Shell-Grenze auswerten. Eine rein lokale Ausblendung einzelner Dashboard-Elemente erfüllt den Vertrag nicht.

**[neu entschieden]** Eine bereits geeignete hubweite Settings-Persistenz ist wiederzuverwenden. Reicht die vorhandene Settings-Persistenz semantisch nicht aus, darf die spätere Implementierung eine minimale SQLite-Migration vorschlagen; dieser Vertrag genehmigt noch keine konkrete Migration.

## 3. Demo Garden

**P6.10-Kandidat, O05 vorläufig.** Die [First Experience](FIRST_EXPERIENCE.md#explore-nodegarden-p610-candidate-provisional-o05) ersetzt für diesen Kandidaten die frühere Zurückstellung und die P6.6-Hinweisseite. Welcome öffnet zwei lokale, schreibgeschützte Beispielgärten. Nur die Ansicht wechselt. Einstieg, Abbruch und Übergabe verändern keinen First-Run-Fakt. Beim Verlassen entscheidet die Installation erneut über den Einstieg. Die historische Einordnung und die Grenzen für Entwicklerwerkzeuge bleiben erhalten.

**[historisch bestätigt]** Die historische Referenz enthält einen Einstieg `Explore a demo garden` mit simulierten Daten.

**[technisch abgeleitet]** Aktuell existiert keine nutzerseitige Demo-Garden-Route und keine isolierte Demo-Produktfunktion.

**[technisch abgeleitet]** Die vorhandenen Seeder und der Node Simulator sind Entwicklerwerkzeuge. Sie sind keine sichere oder kanonische Implementierung der historischen Demo-Aktion.

**[bewusst deferred]** Die Alpha-Implementierung zeigt im First Run ausschließlich die echte Setup-Aktion. Sie zeigt keine tote Demo-Schaltfläche und keinen deaktivierten Demo-Platzhalter.

**[bewusst deferred]** Kein Produktpfad darf den Seeder oder Node Simulator aufrufen, und es darf keine Demo-Route erfunden werden.

**[bewusst deferred]** Eine spätere Demo muss separat als isolierte, nutzerseitige Read-only-Funktion mit eigener Herkunftskennzeichnung, Lebensdauer und Exit-/Reset-Semantik entworfen werden.

## 4. Nothing Yet

**[neu entschieden]** `Nothing Yet` gilt genau unter dieser Bedingung:

```text
First Run abgeschlossen
AND Gardens API liefert keine Gardens
```

**[technisch abgeleitet]** Die kanonische strukturelle Quelle ist das leere `items`-Array der Gardens API. Garden Health wird nicht als Ersatzinventar für die Existenz von Gardens verwendet.

**[historisch bestätigt]** Die Darstellung enthält die normale AppShell, den Greeter `Welcome to NodeGarden`, die Supporting Copy `This is where your garden will grow — let’s plant the first node together.` und einen freundlichen Empty Hero.

**[historisch bestätigt]** Der Empty Hero verwendet `Your first garden starts with a node` und die erklärende Copy aus der kanonischen Referenz. Er ist kein Fehlerzustand.

**[historisch bestätigt]** Die primäre Aktion lautet `Add your first node`.

**[technisch abgeleitet]** Die Aktion navigiert auf die vorhandene Route:

```text
/onboarding
```

**[bewusst deferred]** Der historische Demo-Link wird bis zur Existenz einer echten Demo-Funktion nicht dargestellt.

## 5. Dormant Garden

**[neu entschieden]** Ein Garden ist dormant, wenn:

```text
Garden existiert
AND besitzt keinen provisionierten Node
```

**[technisch abgeleitet]** Maßgeblich ist die kanonische Gardens-/Nodes-Struktur. Discovered- und Onboarding-Nodes gelten noch nicht als provisionierte Garden-Nodes.

**[technisch abgeleitet]** Ein provisionierter Node ohne Systemzuordnung zählt weiterhin als provisionierter Node seines Gardens. Er macht den Garden deshalb nicht dormant.

**[historisch bestätigt]** In einer vollständig dormanten Einstiegslage erscheinen normale AppShell, der Greeter `One step to go`, die Supporting Copy `Your garden is ready — add a node and it comes alive.`, eine ruhige dormante Garden Card und die Pill `No nodes yet`.

**[historisch bestätigt]** Die dormante Card verwendet eine gestrichelte, zurückhaltende Behandlung und die Aktion `Add node`.

**[technisch abgeleitet]** Die Aktion navigiert auf:

```text
/onboarding
```

**[neu entschieden]** Solange keine vorhandene Route Garden-Kontext übernimmt, wird keine garden-vorausgewählte Route und kein erfundener `garden_id`-Parameter verwendet.

**[technisch abgeleitet]** Existieren neben dem dormanten Garden bereits provisionierte Gardens, bleibt die aktuelle globale PageHeader-/Steward-Komposition bestehen. Nur die betroffene Garden Card verwendet den dormanten Zustand.

## 6. Onboarding-Abschluss

**[technisch abgeleitet]** Erfolgreiche Provisionierung liegt erst vor, wenn der kanonische Backend-Prozess den Node nach bestätigter Applied Config als `provisioned` führt. Die Overview erfindet keinen früheren Erfolg aus lokalem Wizard-State.

**[neu entschieden]** Nach erfolgreicher Provisionierung navigiert der Onboarding-Flow auf:

```text
/
```

**[neu entschieden]** Nach erfolgreicher Provisionierung erfolgt keine automatische Navigation auf:

```text
/nodes/:nodeId
```

**[neu entschieden]** Beim Navigieren darf ein ausschließlich für die laufende Sitzung bestimmter Handoff-Fakt übergeben werden:

```text
pendingFirstReadingGardenId
pendingFirstReadingNodeId
```

**[neu entschieden]** Dieser Handoff-Fakt ist keine kanonische Backendwahrheit und keine neue Provisioning- oder Liveness-Quelle. Er dient nur dazu, die unmittelbar folgende Garden-/Node-Zuordnung für den live beobachteten Waiting-zu-Reward-Übergang beizubehalten.

**[neu entschieden]** Der Handoff wird nicht als Ersatz für REST-/WebSocket-Reconciliation verwendet und nach Reload nicht als historischer Reward rekonstruiert.

## 7. Waiting for first reading

**P6.2 · [O01](LIVING_ASSESSMENT.md).** Zusätzlich zu den folgenden
Mindestbedingungen muss der aktuelle Hub den Grund `waiting` bestätigen.
Nachweisliche Überfälligkeit oder ein Messfehler führt zu Needs attention.
Bei fehlendem Zeitanker bleibt der Handlungsbedarf unbewertet. Die
Setup-Texte sind keine weiteren Bewertungsstufen. Die historischen
Pill- und Settled-Beispiele in §§7–9 werden für die Bewertung durch das
Hub-Urteil ersetzt. Ein früherer Erfolg darf keine Warnung überdecken.

**[neu entschieden]** Der warme Waiting-Zustand erfordert mindestens:

```text
mindestens ein provisionierter Node
expected_measurement_count > 0
never_reported_count == expected_measurement_count
has_assessable_measurements == false
unknown_node_coverage_count == 0
```

**[technisch abgeleitet]** Diese Mindestbedingung wird mit den vorhandenen kanonischen Completeness-Fakten abgesichert:

```text
measurement_state_counts.failed == 0
measurement_state_counts.unknown == 0
completeness.primary_reason.type == "measurement_never_reported"
kein No-contact-Fall
```

**[neu entschieden]** Eine fehlende oder ungültige Applied Config darf nicht der Grund des Waiting-Zustands sein.

**[neu entschieden]** Waiting erfordert immer `unknown_node_coverage_count == 0`. Ein positiver Count disqualifiziert Waiting auch dann, wenn das höher priorisierte `measurement_never_reported` weiterhin der kanonische `primary_reason` ist.

**[technisch abgeleitet]** `unknown_node_coverage_count` ist ein additiver Backend-Fakt aus der vorhandenen Node-Inventar-Coverage. Die Overview zählt betroffene Nodes nicht selbst und sucht keinen zweiten Grund.

**[technisch abgeleitet]** Missing oder ungültige Applied Config bleibt das vorhandene `unknown`-Coverage-Finding mit `measurement_id: null`. Es wird nicht als warmes `Waiting for first reading` dargestellt.

**[technisch abgeleitet]** Measurements mit ausschließlich `failed` oder technisch `unknown` erfüllen den warmen Waiting-Vertrag ebenfalls nicht, selbst wenn noch kein erfolgreicher Messwert vorliegt.

**[historisch bestätigt]** In einer vollständig wartenden Einstiegslage erscheinen der Greeter `Almost there`, die Copy `Your node is set up — waiting for its first reading.`, eine Waking Garden Card, die Pill `Waiting` und ein neutraler atmender Punkt.

**[historisch bestätigt]** Die Card-Copy folgt dem Muster `{node name} is provisioned — waiting for its first heartbeat…`; die Freshness lautet `never`.

**[neu entschieden]** Reale Garden- und Node-Namen ersetzen die historischen Fixtures `Basement Grow` und `Reservoir Node`.

**[technisch abgeleitet]** Waiting ist nach einem Reload vollständig aus Gardens-, Nodes- und Garden-Health-Daten rekonstruierbar. Ein Session-Handoff ist für die Rekonstruktion nicht erforderlich.

**[technisch abgeleitet]** In einem gemischten, bereits bevölkerten Scope ersetzt Waiting nicht global die abgeschlossene Overview. Die betroffene Garden Card zeigt den Waiting-Zustand innerhalb der stabilen Garden-Reihenfolge.

## 8. First-reading Reward

**[neu entschieden]** Der Reward wird durch diesen bestätigten Zustandsübergang ausgelöst:

```text
vorher:
alle erwarteten Measurements never reported

nachher:
mindestens ein erwartetes Measurement has_reported
```

**[technisch abgeleitet]** Im öffentlichen Garden-Health-Vertrag ist der Übergang mindestens daran beobachtbar, dass bei unverändert vorhandener erwarteter Grundlage `never_reported_count` von `expected_measurement_count` auf einen kleineren Wert wechselt. Ein Sensorfehler ohne erfolgreichen Reading-Punkt erfüllt `has_reported` nicht.

**[neu entschieden]** Der Übergang muss durch echte REST-/WebSocket-Reconciliation bestätigt werden. Ein eintreffendes Event allein genügt nicht als kanonischer Zustandsbeweis.

**[technisch abgeleitet]** Das bestehende `sensor_reading`-Event invalidiert Garden Health; der anschließende Response bestätigt den Zustandswechsel. `sensor_error` löst keinen First-reading-Reward aus.

**[neu entschieden]** Unzulässig sind simulierte Sensorereignisse, ein automatischer Timer, der ohne Daten den Zustand wechselt, und ein Dev-only Simulationsbutton in der Produkt-UI.

**[historisch bestätigt]** Die Reward-Copy lautet:

```text
First reading received — your garden is live.
```

**[neu entschieden]** Der Reward erscheint genau einmal pro beobachtetem Übergang innerhalb der laufenden Sitzung.

**[historisch bestätigt]** Der Reward bleibt ungefähr 3,8 Sekunden sichtbar und geht danach in die aktuelle bevölkerte Garden Card über.

**[neu entschieden]** Der 3,8-Sekunden-Timer begrenzt ausschließlich die sichtbare Reward-Dauer. Er erzeugt weder den Zustandswechsel noch einen Messwert.

**[neu entschieden]** Nach Reload oder Remount wird ein vergangener Reward nicht rekonstruiert oder erneut abgespielt.

**[neu entschieden]** Doppelte `sensor_reading`-Events und wiederholte Responses desselben bereits berichteten Zustands lösen keinen zweiten Reward aus.

## 9. Aktueller Settled-Zustand

**[neu entschieden]** Der Reward endet in der aktuell eingefrorenen bevölkerten Overview aus `OVERVIEW_CONTRACT.md`.

**[neu entschieden]** Nicht wiederhergestellt werden `Healthy`, `1 system · all in range`, die alte Fixture-Card oder ein alter Frontend-Rollup.

**[technisch abgeleitet]** Health, Completeness und ihre sichtbaren Gründe stammen weiterhin ausschließlich aus dem aktuellen Garden-Health-Vertrag. Entry-State-Code berechnet keinen eigenen Worst-of-, Health-, Connectivity- oder Alert-Rollup.

**[neu entschieden]** Die Zielcopy folgt dem aktuellen Overview-Vertrag, beispielsweise:

```text
Everything looks steady
Updated just now
```

**[technisch abgeleitet]** `Updated` und andere Freshness-Copy verwenden weiterhin den kanonischen `last_contact_at`-Fakt der bevölkerten Overview, nicht den Zeitpunkt des Reward-Timers oder `generated_at`.

## 10. Reduced Motion

**[historisch bestätigt]** Atem-, Pop- und Settle-Animationen werden bei `prefers-reduced-motion: reduce` deaktiviert beziehungsweise auf einen nicht wahrnehmbaren Übergang reduziert.

**[historisch bestätigt]** Zustandsinhalt und Lesedauer bleiben bestehen. Reduced Motion überspringt keine fachliche Stufe und entfernt keine Copy.

**[neu entschieden]** Kein wichtiger Übergang darf ausschließlich durch Animation, Bewegung oder Farbe kommuniziert werden. Copy und semantischer Zustand müssen den Wechsel eigenständig ausdrücken.

## 11. Overview-/Onboarding-Grenze

**[neu entschieden]** Die Overview verantwortet:

- First-Run-Einstieg,
- leeren Hub,
- dormante Gardens,
- Waiting nach erfolgreicher Provisionierung,
- First-reading Reward,
- Übergang zur normalen Overview.

**[neu entschieden]** Onboarding verantwortet:

- Node Discovery,
- Auswahl des Nodes,
- Messziele und Geräte,
- Garden-/System-Zuweisung,
- Übertragung und Bestätigung der Konfiguration,
- Fehlerbehandlung während der Provisionierung.

**[technisch abgeleitet]** Onboarding übergibt erst nach kanonisch bestätigter Provisionierung an die Overview. Die Overview übernimmt oder dupliziert weder Config-Transfer noch Provisioning-Fehlerbehandlung.

**[neu entschieden]** Overview-Aktionen dürfen in den bestehenden Onboarding-Einstieg navigieren, implementieren aber keine Onboarding-Schritte innerhalb der Overview.

## 12. Reload-Verhalten

**[technisch abgeleitet]** Aus Backenddaten rekonstruierbar sind:

- `Nothing Yet`,
- `Dormant Garden`,
- `Waiting`,
- normale Overview,
- technische `unknown`-/Unavailable-Zustände.

**[neu entschieden]** Nur live innerhalb einer laufenden Sitzung sichtbar ist der First-reading Reward. Ein Reload zeigt direkt den aus aktuellen Backenddaten folgenden dauerhaften Zustand.

**[neu entschieden]** Hubweit persistiert wird der Abschluss des First Run.

**[neu entschieden]** Der optionale Onboarding-Handoff ist flüchtig. Er verändert weder den persistierten First-Run-Fakt noch Backend-Health, Completeness, Provisioning oder Liveness.

## 13. Implementierungsgrenzen

**[neu entschieden]** Die Semantik der bevölkerten Overview wird durch diesen Entry-State-Vertrag nicht geändert.

**[bewusst deferred]** Dieser Vertrag implementiert und spezifiziert keine Demo-Garden-Produktfunktion.

**[neu entschieden]** Browser-Local-Storage wird nicht als kanonische First-Run-Quelle verwendet.

**[neu entschieden]** Das Frontend führt keine neue Health-, Completeness-, Connectivity- oder Liveness-Ableitung ein. Es kombiniert Entry-State-Fakten nicht zu einem zweiten fachlichen Rollup.

**[neu entschieden]** Der erste Messwert wird niemals simuliert. Nur der durch REST-/WebSocket-Reconciliation bestätigte Datenübergang darf den Reward auslösen.

**[neu entschieden]** Keine historische Fixture-Copy, kein historischer normaler Garden-Card-Vertrag und kein Demo-/Developer-Schalter darf in den Settled-Zustand übernommen werden.

**[bewusst deferred]** Die konkrete Persistenzimplementierung von `first_run_completed_at` bleibt dem späteren Implementierungsbrief vorbehalten. Vor einer Migration ist die Wiederverwendbarkeit der vorhandenen hubweiten Settings-Persistenz zu prüfen.
