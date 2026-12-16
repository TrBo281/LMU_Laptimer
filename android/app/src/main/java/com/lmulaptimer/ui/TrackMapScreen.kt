package com.lmulaptimer.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lmulaptimer.data.BrakeZone
import com.lmulaptimer.data.LapRow
import com.lmulaptimer.data.LapSamples
import com.lmulaptimer.data.Repo
import com.lmulaptimer.data.Samples
import com.lmulaptimer.data.TrackCatalog
import com.lmulaptimer.data.TrackHotspot
import com.lmulaptimer.data.TrackLearning
import com.lmulaptimer.data.formatLapTime
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.util.Locale

/**
 * One circuit, learned from the own archive: outline of the fastest lap that
 * has world positions, its braking points and the windows where time keeps
 * disappearing.
 */
@Composable
fun TrackMapScreen(repo: Repo, track: String, onBack: () -> Unit) {
    var learning by remember(track) { mutableStateOf<TrackLearning?>(null) }
    var highlighted by remember(track) { mutableStateOf<Int?>(null) }
    var status by remember(track) { mutableStateOf("") }
    var progress by remember(track) { mutableStateOf("") }
    var busy by remember(track) { mutableStateOf(false) }
    var lapsUsed by remember(track) { mutableIntStateOf(0) }
    var reload by remember(track) { mutableIntStateOf(0) }

    LaunchedEffect(track, reload) {
        busy = true
        learning = null
        highlighted = null
        status = ""
        val laps = withContext(Dispatchers.IO) { repo.lapsFor(track) }
        val candidates = laps
            .filter { it.valid && !it.outLap && it.lapTimeMs > 0 }
            .sortedBy { it.lapTimeMs }
            .take(MAX_LAPS)
        lapsUsed = candidates.size
        val entries = ArrayList<Pair<LapRow, LapSamples>>()
        candidates.forEachIndexed { index, lap ->
            progress = "Lade Runde ${index + 1} von ${candidates.size} …"
            val payload = repo.lapSamplesCached(lap.id)?.payload
            val samples = payload?.let { LapSamples.from(it) }
            if (samples != null && Samples.track(samples) != null) entries += lap to samples
        }
        val result = TrackCatalog.learn(track, entries)
        learning = result
        status = when {
            result != null -> ""
            candidates.isEmpty() -> "Keine gültige Runde für diese Strecke im Archiv. Synchronisiere zuerst im Bridge-Tab."
            else -> "Keine Positionsdaten lokal. Öffne eine Runde im Zeiten-Tab und lade dort die Telemetrie – ohne Weltkoordinaten gibt es keine Karte."
        }
        progress = ""
        busy = false
    }

    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            TextButton(onClick = onBack) {
                Text("‹ Zurück", fontSize = 12.sp, color = Cyan)
            }
            Column(Modifier.weight(1f)) {
                Text("Streckenkarte", fontSize = 20.sp, fontWeight = FontWeight.Bold, color = TextMain)
                Text(track.ifBlank { "Unbekannte Strecke" }, fontSize = 11.sp, color = TextDim)
            }
            learning?.let { Pill(String.format(Locale.US, "%.0f m", it.lapLengthM), Cyan) }
        }

        if (busy) {
            EmptyHint(progress.ifBlank { "Lade Runden …" })
        }

        if (status.isNotBlank()) {
            EmptyHint(status)
        }

        val learned = learning
        if (learned != null) {
            Panel(Modifier.fillMaxWidth()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Label("Gelernte Karte", Modifier.weight(1f))
                    Mono("${learned.lapsUsed} ${if (learned.lapsUsed == 1) "Runde" else "Runden"}", size = 11.sp, color = Cyan)
                }
                TrackMap(
                    samples = learned.samples,
                    brakeZones = learned.zones,
                    hotspots = learned.hotspots,
                    highlightedHotspot = highlighted,
                    height = 280.dp,
                )
                Text(
                    "Referenz ist die schnellste Runde mit Positionsdaten: " +
                        "Runde ${learned.referenceLapNumber + 1} in ${formatLapTime(learned.referenceLapMs)}.",
                    fontSize = 10.sp,
                    color = TextDim,
                )
            }

            Panel(Modifier.fillMaxWidth()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Label("Bremszonen", Modifier.weight(1f))
                    Mono("${learned.zones.size} erkannt", size = 11.sp, color = Warn)
                }
                if (learned.zones.isEmpty()) {
                    Text("Keine Bremszone erkannt.", fontSize = 11.sp, color = TextDim)
                }
                learned.zones.take(10).forEachIndexed { index, zone ->
                    ZoneRow(index + 1, zone)
                }
                Text(
                    "Bremsbeginn bis Lösen, Apex ist die langsamste Stelle der Zone.",
                    fontSize = 10.sp,
                    color = TextDim,
                )
            }

            Panel(Modifier.fillMaxWidth()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Label("Hotspots", Modifier.weight(1f))
                    Mono("Zeitverlust", size = 11.sp, color = Bad)
                }
                if (learned.hotspots.isEmpty()) {
                    Text(
                        "Noch kein wiederkehrender Zeitverlust. Dafür braucht die Strecke mindestens zwei Runden mit Telemetrie.",
                        fontSize = 11.sp,
                        color = TextDim,
                    )
                }
                learned.hotspots.forEachIndexed { index, hotspot ->
                    HotspotRow(
                        number = index + 1,
                        hotspot = hotspot,
                        active = highlighted == index,
                        onClick = { highlighted = if (highlighted == index) null else index },
                    )
                }
                Text(
                    "Vergleich gegen die schnellste Runde, in 100-m-Fenstern. Antippen markiert die Stelle auf der Karte.",
                    fontSize = 10.sp,
                    color = TextDim,
                )
            }

            Panel(Modifier.fillMaxWidth()) {
                Label("Woher die Karte kommt")
                Text(
                    "Form und Bremspunkte stammen aus den aufgezeichneten Weltkoordinaten deiner Runden. " +
                        when {
                            learned.lapsUsed == 1 && lapsUsed == 1 ->
                                "Es wird 1 von 1 lokaler Runde genutzt."
                            else ->
                                (if (learned.lapsUsed == 1) "Es wird 1" else "Es werden ${learned.lapsUsed}") +
                                    " von $lapsUsed lokalen Runden genutzt" +
                                    (if (learned.lapsUsed < lapsUsed) "; der Rest hat keine Telemetrie im Cache." else ".")
                        },
                    fontSize = 11.sp,
                    color = TextDim,
                )
                TextButton(onClick = { reload += 1 }) {
                    Text("Neu lernen", fontSize = 11.sp, color = Lime)
                }
            }
        }
    }
}

@Composable
private fun ZoneRow(number: Int, zone: BrakeZone) {
    Row(
        Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Mono("$number", size = 13.sp, color = Warn, weight = FontWeight.Bold)
        Text(
            String.format(
                Locale.US,
                "  %.0f–%.0f m · %.0f m · min %.0f km/h",
                zone.startM,
                zone.endM,
                zone.lengthM,
                zone.minSpeedKmh,
            ),
            fontSize = 11.sp,
            color = TextMain,
            modifier = Modifier.weight(1f),
        )
    }
}

@Composable
private fun HotspotRow(
    number: Int,
    hotspot: TrackHotspot,
    active: Boolean,
    onClick: () -> Unit,
) {
    Row(
        Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Mono(
            "$number",
            size = 14.sp,
            color = if (active) TextMain else Bad,
            weight = FontWeight.Bold,
        )
        Column(Modifier.weight(1f).padding(start = 10.dp)) {
            Text(
                String.format(Locale.US, "%.0f–%.0f m", hotspot.fromM, hotspot.toM),
                fontSize = 12.sp,
                color = if (active) TextMain else TextDim,
                fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal,
            )
            Text(
                String.format(
                    Locale.US,
                    "Ø +%.2f s · %d %s",
                    hotspot.meanLossS,
                    hotspot.laps,
                    if (hotspot.laps == 1) "Runde" else "Runden",
                ),
                fontSize = 10.sp,
                color = TextDim,
            )
        }
        if (active) Pill("MARKIERT", Lime)
    }
}

/** More laps would take long to load and add little to the learned picture. */
private const val MAX_LAPS = 8
